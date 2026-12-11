from dataclasses import dataclass, field
from functools import wraps
from threading import Event, Thread
from time import monotonic

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.pool import NullPool

import main
from database import SessionLocal, engine, get_db


@dataclass
class Result:
    connected: Event = field(default_factory=Event)
    finished: Event = field(default_factory=Event)
    pid: int | None = None
    response: object = None
    error: Exception | None = None
    sqlstates: list[str] = field(default_factory=list)

    @property
    def status(self):
        return self.response.status_code


@pytest.fixture
def locked_requests(client, monkeypatch):
    race_engine = create_engine(
        engine.url, poolclass=NullPool,
        connect_args={"connect_timeout": 5, "options":
                      "-c lock_timeout=12000 -c statement_timeout=15000 "
                      "-c idle_in_transaction_session_timeout=30000"},
    )
    acquired, release = Event(), Event()
    results = {side: Result() for side in ("first", "second")}

    @event.listens_for(race_engine, "handle_error")
    def record_sqlstate(context):
        if context.connection is not None:
            result = context.connection.info.get("race_result")
            code = getattr(context.original_exception, "sqlstate", None)
            if result is not None and code:
                result.sqlstates.append(code)

    def request_db(request: Request):
        result = results.get(request.headers.get("X-Lock-Test-Side"))
        if result is None:
            with SessionLocal() as db:
                yield db
            return
        with race_engine.connect() as connection:
            result.pid = connection.execute(text("SELECT pg_backend_pid()")).scalar_one()
            connection.rollback()
            connection.info["race_result"] = result
            result.connected.set()
            with SessionLocal(bind=connection) as db:
                if hold_before_flush and result is results["first"]:
                    event.listen(db, "before_flush", lambda *_: pause(), once=True)
                yield db

    monkeypatch.setitem(main.app.dependency_overrides, get_db, request_db)

    hold_before_flush = False

    def pause():
        acquired.set()
        assert release.wait(14), "Timed out waiting to release the first request"

    def run(first, second, *, hold=None, db_arg=0, allow_second_to_finish=False):
        nonlocal hold_before_flush
        hold_before_flush = hold is None
        if hold is not None:
            module, helper = hold
            original = getattr(module, helper)

            @wraps(original)
            def pause_after_lock(*args, **kwargs):
                value = original(*args, **kwargs)
                db = args[db_arg] if len(args) > db_arg else kwargs["db"]
                if db.connection().info.get("race_result") is results["first"] and not acquired.is_set():
                    pause()
                return value

            monkeypatch.setattr(module, helper, pause_after_lock)

        def worker(side, call):
            result = results[side]
            try:
                with TestClient(main.app, raise_server_exceptions=False) as api:
                    api.headers["X-Lock-Test-Side"] = side
                    result.response = call(api)
            except Exception as exc:
                result.error = exc
            finally:
                result.finished.set()

        threads = []

        def start(side, call):
            thread = Thread(target=worker, args=(side, call), daemon=True)
            thread.start()
            threads.append(thread)

        with race_engine.connect() as monitor:
            assert monitor.execute(text("SELECT current_database()")).scalar_one() == "test_trip_db"
            monitor.rollback()
            a, b = results.values()
            second_finished_first = False
            try:
                start("first", first)
                assert acquired.wait(6), f"First request never reached the checkpoint: {a}"
                start("second", second)
                assert b.connected.wait(6), f"Second request never connected: {b}"
                assert a.pid != b.pid
                deadline = monotonic() + 6
                while monotonic() < deadline:
                    blockers = monitor.execute(
                        text("SELECT pg_blocking_pids(:pid)"), {"pid": b.pid},
                    ).scalar_one()
                    if a.pid in blockers:
                        break
                    if b.finished.is_set():
                        assert allow_second_to_finish, f"Second request finished without blocking: {b}"
                        second_finished_first = True
                        break
                else:
                    pytest.fail(f"PID {b.pid} never waited for PID {a.pid}")
            finally:
                release.set()
                deadline = monotonic() + 20
                for thread in threads:
                    thread.join(max(0, deadline - monotonic()))
                assert not any(t.is_alive() for t in threads), "Request cleanup timed out"

        for result in (a, b):
            assert result.error is None, result.error
            assert result.response is not None, result
        return (a, b, second_finished_first) if allow_second_to_finish else (a, b)

    try:
        yield run
    finally:
        release.set()
        race_engine.dispose()


def assert_outcome(results, expected, *state_errors):
    statuses = tuple(result.status for result in results)
    codes = tuple(result.sqlstates for result in results)
    failures = [str(error) for error in state_errors if error is not None]
    if any("40P01" in states for states in codes):
        failures.append(f"PostgreSQL deadlock (SQLSTATE 40P01): {codes}")
    if 500 in statuses:
        failures.append(f"HTTP 500: {statuses}")
    if statuses != expected:
        failures.append(f"HTTP statuses {statuses}, expected {expected}")
    assert not failures, "\n".join(failures)


def check_state(check):
    try:
        check()
    except AssertionError as exc:
        return exc
    return None