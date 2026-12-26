from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from .api import router as legacy_router
from .auth import guard as auth_guard
from .auth import users as auth_users
from .auth.api import router as auth_router
from .bid_desk import router as desk_router
from .evidence_check import router as evidence_router
from .technical_check import router as technical_router
from .staff_check import router as staff_router
from .commercial_api import router as commercial_router
from .job_views import router as views_router
from .tender_chat.api import router as chat_router
from .rubric import jobs as rubric_jobs
from .rubric_api import router
from .models import JobStatus
from .settings import settings
from .storage import cleanup_expired_jobs, read_json, save_status, utc_now

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger(__name__)


def _recover_interrupted_jobs() -> None:
    if not settings.job_root.exists():
        return
    for directory in settings.job_root.iterdir():
        status_file = directory / "status.json"
        if not directory.is_dir() or not status_file.is_file():
            continue
        try:
            status = JobStatus.model_validate(read_json(status_file))
        except (OSError, ValueError, ValidationError):
            continue
        if status.status in ("queued", "processing"):
            status.status = "failed"
            status.stage = "failed"
            status.error_code = "PROCESS_RESTARTED"
            status.issues.append(
                "The local server restarted before processing finished. The job can be resumed."
            )
            status.updated_at = utc_now()
            save_status(status)


@asynccontextmanager
async def lifespan(_: FastAPI):
    cleanup_expired_jobs()
    rubric_jobs.cleanup_expired()
    _recover_interrupted_jobs()
    rubric_jobs.recover_interrupted()
    try:
        logger.info("Sign-in: %s", auth_users.bootstrap_admin())
    except (OSError, ValueError) as error:
        logger.error("Sign-in: the admin account could not be set up (%s)", type(error).__name__)
    yield


app = FastAPI(
    title="Tender Rubric Extraction",
    description="Tender evaluation-rubric extraction using LLMThing only.",
    version="0.2.0",
    lifespan=lifespan,
)
# Every /api route needs a signed-in session (login, logout and health excepted); see auth/guard.py.
app.middleware("http")(auth_guard.middleware)
app.include_router(auth_router)
app.include_router(chat_router)
app.include_router(desk_router)
app.include_router(evidence_router)
app.include_router(technical_router)
app.include_router(staff_router)
app.include_router(commercial_router)
app.include_router(views_router)  # before the rubric router: /api/jobs/import must not match /api/jobs/{id}
app.include_router(router)
app.include_router(legacy_router)

frontend_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if frontend_dist.is_dir():
    app.mount("/", StaticFiles(directory=frontend_dist, html=True), name="frontend")
else:

    @app.get("/", response_class=HTMLResponse)
    async def frontend_not_built() -> str:
        return (
            "<html><body><h1>Tender Rubric Extraction API</h1>"
            "<p>Run the Vite frontend from the frontend directory, or build it before serving here.</p>"
            "</body></html>"
        )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("backend.app.main:app", host="127.0.0.1", port=8000, reload=False)
