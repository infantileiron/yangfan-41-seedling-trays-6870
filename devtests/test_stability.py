"""验证湿度零点偏差下首位盘稳健性分析的核心逻辑。"""
import sys
from math import ceil

sys.path.insert(0, "/workspace/backend")

import numpy as np

from src.business.demo import demo_rows
from src.business.forecast import train
from src.business.handoff import allocate
from src.business.stability import rank_stability, _moisture_thresholds, _winner

rows = demo_rows()
pending, predicted, margin, metrics, model = train(rows)

# 1) 阈值提取是否成功（决定能否做精确枚举）
thresholds = _moisture_thresholds(model)
assert thresholds, "应从树模型中提取到湿度分裂阈值"
print(f"湿度分裂阈值 {len(thresholds)} 个，margin={margin:.4f}")

# 2) 零点（无偏差）排序首位，与 handoff.allocate 的第一名一致
zero_winner = _winner(np.clip(model.predict(
    [[r[k] for k in ("depth","moisture","root","minutes","plants")] for r in pending]), 0, 1),
    pending, margin)
allocated, _ = allocate(pending, predicted, margin, 24)
assert allocated[0]["sample_id"] == zero_winner
print(f"零偏差首位盘: {zero_winner}，与 allocate 排序一致")

# 3) 窄校准范围：首位应恒定
narrow = {s: {"offset_low": -1.0, "offset_high": 1.0} for s in ("H1", "H2")}
result_narrow = rank_stability(model, pending, margin, narrow)
assert result_narrow["verdict"] == "stable", result_narrow
assert result_narrow["stable_sample_id"] == zero_winner
assert result_narrow["exhaustive"] is True
print(f"窄范围结论: stable -> {result_narrow['stable_sample_id']}，"
      f"枚举 {result_narrow['combinations_evaluated']} 组")

# 4) 宽校准范围：首位会变，必须给出两组可复算的不同首位证据
wide = {s: {"offset_low": -20.0, "offset_high": 20.0} for s in ("H1", "H2")}
result_wide = rank_stability(model, pending, margin, wide)
assert result_wide["verdict"] == "uncertain", result_wide
assert result_wide["stable_sample_id"] is None
assert result_wide["evidence"] is not None and len(result_wide["evidence"]) == 2
winners = {item["winner"] for item in result_wide["evidence"]}
assert len(winners) == 2, "两组证据必须复算出不同首位"
print(f"宽范围结论: uncertain，出现过的首位 {result_wide['winner_counts']}")

# 5) 独立复算证据中的偏差组合，必须得到证据声明的首位
FEATURES = ("depth","moisture","root","minutes","plants")
for item in result_wide["evidence"]:
    adjusted = []
    for r in pending:
        r2 = dict(r)
        r2["moisture"] = min(100.0, max(0.0, r["moisture"] + item["offsets"][r["station"]]))
        adjusted.append(r2)
    rates = np.clip(model.predict([[r[k] for k in FEATURES] for r in adjusted]), 0, 1)
    recomputed = _winner(rates, adjusted, margin)
    assert recomputed == item["winner"], (item, recomputed)
    print(f"  复算 offsets={item['offsets']} -> 首位 {recomputed}（与证据一致）")

# 6) 缺少台号校准必须报错
try:
    rank_stability(model, pending, margin, {"H1": narrow["H1"]})
except ValueError as exc:
    print(f"缺校准报错符合预期: {exc}")
else:
    raise AssertionError("缺少台号校准时应拒绝分析")

# 7) 单台极端范围也能独立改变首位（验证同台共用偏差的机制）
one_sided = {"H1": {"offset_low": -25.0, "offset_high": 25.0},
             "H2": {"offset_low": 0.0, "offset_high": 0.0}}
result_one = rank_stability(model, pending, margin, one_sided)
print(f"单台扫描结论: {result_one['verdict']}，首位分布 {result_one['winner_counts']}")
assert result_one["combinations_evaluated"] >= 2

print("ALL STABILITY CHECKS PASSED")
