"""新湿度计零点偏差下的首位盘稳健性分析。

同台待起盘共用一个湿度计零点偏差：待起盘的基质湿度按其台号整体平移。
在每台湿度计的校准范围内枚举偏差组合，用既有损耗模型重算排序，
找出在整个校准空间内「始终排第一」的穴盘；首位会变化时给出两组
能复算出不同首位的偏差，作为暂缓签发的证据。
"""
from itertools import product
from math import ceil

import numpy as np

from .trays import FEATURES

MOISTURE_MIN, MOISTURE_MAX = 0.0, 100.0
# 偏差组合数量上限：超过后退回均匀网格并标注为抽样结论
MAX_COMBINATIONS = 20_000
FALLBACK_GRID = 9


def _moisture_thresholds(model):
    """从直方图梯度提升树中提取湿度特征的分裂阈值。

    树模型关于湿度是分段常数的，首位盘只可能在这些阈值处改变。
    取不到内部结构时返回空集合，由均匀网格兜底。
    """
    thresholds = set()
    moisture_index = FEATURES.index("moisture")
    predictors = getattr(model, "_predictors", None) or getattr(model, "predictors_", None)
    if not predictors:
        return thresholds
    try:
        for predictor in predictors:
            for node in np.asarray(predictor[0].nodes):
                if node["is_leaf"]:
                    continue
                if int(node["feature_idx"]) == moisture_index:
                    threshold = float(node["num_threshold"])
                    if np.isfinite(threshold):
                        thresholds.add(threshold)
    except (AttributeError, IndexError, TypeError, ValueError, KeyError):
        return set()
    return thresholds


def _station_offsets(low, high, thresholds):
    """构造单台的偏差评估点：区间端点 + 落在范围内的树阈值 + 均匀兜底点。

    相邻评估点之间模型对湿度的响应为常数，因此区间中点即可代表整段。
    """
    points = [float(low), float(high)]
    points.extend(value for value in thresholds if low < value < high)
    if not thresholds:
        points.extend(np.linspace(low, high, FALLBACK_GRID + 1)[1:-1].tolist())
    points = sorted(set(points))
    # 用相邻点的中点代表每一段常值区间，端点保留以覆盖边界行为
    midpoints = [(left + right) / 2 for left, right in zip(points, points[1:])]
    return sorted(set(points + midpoints))


def _winner(rates, pending, margin):
    """与 handoff.allocate 完全一致的排序键，返回首位盘编号。"""
    best_key = None
    winner = None
    for row, rate in zip(pending, rates):
        value = float(rate) * row["plants"]
        needed = min(int(row["plants"]), ceil(value + margin))
        key = (-needed / row["plants"], -needed, row["sample_id"])
        if best_key is None or key < best_key:
            best_key, winner = key, row["sample_id"]
    return winner


def rank_stability(model, pending, margin, calibration):
    """在各台校准范围内扫描偏差组合，判定首位盘是否恒定。

    calibration: {station: {"offset_low": float, "offset_high": float, ...}}
    返回稳健性结论与可复算证据。
    """
    stations = sorted({row["station"] for row in pending})
    missing = [station for station in stations if station not in calibration]
    if missing:
        raise ValueError(f"湿度计台号 {', '.join(missing)} 缺少校准范围，无法判定首位稳健性。")

    thresholds = _moisture_thresholds(model)
    station_grids = {}
    for station in stations:
        bound = calibration[station]
        low, high = float(bound["offset_low"]), float(bound["offset_high"])
        if low > high:
            raise ValueError(f"台号 {station} 的校准范围下界不能大于上界。")
        # 阈值是「湿度绝对值」的分裂点，转成该台偏差后才能与偏差区间对齐
        local = {threshold - row["moisture"]
                 for threshold in thresholds for row in pending if row["station"] == station}
        station_grids[station] = _station_offsets(low, high, local)

    combinations = 1
    for values in station_grids.values():
        combinations *= len(values)
    exhaustive = combinations <= MAX_COMBINATIONS
    if not exhaustive:
        station_grids = {
            station: np.linspace(
                calibration[station]["offset_low"],
                calibration[station]["offset_high"],
                FALLBACK_GRID,
            ).tolist()
            for station in stations
        }

    base_matrix = np.array([[row[key] for key in FEATURES] for row in pending], dtype=float)
    moisture_pos = FEATURES.index("moisture")
    station_of = [row["station"] for row in pending]
    station_mask = {
        station: np.array([name == station for name in station_of]) for station in stations
    }

    winners = {}
    examples = {}
    for offsets in product(*(station_grids[station] for station in stations)):
        matrix = base_matrix.copy()
        for station, offset in zip(stations, offsets):
            matrix[station_mask[station], moisture_pos] = np.clip(
                matrix[station_mask[station], moisture_pos] + offset, MOISTURE_MIN, MOISTURE_MAX
            )
        rates = np.clip(model.predict(matrix), 0, 1)
        top = _winner(rates, pending, margin)
        winners[top] = winners.get(top, 0) + 1
        examples.setdefault(top, dict(zip(stations, (round(float(v), 6) for v in offsets))))

    evaluated = sum(winners.values())
    if len(winners) == 1:
        stable_sample = next(iter(winners))
        verdict = "stable"
        evidence = None
    else:
        stable_sample = None
        verdict = "uncertain"
        first_two = list(examples.items())[:2]
        evidence = [
            {"winner": sample, "offsets": offset_example}
            for sample, offset_example in first_two
        ]

    return {
        "verdict": verdict,
        "stable_sample_id": stable_sample,
        "stations": [
            {
                "station": station,
                "offset_low": float(calibration[station]["offset_low"]),
                "offset_high": float(calibration[station]["offset_high"]),
                "evaluation_points": len(station_grids[station]),
            }
            for station in stations
        ],
        "combinations_evaluated": evaluated,
        "exhaustive": exhaustive,
        "winner_counts": winners,
        "evidence": evidence,
    }
