"""校准更正与签发并发时的时效守卫。

计算单在执行瞬间快照当时生效的校准记录；此后同台校准被更正，
快照即过期，相关结论失效，必须重算后才能签发，避免凭过期结论签单。
"""
from fastapi import HTTPException
from sqlalchemy import select

from src.models.calibration import Calibration
from src.services.calibrations import ACTIVE


def snapshot_ids(run):
    return {item["station"]: item["id"] for item in (run.result or {}).get("calibration_snapshot", [])}


def stale_stations(db, run):
    """返回快照中已被更正、或与当前生效校准不一致的台号。"""
    snapshot = snapshot_ids(run)
    current = {
        item.station: item
        for item in db.scalars(select(Calibration).where(Calibration.status == ACTIVE))
        if item.station in snapshot
    }
    stale = []
    for station, snapshot_id in snapshot.items():
        item = current.get(station)
        if item is None or item.id != snapshot_id:
            stale.append(station)
    return sorted(stale)


def assert_signable(db, run):
    stale = stale_stations(db, run)
    if stale:
        raise HTTPException(
            409,
            "校准范围已更正（台号：" + "、".join(stale) + "），原结论失效，请用新校准重算后再签发。",
        )
    stability = (run.result or {}).get("stability") or {}
    if stability.get("verdict") != "stable":
        raise HTTPException(
            409,
            "首位盘在各台校准范围内不恒定，本班次暂缓签发；请按两组偏差证据复核或重算。",
        )
