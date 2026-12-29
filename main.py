"""Web API: start an investigation, review the report, decide.

Run locally: .venv/bin/uvicorn main:app --port 8080
"""
import hmac
import json
import logging
import os
import re
from collections.abc import Callable, Iterator, Mapping
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from dotenv import load_dotenv
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.params import Path as PathParam
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.background import BackgroundTask

from src import review
from src.agent import explain, trace_view
from src.agent.graph import build_graph, run_config, start_state
from src.security import isolation, redaction
from src.security.limits import BodyLimit, Gate, Refused, from_settings
from src.security.validation import BASE_URL_PATTERN, RUN_ID_PATTERN, Decision, Investigate
from src.tools import run_tool

ROOT = Path(__file__).resolve().parent
log = logging.getLogger("analyst")
RunId = Annotated[str, PathParam(pattern=RUN_ID_PATTERN)]
HEADERS = {"Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'",
           "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}


def _public_url(env: Mapping[str, str]) -> str:
    """The address put in review links. On Cloud Run (which sets K_SERVICE) it must be
    configured: a localhost link there would be dead. It is never taken from a request header,
    which the caller controls."""
    url = env.get("PUBLIC_BASE_URL", "").rstrip("/")
    if not url and "K_SERVICE" not in env:
        return "http://localhost:8080"
    if not re.fullmatch(BASE_URL_PATTERN, url):
        raise RuntimeError("PUBLIC_BASE_URL must be set to this service's https address")
    return url


def _real_services():
    """Build the production dependencies. Any missing setting stops startup."""
    from langgraph_checkpoint_firestore import FirestoreSaver

    from src.llm import OpenAILLM
    from src.memory.store import DurableFirestoreStore

    load_dotenv(ROOT / ".env")
    os.environ.setdefault("AGENTSTATE_QUIET", "1")
    project, prefix = os.environ["GCP_PROJECT_ID"], os.environ.get("FIRESTORE_PREFIX", "")
    store = DurableFirestoreStore(project, prefix)
    graph = build_graph(OpenAILLM(os.environ.get("LLM_MODEL", "")),
                        FirestoreSaver(project, f"{prefix}checkpoints"), store,
                        _public_url(os.environ))
    return graph, store, os.environ.get("REVIEWER_TOKEN", "")


def _stream(graph, experiment_id: str) -> Iterator[str]:
    """Server-sent events: one per trace event, then how the run ended."""
    def message(kind: str, data: dict) -> str:
        return f"event: {kind}\ndata: {json.dumps(data, default=str)[:4000]}\n\n"

    state = start_state(experiment_id)
    run_id, sent, final = state["run_id"], 0, state
    yield message("started", {"run_id": run_id})
    try:
        for final in graph.stream(state, run_config(run_id), stream_mode="values"):
            for event in final.get("events", [])[sent:]:
                # The sentences are written by code, in the same words as the review page.
                yield message(event["type"], {"lines": trace_view.steps([event])} | event)
            sent = len(final.get("events", []))
    except Exception as e:  # the response has started: report it as an event, not a crash
        log.error("investigation failed: %s", type(e).__name__)
        yield message("error", {"run_id": run_id, "message": "The investigation failed."})
        return
    waiting = final.get("status") == "awaiting_approval"
    link = next((e["review_url"] for e in final.get("events", []) if e["type"] == "paused"), None)
    yield message("done", {
        "run_id": run_id, "status": final.get("status"), "approve_url": link,
        "result": explain.verdict_title(final["verdict"]) if final.get("verdict") else None,
        "report": None if waiting else final.get("report")})


def _held(stream: Iterator[str], release: Callable[[], None]) -> Iterator[str]:
    """Give the run's place back when the stream ends or breaks."""
    try:
        yield from stream
    finally:
        release()


def create_app(services=_real_services) -> FastAPI:
    """`services` returns (graph, store, reviewer_token); tests pass in-memory ones."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        redaction.install()  # before anything can log a secret, including a failed startup
        logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s %(message)s")
        app.state.graph, app.state.store, app.state.token = services()
        # After services(), which loads .env.
        app.state.gate = Gate(from_settings(os.environ), app.state.store.count_start)
        isolation.log_report()
        yield

    # No slash redirects: they pointed at http:// behind the platform's proxy.
    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None,
                  redirect_slashes=False)
    app.add_middleware(BodyLimit)  # added first, so the headers below also cover its refusal

    def password_refusal(given: str) -> tuple[int, str] | None:
        """Starting a run spends money and deciding publishes, so both need the password. The right
        one is always accepted; wrong ones are limited."""
        if len(app.state.token) < 16:  # fail closed
            return 503, "The reviewer password is not configured on this server."
        if hmac.compare_digest(given.encode(), app.state.token.encode()):
            return None
        try:
            app.state.gate.wrong_password()
        except Refused as e:
            return e.status, e.message
        return 401, "The reviewer password is missing or wrong."

    @app.middleware("http")
    async def secure(request: Request, call_next):
        try:
            # Anything but reading needs the password, checked before any of the body is read. It
            # does not depend on the path, which an odd Host header could try to disguise.
            refusal = (None if request.method in ("GET", "HEAD", "OPTIONS")
                       else password_refusal(request.headers.get("x-reviewer-token", "")))
            response = (JSONResponse({"error": refusal[1]}, status_code=refusal[0]) if refusal
                        else await call_next(request))
        except Exception as e:
            log.error("request failed: %s", type(e).__name__)
            response = JSONResponse({"error": "Something went wrong."}, status_code=500)
        response.headers.update(HEADERS)
        # Pages and scripts are checked with the server every time, so a redeploy never leaves a
        # browser running an old script against a new server; report data is never stored.
        response.headers["Cache-Control"] = "no-store" if request.url.path.startswith("/api/") else "no-cache"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError):
        return JSONResponse({"error": "The request is not valid."}, status_code=422)  # no echo

    @app.exception_handler(StarletteHTTPException)
    async def unknown_path(request: Request, exc: StarletteHTTPException):
        # The framework's own wording ("Not Found", "Method Not Allowed") becomes our one error shape.
        text = {404: "There is nothing at that address.",
                400: "The request is not valid."}.get(exc.status_code, "That is not allowed.")
        return JSONResponse({"error": text}, status_code=exc.status_code)

    @app.exception_handler(Refused)
    @app.exception_handler(review.ReviewError)
    async def refused(request: Request, exc: review.ReviewError | Refused):
        return JSONResponse({"error": exc.message}, status_code=exc.status)

    # Not /healthz: Cloud Run reserves some paths ending in "z".
    @app.get("/health")
    def health():
        return {"ok": True}

    @app.post("/api/investigate")
    def investigate(body: Investigate):  # the password was checked by `secure`
        found = run_tool("describe_experiment", {"exp_id": body.experiment_id})
        if (found.get("error") or {}).get("type") == "not_found":  # before a start is counted
            raise review.ReviewError(404, "No experiment with that id exists.")
        release = app.state.gate.admit()  # refuses before any model call
        # The background task also runs when the caller disconnects part-way.
        return StreamingResponse(_held(_stream(app.state.graph, body.experiment_id), release),
                                 media_type="text/event-stream", background=BackgroundTask(release))

    @app.get("/api/approvals/{run_id}")
    def show(run_id: RunId):
        return review.view(app.state.store, run_id)

    @app.post("/api/approvals/{run_id}/decision")
    def decision(run_id: RunId, body: Decision):
        return review.decide(app.state.graph, app.state.store, run_id, body)

    @app.get("/favicon.ico")
    def no_icon():
        return Response(status_code=204)  # browsers ask for one; there is none

    @app.get("/")
    def start_page():
        return FileResponse(ROOT / "web" / "start.html")

    @app.get("/approve/{run_id}")
    def page(run_id: RunId):
        return FileResponse(ROOT / "web" / "approve.html")

    @app.get("/start.js")
    def start_script():
        return FileResponse(ROOT / "web" / "start.js", media_type="text/javascript")

    @app.get("/app.js")
    def script():
        return FileResponse(ROOT / "web" / "approve.js", media_type="text/javascript")

    @app.get("/app.css")
    def style():
        return FileResponse(ROOT / "web" / "app.css", media_type="text/css")

    return app


app = create_app()
