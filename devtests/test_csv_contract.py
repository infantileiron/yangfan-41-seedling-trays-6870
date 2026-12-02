"""CSV 口径与数据校验：新台号列的往返、旧格式拒绝、待处理盘缺台号拒绝。"""
import sys

sys.path.insert(0, "/workspace/backend")

from src.business.demo import demo_rows
from src.business.profile import PROFILE
from src.utils.csv_data import parse_csv, render_csv

columns = PROFILE["columns"]
assert [c["key"] for c in columns].index("station") == 4, "台号列应位于 crop 与 plants 之间"
station_field = next(c for c in columns if c["key"] == "station")
assert station_field["optional"] is True

# 1) 演示数据 CSV 往返，且待处理盘都带台号
rows = parse_csv(render_csv(demo_rows(), [c["key"] for c in columns]), columns)
pending = [r for r in rows if r["split"] == "待处理"]
assert all(r["station"] for r in pending)
assert {r["station"] for r in pending} == {"H1", "H2"}
historical = [r for r in rows if r["split"] != "待处理"]
assert all(r["station"] is None for r in historical), "历史盘台号留空"
print("1) CSV 往返通过：待处理盘台号", sorted({r['station'] for r in pending}))

# 2) 旧格式（无 station 列）必须被表头校验拒绝
old_keys = [k for k in (c["key"] for c in columns) if k != "station"]
old_csv = render_csv(demo_rows()[:3], old_keys)
try:
    parse_csv(old_csv, columns)
except ValueError as exc:
    assert "表头" in str(exc)
    print("2) 旧表头被拒绝：", exc)
else:
    raise AssertionError("缺少 station 列的 CSV 应被拒绝")

# 3) 待处理盘缺台号 -> split_trays 拒绝
from src.business.trays import split_trays

bad = [dict(r) for r in rows]
first_pending = next(i for i, r in enumerate(bad) if r["split"] == "待处理")
bad[first_pending] = {**bad[first_pending], "station": None}
try:
    split_trays(bad)
except ValueError as exc:
    print("3) 待处理盘缺台号被拒绝：", exc)
else:
    raise AssertionError("待处理盘缺台号时应拒绝计算")

# 4) 完整 analyze 口径（含校准）结构自检
from src.business.algorithm import analyze

calibration = {
    "H1": {"id": "c1", "offset_low": -1.0, "offset_high": 1.0, "created_at": "2026-12-02T00:00:00"},
    "H2": {"id": "c2", "offset_low": -1.0, "offset_high": 1.0, "created_at": "2026-12-02T00:00:00"},
}
result = analyze(rows, 24, calibration)
assert result["stability"]["verdict"] == "stable"
assert result["stability"]["stable_sample_id"] == "TY-P01"
assert len(result["calibration_snapshot"]) == 2
assert result["rows"], "verify_result 需要的行结构保持兼容"
print("4) analyze 结构通过：", result["stability"]["verdict"],
      result["stability"]["stable_sample_id"], "枚举", result["stability"]["combinations_evaluated"])

print("ALL CSV/VALIDATION CHECKS PASSED")
