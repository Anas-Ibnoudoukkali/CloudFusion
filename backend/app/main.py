import asyncio
from contextlib import asynccontextmanager
from threading import Event

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError

from app.api.router import router
from app.core.config import Settings
from app.db.session import SessionLocal
from app.services.jenkins import JenkinsClient
from app.services.jenkins_workflow import JenkinsWorker

settings = Settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = app.state.settings
    if not settings.jenkins_enabled:
        yield
        return
    client = JenkinsClient(
        settings.jenkins_base_url, settings.jenkins_username.get_secret_value(),
        settings.jenkins_api_token.get_secret_value(), settings.jenkins_request_timeout,
    )
    worker = JenkinsWorker(SessionLocal, client, poll_interval=settings.jenkins_poll_interval,
                           cloud_enabled=settings.jenkins_cloud_enabled)
    stop = Event()
    task = asyncio.create_task(asyncio.to_thread(worker.run, stop))
    try:
        yield
    finally:
        stop.set()
        await task


app = FastAPI(title="CloudFusion API", version="1.0.0", lifespan=lifespan)
app.state.settings = settings
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
)
app.include_router(router)


@app.exception_handler(RequestValidationError)
async def invalid_request(_request: Request, exc: RequestValidationError) -> JSONResponse:
    errors = [
        {"loc": error["loc"], "msg": error["msg"], "type": error["type"]}
        for error in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": errors})


@app.exception_handler(OperationalError)
async def database_unavailable(_request: Request, _exc: OperationalError) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": "Database unavailable"})


@app.get("/")
async def root() -> dict[str, str]:
    return {"name": app.title, "version": app.version}
