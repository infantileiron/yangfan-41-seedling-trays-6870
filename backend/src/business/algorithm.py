from .forecast import train
from .handoff import allocate
from .stability import rank_stability


def analyze(rows, parameter, calibration=None):
    if not float(parameter).is_integer():
        raise ValueError("备用苗额度必须是整株数量。")
    calibration = calibration or {}
    pending, predicted, margin, metrics, model = train(rows)
    output, remaining = allocate(pending, predicted, margin, int(parameter))
    stability = rank_stability(model, pending, margin, calibration)
    return dict(
        rows=output,
        remaining=remaining,
        summary=f"生成 {len(output)} 盘起苗补给决定。",
        metrics=[dict(label=k, value=round(v, 5)) for k, v in metrics.items()],
        notes=[
            "配额用于同批起苗备苗。",
            "仅在播种批互不重叠的记录上比较损耗数量误差。",
            "待起盘湿度按台号共用零点偏差重算，首位盘在全部校准范围内恒定时才可签发。",
        ],
        stability=stability,
        calibration_snapshot=[
            {
                "id": bound["id"],
                "station": station,
                "offset_low": float(bound["offset_low"]),
                "offset_high": float(bound["offset_high"]),
                "created_at": bound["created_at"],
            }
            for station, bound in sorted(calibration.items())
        ],
    )
