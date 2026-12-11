import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

import main
import models
from database import SessionLocal, engine
from tests.helpers import create_trip


@pytest.mark.parametrize(("sqlstate", "status"), [("40P01", 503), ("40001", 500)])
def test_database_error_after_flush(client, auth_headers, caplog, sqlstate, status):
    assert engine.dialect.driver == "psycopg"
    owner = auth_headers("database_error_owner")
    member = auth_headers("database_error_member")
    tid = create_trip(client, owner)["id"]
    invite = client.get(f"/trips/{tid}/invite", headers=owner).json()["invite_token"]
    flushed = []

    def fail_after_flush(db, flush_context):
        trip = db.get(models.Trip, tid)
        activities = db.query(models.Activity).filter_by(trip_id=tid, action="participant_joined")
        flushed.append((len(trip.participants), activities.count()))
        db.connection().exec_driver_sql(f"DO $$ BEGIN RAISE SQLSTATE '{sqlstate}'; END $$")

    event.listen(SessionLocal, "after_flush_postexec", fail_after_flush)
    try:
        with TestClient(main.app, raise_server_exceptions=False) as api:
            response = api.post(f"/trips/invite/{invite}", headers=member)
    finally:
        event.remove(SessionLocal, "after_flush_postexec", fail_after_flush)

    assert flushed == [(1, 1)]
    assert response.status_code == status, response.text
    if status == 503:
        assert response.json() == {"detail": "Тимчасовий конфлікт операцій. Спробуйте ще раз"}
        assert re.fullmatch(r"[0-9a-f]{8}", response.headers.get("X-Request-Id", ""))
        warnings = [r for r in caplog.records if r.name == "trip_api" and r.levelname == "WARNING"]
        assert [r.getMessage() for r in warnings] == [
            "Database deadlock detected (SQLSTATE 40P01): POST /trips/invite/***",
        ]
        assert not warnings[0].exc_info

    with SessionLocal() as db:
        assert not db.get(models.Trip, tid).participants
        assert not db.query(models.Activity).filter_by(trip_id=tid, action="participant_joined").count()