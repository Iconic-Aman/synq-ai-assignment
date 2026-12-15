from fastapi import FastAPI

app = FastAPI(
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
)


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}
