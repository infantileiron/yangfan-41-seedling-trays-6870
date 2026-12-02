from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from src.config.settings import Session
from src.constants.workflow import Decision, Stage
from src.models.calibration import Calibration
from src.schemas.resources import calibration_view
from src.services import calibrations
from src.services.calibration_guard import stale_stations
from src.services.reviews import lookup
from src.services.runs import require
from .handoff import project_handoff

router = APIRouter()


@router.get("/domain/calibrations", summary="湿度计校准记录（含失效历史）")
def list_calibrations(station: str | None = None):
    return {"active": calibrations.active_calibrations(), "history": calibrations.history(station)}


@router.get("/domain/transplant-reserves/{run_id}", summary="按苗种备苗单")
def get_handoff(run_id: str):
    with Session() as db:
        run = require(db, run_id)
        if run.status != Stage.SUCCEEDED.value or run.result is None:
            raise HTTPException(409, "实算完成后才能查询业务交接单。")
        review = lookup(db, run_id)
        approved = set(review.samples) if review and review.decision == Decision.APPROVE.value else set()
        snapshot_ids = {item["id"] for item in run.result.get("calibration_snapshot", [])}
        snapshot = [
            calibration_view(record)
            for record in db.scalars(select(Calibration).where(Calibration.id.in_(snapshot_ids)))
        ]
        return {
            "run_id": run.id,
            **project_handoff(run.result, approved),
            "stability": run.result.get("stability"),
            "calibration_snapshot": snapshot,
            "calibration_stale_stations": stale_stations(db, run),
        }
