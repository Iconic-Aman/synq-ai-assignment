from contextlib import asynccontextmanager
from fastapi import Depends, FastAPI, HTTPException
from app.answers import answer_question
from app.auth import Identity, require_roles
from app.db import close_pool, get_conn
from app.ingest import ConflictError, ingest_event
from app.schemas import AnswerRequest, AnswerResponse, EventRequest, EventResponse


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


@app.post("/events", response_model=EventResponse)
def post_events(
    ev: EventRequest,
    identity: Identity = Depends(require_roles("feed")),
) -> EventResponse:
    try:
        with get_conn() as conn:
            status = ingest_event(conn, identity.company, ev)
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail="conflict") from exc
    return EventResponse(status=status)


@app.post("/answers", response_model=AnswerResponse, response_model_exclude_none=True)
def post_answers(
    req: AnswerRequest,
    identity: Identity = Depends(require_roles("operations", "finance")),
) -> dict:
    with get_conn() as conn:
        return answer_question(conn, identity.company, identity.role, req.supplier)
