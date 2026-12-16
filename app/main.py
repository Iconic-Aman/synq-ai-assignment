from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException
from app.db import close_pool, get_conn


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield
    close_pool()


app = FastAPI(
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/readyz")
def readyz() -> dict[str, str]:
    try:
        with get_conn() as conn:
            count = conn.execute(
                "SELECT count(*) FROM information_schema.tables "
                "WHERE table_schema = 'public' "
                "AND table_name IN ('api_credentials', 'events', 'documents')"
            ).fetchone()[0]
        if count != 3:
            raise HTTPException(status_code=503, detail="migrations_incomplete")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="db_unavailable") from exc
    return {"status": "ready"}
