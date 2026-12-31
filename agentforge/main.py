"""FastAPI app, persistent runs and a local-first browser dashboard."""
from __future__ import annotations

import io
import json
import os
import re
import sqlite3
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, Field, StrictBool

from .engine import run_workflow, validate_files
from .llm import model_inventory
from .auth import AuthStore, router_for
from .sandbox import sandbox_status
from .engine import mandatory_failures
from .store import Store
from .github_publish import PublishError, normalize_repo, publish

STATIC = Path(__file__).parent / "static"


class RunRequest(BaseModel):
    title: str = Field(min_length=2, max_length=80)
    prompt: str = Field(min_length=5, max_length=6000)
    mode: Literal["build", "review"] = "build"
    template: Literal["api", "cli"] = "api"
    provider: Literal["offline", "ollama"] = "offline"
    model: str = Field(default="qwen2.5-coder:7b", max_length=100, pattern=r"^[A-Za-z0-9._:/-]+$")
    files: dict[str, str] = Field(default_factory=dict)
    run_tests: bool = False


class Decision(BaseModel):
    decision: Literal["approved", "rejected"]
    note: str = Field(default="", max_length=500)


class PublishRequest(BaseModel):
    repository: str = Field(min_length=3, max_length=140)
    confirmed: StrictBool
    allow_public: StrictBool = False


def create_app(db_path: Path | None = None):
    store = Store(db_path or Path(os.environ.get("AGENTFORGE_DB", "data/agentforge.db")))
    auth = AuthStore(store)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        store.recover()
        yield

    app = FastAPI(title="AgentForge AI", version="0.5.0", lifespan=lifespan,
                  description="Local software engineering workflow. Reviewed source can be exported or explicitly published to a new GitHub branch. No automatic publishing.")
    app.state.store = store
    app.state.auth = auth
    app.include_router(router_for(auth))
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]"] + (["testserver"] if db_path else []))

    @app.middleware("http")
    async def local_safety(request: Request, call_next):
        # No CORS. Reject cross-site mutation via browser requests.
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            from fastapi.responses import JSONResponse
            length = request.headers.get("content-length")
            if length and (not length.isdigit() or int(length) > 1_500_000):
                return JSONResponse({"detail": "Request exceeds the size limit"}, status_code=413)
            origin = request.headers.get("origin")
            host = request.headers.get("host", "")
            if request.headers.get("sec-fetch-site") == "cross-site" or (origin and origin not in {f"http://{host}", f"https://{host}"}):
                return JSONResponse({"detail": "Cross-origin writes are not allowed"}, status_code=403)
        # Security headers supplement, not replace, the local-only threat model.
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response

    def get_run(run_id, request):
        user = auth.require(request)
        run = store.get(run_id)
        if not run or run.get("owner_id") != user["id"]:
            raise HTTPException(404, "Workspace not found")
        return run

    @app.get("/api/health")
    def health():
        return {"status": "ok", "version": "0.5.0", "execution": "opt_in_docker", "providers": ["offline", "ollama"]}

    @app.get("/api/models")
    def models(request: Request):
        auth.require(request)
        return model_inventory()

    @app.get("/api/sandbox")
    def sandbox(request: Request):
        auth.require(request)
        return sandbox_status()

    @app.get("/api/runs")
    def list_runs(request: Request):
        return store.list(auth.require(request)["id"])

    @app.post("/api/runs", status_code=202)
    def create_run(body: RunRequest, tasks: BackgroundTasks, request: Request):
        user = auth.require(request)
        if body.run_tests and not sandbox_status()["available"]:
            raise HTTPException(422, "Docker test runner is unavailable. Enable and prepare it or choose static validation.")
        data = body.model_dump()
        data["title"] = data["title"].strip()
        data["prompt"] = data["prompt"].strip()
        if len(data["title"]) < 2 or len(data["prompt"]) < 5:
            raise HTTPException(422, "Enter a title and clear requirements.")
        if body.mode == "review":
            try:
                data["files"] = validate_files(body.files)
            except ValueError as exc:
                raise HTTPException(422, str(exc))
        elif body.files:
            raise HTTPException(422, "Files are only accepted in review mode.")
        if body.provider == "ollama" and "cloud" in body.model.lower():
            raise HTTPException(422, "Use an installed local model, not a cloud model.")
        run_id = store.create(data, user["id"])
        tasks.add_task(run_workflow, store, run_id)
        return {"id": run_id, "status": "queued"}

    @app.get("/api/runs/{run_id}")
    def detail(run_id: str, request: Request):
        return get_run(run_id, request)

    @app.post("/api/runs/{run_id}/decision")
    def decision(run_id: str, body: Decision, request: Request):
        run = get_run(run_id, request)
        if body.decision == "approved" and mandatory_failures(run):
            raise HTTPException(409, "Approval blocked: " + "; ".join(mandatory_failures(run)))
        if not store.decide(run_id, body.decision, body.note.strip()):
            raise HTTPException(409, "Workspace is not awaiting a decision")
        return get_run(run_id, request)

    @app.get("/api/runs/{run_id}/export")
    def export(run_id: str, request: Request):
        run = get_run(run_id, request)
        if mandatory_failures(run):
            raise HTTPException(409, "Mandatory validation has not passed.")
        if run["status"] != "approved":
            raise HTTPException(409, "Approve this workspace before exporting")
        buffer = io.BytesIO()
        # Keep metadata and source in separate directories to avoid filename collisions.
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, contents in validate_files(run["files"]).items():
                archive.writestr(f"source/{name}", contents)
            archive.writestr("agentforge-report.json", json.dumps({
                "id": run_id, "title": run["title"], "provider": run["provider"],
                "status": run["status"], "approval_note": run["approval_note"],
                "report": run["report"], "events": run["events"]
            }, indent=2))
        buffer.seek(0)
        slug = re.sub(r"[^a-zA-Z0-9-]+", "-", run["title"]).strip("-")[:50] or "project"
        return StreamingResponse(buffer, media_type="application/zip", headers={
            "Content-Disposition": f'attachment; filename="{slug}-agentforge.zip"',
            "Cache-Control": "no-store"
        })

    @app.post("/api/runs/{run_id}/publish")
    def publish_run(run_id: str, body: PublishRequest, request: Request):
        run = get_run(run_id, request)
        if run["status"] != "approved" or mandatory_failures(run):
            raise HTTPException(409, "Approve a workspace that passes mandatory checks before publishing.")
        if not body.confirmed:
            raise HTTPException(422, "Confirm that you reviewed the source and authorize publishing.")
        try:
            repo = normalize_repo(body.repository)
            if store.publication_exists(run_id, repo):
                raise PublishError("This workspace was already published to that repository. Open its recorded branch below.")
            auth.throttle("publish:" + run["owner_id"],limit=8)
            result = publish(run, repo, request.headers.get("x-agentforge-github-token", ""), body.allow_public)
        except PublishError as exc:
            raise HTTPException(exc.status, str(exc)) from None
        try:
            store.record_publication(run_id, result)
        except sqlite3.Error:
            raise HTTPException(502, "GitHub created the branch, but local history could not be saved. Check the repository before retrying.") from None
        return result

    @app.get("/", include_in_schema=False)
    def dashboard():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


app = create_app()
