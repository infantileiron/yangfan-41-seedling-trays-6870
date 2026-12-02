from fastapi import HTTPException
from sqlalchemy import select

from src.config.settings import Session
from src.models.calibration import Calibration
from src.schemas.resources import calibration_view
from src.services.audit import record

ACTIVE = "active"
SUPERSEDED = "superseded"


def require_bounds(low, high):
    if low > high:
        raise HTTPException(422, "校准范围下界不能大于上界。")
    if not (-100 <= low <= 100 and -100 <= high <= 100):
        raise HTTPException(422, "湿度零点偏差必须在 -100 到 100 之间。")


def active_map(db):
    """当前生效的校准记录，按台号索引。"""
    rows = db.scalars(select(Calibration).where(Calibration.status == ACTIVE))
    return {row.station: row for row in rows}


def active_calibrations():
    with Session() as db:
        return [calibration_view(row) for row in
                db.scalars(select(Calibration).order_by(Calibration.created_at, Calibration.id))]


def history(station=None):
    with Session() as db:
        statement = select(Calibration)
        if station:
            statement = statement.where(Calibration.station == station)
        statement = statement.order_by(Calibration.created_at.desc(), Calibration.id.desc()).limit(200)
        return [calibration_view(row) for row in db.scalars(statement)]


def upsert(body, actor):
    """登记或更正某台湿度计的校准范围。

    更正时同台旧记录置为 superseded，新记录记下被替代记录的编号；
    所有引用旧校准的计算结论随即失效，需重算后才能签发。
    """
    require_bounds(body.offset_low, body.offset_high)
    with Session.begin() as db:
        previous = db.scalar(
            select(Calibration).where(
                Calibration.station == body.station, Calibration.status == ACTIVE
            ).with_for_update()
        )
        item = Calibration(
            station=body.station,
            offset_low=body.offset_low,
            offset_high=body.offset_high,
            reason=body.reason,
            actor=actor,
            supersedes_id=previous.id if previous else None,
            status=ACTIVE,
        )
        if previous is not None:
            previous.status = SUPERSEDED
            db.add(previous)
        db.add(item)
        db.flush()
        record(db, actor, "calibration_corrected" if previous else "calibration_registered", item.id)
        return calibration_view(item)
