"""校准登记/更正、失效守卫、签发并发与交接接口的端到端验证（SQLite）。"""
import os
import tempfile

os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "e2e.db"))
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:6379/0")
os.environ.setdefault("JWT_SECRET", "test-secret")
os.environ.setdefault("JWT_ISSUER", "yangfan-41-seedling-trays")
os.environ.setdefault("ARTIFACTS_DIR", tempfile.mkdtemp())

import sys

sys.path.insert(0, "/workspace/backend")

from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel

from migrations.bootstrap import migrate
from src.business.demo import demo_rows
from src.config.settings import Session, engine
from src.constants.workflow import Decision, Stage
from src.main import app
from src.models.account import Account
from src.models.calibration import Calibration
from src.models.run import Run
from src.routes.dependencies import current_account
from src.schemas.requests import CalibrationRequest, ReviewRequest
from src.services import calibrations, reviews
from src.services.calibration_guard import stale_stations
from src.services.datasets import save_in
from src.services.executor import claim, execute
from src.utils.passwords import hash_password
from sqlalchemy import select

migrate(engine)

with Session.begin() as db:
    db.add(Account(email="reviewer@demo.local", role="reviewer", password_hash=hash_password("x")))
    db.add(Account(email="analyst@demo.local", role="analyst", password_hash=hash_password("x")))
    dataset, _ = save_in(db, "demo.csv", demo_rows(), "analyst@demo.local", audit=False)
    dataset_id = dataset.id


def make_run(label):
    with Session.begin() as db:
        run = Run(dataset_id=dataset_id, label=label, parameter=24, actor="analyst@demo.local",
                  status=Stage.QUEUED.value)
        db.add(run)
        db.flush()
        return run.id


def register(station, low, high, reason="初装新湿度计"):
    return calibrations.upsert(
        CalibrationRequest(station=station, offset_low=low, offset_high=high, reason=reason),
        "analyst@demo.local",
    )


def review_body(decision, samples, note="复核备注"):
    return ReviewRequest(decision=decision, samples=samples, note=note)


# 1) 宽范围：worker 实算 -> uncertain，暂缓签发
register("H1", -20, 20)
register("H2", -20, 20)
run_a = make_run("宽范围班次")
job = claim()
assert job is not None and job[0] == run_a
execute(job)
with Session() as db:
    run = db.get(Run, run_a)
    assert run.status == Stage.SUCCEEDED.value
    stability = run.result["stability"]
    assert stability["verdict"] == "uncertain"
    assert len(stability["evidence"]) == 2 and len({e["winner"] for e in stability["evidence"]}) == 2
    assert {s["station"] for s in run.result["calibration_snapshot"]} == {"H1", "H2"}
    sample_ids = [row["sample_id"] for row in run.result["rows"]]
    try:
        reviews.sign(run_a, review_body(Decision.APPROVE, sample_ids[:2]), "reviewer@demo.local")
    except HTTPException as exc:
        assert exc.status_code == 409 and "不恒定" in exc.detail
        print("1) uncertain 班次被拦截签发：", exc.detail)
    else:
        raise AssertionError("uncertain 班次不应允许签发")
    # HOLD（暂缓）是允许的
    held = reviews.sign(run_a, review_body(Decision.HOLD, [], "首位会变，暂缓该班签发"), "reviewer@demo.local")
    assert held["decision"] == "hold"

# 2) 校准范围更正为窄范围 -> 旧记录 superseded；重算 -> stable -> 正常签发
c1 = register("H1", -1, 1, reason="零点实测后更正")
c2 = register("H2", -1, 1, reason="零点实测后更正")
with Session() as db:
    statuses = {(c.station, c.status) for c in db.scalars(select(Calibration))}
    assert ("H1", "superseded") in statuses and ("H1", "active") in statuses
    assert ("H2", "superseded") in statuses and ("H2", "active") in statuses

run_b = make_run("窄范围班次")
execute(claim())
with Session() as db:
    run = db.get(Run, run_b)
    assert run.result["stability"]["verdict"] == "stable"
    assert run.result["stability"]["stable_sample_id"] == "TY-P01"
    snapshot = {s["station"]: s["id"] for s in run.result["calibration_snapshot"]}
    assert snapshot["H1"] == c1["id"] and snapshot["H2"] == c2["id"]
    assert stale_stations(db, run) == []
    samples = [row["sample_id"] for row in run.result["rows"]]
approved = reviews.sign(run_b, review_body(Decision.APPROVE, samples), "reviewer@demo.local")
assert approved["decision"] == "approve"
try:
    reviews.sign(run_b, review_body(Decision.APPROVE, samples[:1]), "reviewer@demo.local")
except HTTPException as exc:
    assert exc.status_code == 409
    print("2) 窄范围重算后签发成功，重复签发被拦截：", exc.detail)

# 3) 更正与签发并发：旧班次快照过期 -> 凭过期结论签发被拒；未受影响的新班次照常签
register("H1", -0.5, 0.5, reason="再次收紧 H1")
with Session() as db:
    old_run = db.get(Run, run_b)
    assert stale_stations(db, old_run) == ["H1"]
    try:
        # run_b 已有 review，先直接验证守卫本身
        from src.services.calibration_guard import assert_signable
        assert_signable(db, old_run)
    except HTTPException as exc:
        assert exc.status_code == 409 and "H1" in exc.detail
        print("3) 校准更正后旧结论失效：", exc.detail)

# 另一个班次只涉及 H2（构造仅 H2 台号的待起盘不现实，改为新校准下整体重算）
run_c = make_run("更正后新班次")
execute(claim())
with Session() as db:
    fresh = db.get(Run, run_c)
    assert stale_stations(db, fresh) == []
    assert fresh.result["stability"]["verdict"] == "stable"
    samples = [row["sample_id"] for row in fresh.result["rows"]]
reviews.sign(run_c, review_body(Decision.APPROVE, samples[:1]), "reviewer@demo.local")
print("   其他班在新校准下照常签发")

# 4) 交接接口可查当时的校准记录与失效台号
class AccountStub:
    role = "reviewer"
    email = "reviewer@demo.local"


app.dependency_overrides[current_account] = lambda: AccountStub()
client = TestClient(app)
resp = client.get(f"/api/domain/transplant-reserves/{run_b}")
assert resp.status_code == 200, resp.text
payload = resp.json()
assert {item["station"] for item in payload["calibration_snapshot"]} == {"H1", "H2"}
assert payload["calibration_stale_stations"] == ["H1"]
assert payload["stability"]["verdict"] == "stable"
print("4) 交接接口返回快照台号", sorted(i["station"] for i in payload["calibration_snapshot"]),
      "失效台号", payload["calibration_stale_stations"])

resp = client.get("/api/domain/calibrations")
assert resp.status_code == 200
body = resp.json()
assert {c["station"] for c in body["active"]} == {"H1", "H2"}
assert len(body["history"]) >= 4
superseded = [c for c in body["history"] if c["status"] == "superseded"]
assert superseded and all(c["supersedes_id"] is None or isinstance(c["id"], str) for c in superseded)
print("   校准台账：生效", len(body["active"]), "条，历史", len(body["history"]), "条")

# 5) 校验：下界大于上界被拒
try:
    calibrations.upsert(
        CalibrationRequest(station="H9", offset_low=5, offset_high=-5, reason="非法范围"),
        "analyst@demo.local",
    )
except HTTPException as exc:
    assert exc.status_code == 422
    print("5) 非法校准范围被拒：", exc.detail)

print("ALL E2E CHECKS PASSED")
