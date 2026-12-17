import logging
import os
import time
import uuid
import models
import re
import math
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.exceptions import RequestValidationError
from sqlalchemy.exc import DBAPIError
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from database import engine
from rate_limit import limiter
from routers.participants import router as part_router
from routers.items import router as items_router
from routers.authentication import router as auth_router
from routers.trips import router as trips_router
from routers.users import router as users_router
from routers.activity import router as activity_router
from routers.budget import router as budget_router

logger = logging.getLogger("trip_api")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)

logging.getLogger("uvicorn.access").disabled = True

models.Base.metadata.create_all(bind=engine)

app = FastAPI(title="Smart Trip API")

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

@app.exception_handler(DBAPIError)
async def database_exception_handler(
    request: Request,
    exc: DBAPIError
):
    sqlstate = getattr(exc.orig, "sqlstate", None)
    if sqlstate == "40P01":
        path = re.sub(r"(/invite/)[^/]+", r"\1***", request.url.path)
        logger.warning(
            "Database deadlock detected (SQLSTATE %s): %s %s",
            sqlstate,
            request.method,
            path,
        )
        return JSONResponse(content={"detail": "Тимчасовий конфлікт операцій. Спробуйте ще раз"}, status_code=503)
    raise exc

@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    request: Request,
    exc: RequestValidationError
):
    safe_errors = []

    allowed_ctx_keys = {
        "min_length",
        "max_length",
        "gt",
        "ge",
        "lt",
        "le",
        "multiple_of",
    }

    for e in exc.errors():
        safe_error = {
            k: v
            for k, v in e.items()
            if k in ("loc", "type", "msg")
        }

        ctx = e.get("ctx", {})

        safe_ctx = {
            k: v
            for k, v in ctx.items()
            if k in allowed_ctx_keys
            and (
                type(v) is int
                or (type(v) is float and math.isfinite(v))
            )
        }

        if safe_ctx:
            safe_error["ctx"] = safe_ctx

        safe_errors.append(safe_error)

    return JSONResponse(status_code=422, content={"detail": safe_errors})

ALLOWED_ORIGINS = os.getenv(
    "ALLOWED_ORIGINS",
    "http://localhost:5173,http://localhost:3000",
).split(",")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in ALLOWED_ORIGINS],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_id_logging(request: Request, call_next):
    request_id = uuid.uuid4().hex[:8]
    start = time.perf_counter()
    response = await call_next(request)
    duration_ms = (time.perf_counter() - start) * 1000
    path = re.sub(r"(/invite/)[^/]+", r"\1***", request.url.path)
    logger.info(
        "%s %s %s -> %s (%.1fms)",
        request_id,
        request.method,
        path,
        response.status_code,
        duration_ms,
    )
    response.headers["X-Request-Id"] = request_id
    return response


@app.get("/healthz")
def healthz():
    try:
        with engine.connect() as conn:
            conn.exec_driver_sql("SELECT 1")
    except Exception:
        return JSONResponse(status_code=503, content={"status": "error"})
    return {"status": "ok"}


app.include_router(part_router)
app.include_router(items_router)
app.include_router(auth_router)
app.include_router(trips_router)
app.include_router(users_router)
app.include_router(activity_router)
app.include_router(budget_router)

@app.get("/")
def read_root():
    return RedirectResponse(url="/docs")
