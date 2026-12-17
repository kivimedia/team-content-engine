"""FastAPI application factory."""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from tce.api import dashboard
from tce.api.private_access import ScopedEditorGuard
from tce.api.routers import (
    admin,
    agent_talks,
    book,
    briefs,
    calendar,
    chat,
    content,
    content_runs,
    costs,
    dm_fulfillment,
    documents,
    editorial,
    editorial_voice,
    editorial_workspace,
    evidence,
    experiments,
    feedback,
    health,
    hook_studies,
    hooks,
    hootsuite,
    studio_research,
    studio_preview,
    llm_jobs,
    monthly,
    narration,
    news,
    notifications,
    onboarding,
    operator_controls,
    patterns,
    pipeline,
    production,
    profiles,
    prompts,
    qa,
    relearning,
    repos,
    stack,
    uploads,
    video_scripts,
    videos,
    workspace_context,
)
from tce.api.routers import (
    scheduler as scheduler_router,
)
from tce.db.session import async_session
from tce.services.seed import seed_database
from tce.settings import settings
from tce.utils.logging import setup_logging


async def _mark_stale_weekly_plans_interrupted() -> None:
    """Mark any weekly_plans rows still flagged 'running' as interrupted.

    A row in this state means a `_run_deep_plan` background task was queued
    by `plan_week_deep` but never reached completion - usually because the
    server was restarted mid-run. Without this sweep the dashboard polls
    those rows forever and shows a stuck spinner.

    Postgres-native (jsonb merge) so it works on the VPS DB. SQLite local
    dev tolerates this via the @compiles JSONB shim used elsewhere.
    """
    try:
        from sqlalchemy import text

        async with async_session() as db:
            result = await db.execute(
                text(
                    "UPDATE weekly_plans "
                    "SET status = 'interrupted', "
                    "    plan_data = COALESCE(plan_data, '{}'::jsonb) || "
                    '                \'{"status":"interrupted","phase":"interrupted",'
                    '                  "phase_detail":"Server restarted during run. '
                    'Click Generate from Plan again to retry.",'
                    '                  "error":"interrupted by server restart"}\'::jsonb '
                    "WHERE status = 'running' "
                    "RETURNING id"
                )
            )
            ids = [row[0] for row in result.all()]
            await db.commit()
            if ids:
                import structlog

                structlog.get_logger().info(
                    "marked_stale_weekly_plans", count=len(ids), ids=[str(i) for i in ids]
                )
    except Exception:
        # Never block startup on cleanup. Worst case the stale row remains.
        import structlog

        structlog.get_logger().warning("mark_stale_weekly_plans.failed", exc_info=True)


async def _mark_stale_editorial_work_interrupted() -> None:
    """Background evidence runs die with the process.

    Without this, a restart leaves them showing "running" forever. Mark them as
    interrupted so coverage and the live panel stay true; unfinished sources remain
    pending for the next run. Recording uploads are NOT reset here: their steps hold
    leases, and `production.recover_media_on_startup` interrupts only dead ones.
    """
    try:
        from sqlalchemy import text

        async with async_session() as db:
            await db.execute(
                text(
                    "UPDATE evidence_collection_runs SET status = 'partial', complete = false, "
                    "current_activity = 'Interrupted by server restart; unfinished items stay "
                    "pending for the next run', finished_at = now() WHERE status = 'running'"
                )
            )
            await db.commit()
    except Exception:
        pass  # never block startup; worst case the stale row remains


async def _mark_stale_idea_research_interrupted() -> None:
    """Voice research runs as an in-process BackgroundTask and dies with the process.

    A row it left "running" answered "already running" to every later request for
    that idea. start_research also retires a row that is too old to be alive, but
    that needs a request; this says it plainly as soon as the API is back.
    """
    try:
        from tce.editorial.voice_agent import mark_interrupted_research

        await mark_interrupted_research(async_session)
    except Exception:
        import structlog

        # Never block startup; start_research retires the row when it is asked again.
        structlog.get_logger().warning("mark_stale_idea_research.failed", exc_info=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Seed database, sweep stale runs, and start background scheduler on startup."""
    try:
        async with async_session() as db:
            await seed_database(db)
            await db.commit()
    except Exception:
        pass  # DB may not be available yet (e.g., during tests)

    # Recover from a previous restart: any plan_week_deep run still flagged
    # 'running' is a ghost (its async task died with the previous process).
    await _mark_stale_weekly_plans_interrupted()
    await _mark_stale_editorial_work_interrupted()
    await _mark_stale_idea_research_interrupted()

    # Recordings left transcribing/rendering by the previous process become a visible,
    # retryable 'interrupted' state once their step lease is provably dead.
    import asyncio

    media_recovery = asyncio.create_task(production.recover_media_on_startup())
    from tce.hooks import studio_resume
    import datetime as dt
    studio_recovery = asyncio.create_task(studio_resume.recover(async_session, dt.datetime.now(dt.UTC)))
    schedule_poller = None

    # Auto-start the scheduler so recurring workflows (daily_content,
    # weekly_planning, daily_backup, etc.) fire without manual intervention.
    # Tests skip this via the TCE_DISABLE_SCHEDULER env var.
    # Schedules are OFF unless TCE_SCHEDULER_ENABLED=true: a restart must never
    # start spending on its own. TCE_DISABLE_SCHEDULER=1 still forces off.
    import os

    # Occurrence creation is owned by the VPS cron tick (see settings.content_run_poller).
    if settings.content_run_poller and os.environ.get("TCE_DISABLE_SCHEDULER") != "1":
        schedule_poller = asyncio.create_task(content_runs.poll_weekly_schedules(async_session))

    # Notification reconciler. Compares state against what he has been told once
    # a minute. It is not a hook inside the packet writer or the renderer: those
    # run as background tasks that can die, and a missed hook is a notification
    # that never arrives with nothing to show why.
    notify_poller = None
    if os.environ.get("TCE_DISABLE_SCHEDULER") != "1":
        from tce.editorial import notify as notify_service

        if notify_service.push_available():
            notify_poller = asyncio.create_task(notify_service.poll(async_session))

    # Hourly memory reading on one log line, so a leak can be told from a one-off
    # spike without anyone reading this process from outside. Read only.
    memory_poller = None
    if os.environ.get("TCE_DISABLE_SCHEDULER") != "1":
        from tce.utils import memory_probe

        memory_poller = asyncio.create_task(memory_probe.poll())

    # T-29568: the owner's trend ideas are kept ready before he asks, the way topics are:
    # every trend he has not decided on gets one idea from what he said on calls, written
    # on the subscription in the batch lane, refreshed weekly. Off in tests.
    trend_poller = None
    if os.environ.get("TCE_DISABLE_SCHEDULER") != "1":
        from tce.hooks import trend_suggest

        trend_poller = asyncio.create_task(trend_suggest.poll(async_session))

    # T-24600: the server's own writer on the team's subscription pool, so one
    # login at its limit never stops TCE. Off in tests and with TCE_POOL_WORKER=0.
    try:
        from tce.llm import pool_worker

        pool_worker.start_pool_worker(
            f"http://127.0.0.1:{os.environ.get('TCE_PORT', '8200')}",
            settings.private_access_key.get_secret_value(),
        )
    except Exception:
        import structlog

        structlog.get_logger().warning("pool_worker.start_failed", exc_info=True)

    if settings.scheduler_enabled and os.environ.get("TCE_DISABLE_SCHEDULER") != "1":
        try:
            from tce.services.scheduler import scheduler

            scheduler.start()
        except Exception:
            # Scheduler failure must never block the API from booting.
            pass

    yield

    try:
        from tce.llm import pool_worker

        pool_worker.stop_pool_worker()
    except Exception:
        pass
    media_recovery.cancel()
    studio_recovery.cancel()
    if memory_poller:
        memory_poller.cancel()
    if trend_poller:
        trend_poller.cancel()
    if notify_poller:
        notify_poller.cancel()
    if schedule_poller:
        schedule_poller.cancel()

    # Stop the scheduler on shutdown so tests/restarts don't leave
    # orphaned background tasks.
    try:
        from tce.services.scheduler import scheduler

        scheduler.stop()
    except Exception:
        pass


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    setup_logging()

    from tce.api.deps import get_workspace_id

    app = FastAPI(
        title="Team Content Engine",
        description=(
            "Agentic content engine that learns from a swipe corpus "
            "and produces daily social media packages"
        ),
        dependencies=[Depends(get_workspace_id)],
        version="0.1.0",
        lifespan=lifespan,
    )

    # A text job that is waiting for subscription capacity or failed is a clean,
    # explained 503 - never a hung request, never a silent paid fallback.
    from fastapi.responses import JSONResponse

    from tce.llm import LLMPolicyError, LLMUnavailable

    @app.exception_handler(LLMUnavailable)
    async def _llm_unavailable(_request, exc: LLMUnavailable):  # type: ignore[no-untyped-def]
        return JSONResponse(
            status_code=503,
            content={
                "detail": "Text generation is not available right now",
                "llm_status": exc.status,
                "llm_detail": exc.detail,
                "job_id": str(exc.job_id) if exc.job_id else None,
                "retry_at": exc.retry_at.isoformat() if exc.retry_at else None,
            },
        )

    @app.exception_handler(LLMPolicyError)
    async def _llm_policy(_request, exc: LLMPolicyError):  # type: ignore[no-untyped-def]
        return JSONResponse(
            status_code=500,
            content={"detail": "Blocked by subscription-only LLM policy", "reason": str(exc)},
        )

    # CORS (must be added before other middleware so it wraps outermost)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],  # Restrict in production
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # A client's own login is fenced to its workspace on every route (pure ASGI,
    # so ContextVars are untouched). Requests without such a key pass straight through.
    app.add_middleware(ScopedEditorGuard)

    # Workspace context is set via the get_workspace_id() FastAPI dependency
    # in deps.py, NOT via middleware. Starlette's BaseHTTPMiddleware (which
    # @app.middleware("http") also uses internally) breaks ContextVar propagation
    # because it runs route handlers in a separate task. Dependencies run in
    # the same task as the route handler, so ContextVars work correctly.

    # Register routers
    prefix = "/api/v1"
    app.include_router(health.router, prefix=prefix)
    app.include_router(documents.router, prefix=prefix)
    app.include_router(profiles.router, prefix=prefix)
    app.include_router(patterns.router, prefix=prefix)
    app.include_router(briefs.router, prefix=prefix)
    app.include_router(content.router, prefix=prefix)
    app.include_router(content_runs.router, prefix=prefix)
    app.include_router(qa.router, prefix=prefix)
    app.include_router(pipeline.router, prefix=prefix)
    app.include_router(costs.router, prefix=prefix)
    app.include_router(prompts.router, prefix=prefix)
    app.include_router(feedback.router, prefix=prefix)
    app.include_router(admin.router, prefix=prefix)
    app.include_router(calendar.router, prefix=prefix)
    app.include_router(scheduler_router.router, prefix=prefix)
    app.include_router(chat.router, prefix=prefix)
    app.include_router(notifications.router, prefix=prefix)
    app.include_router(experiments.router, prefix=prefix)
    app.include_router(onboarding.router, prefix=prefix)
    app.include_router(operator_controls.router, prefix=prefix)
    app.include_router(dm_fulfillment.router, prefix=prefix)
    app.include_router(relearning.router, prefix=prefix)
    app.include_router(repos.router, prefix=prefix)
    app.include_router(videos.router, prefix=prefix)
    app.include_router(video_scripts.router, prefix=prefix)
    app.include_router(narration.router, prefix=prefix)
    app.include_router(monthly.router, prefix=prefix)
    app.include_router(stack.router, prefix=prefix)
    app.include_router(workspace_context.router, prefix=prefix)
    app.include_router(uploads.router, prefix=prefix)
    # Evidence-first editorial system (private, fail-closed access per router)
    app.include_router(llm_jobs.router, prefix=prefix)
    app.include_router(evidence.router, prefix=prefix)
    app.include_router(news.router, prefix=prefix)
    app.include_router(editorial.router, prefix=prefix)
    app.include_router(production.router, prefix=prefix)
    # 3-Oct, contract C4: a filmed voice call with an agent, sent in pieces by KM BOT.
    app.include_router(agent_talks.router, prefix=prefix)
    # 9-Nov (T-19730): the book app, the owner's only.
    app.include_router(book.router, prefix=prefix)
    # 26-Nov (T-25210): the hook library, the owner's only.
    app.include_router(hook_studies.router, prefix=prefix)
    app.include_router(hooks.router, prefix=prefix)
    # 8-Dec (T-28067): Connect Hootsuite, for workspaces in TCE_HOOTSUITE_WORKSPACES only.
    # Its sign-in callback is a page at the host root (/hootsuite/callback).
    app.include_router(hootsuite.router, prefix=prefix)
    app.include_router(hootsuite.pages)
    app.include_router(studio_research.router, prefix=prefix)
    app.include_router(studio_preview.router, prefix=prefix)
    # The editorial workspace: Today, topics, the week, changes and the library.
    # Registered after the two routers above so their existing paths win any
    # overlap; these are all new paths, so nothing is shadowed today.
    app.include_router(editorial_workspace.router, prefix=prefix)
    app.include_router(editorial_workspace.production_router, prefix=prefix)
    # The voice agent's tools: find, change and undo, restore, research.
    app.include_router(editorial_voice.router, prefix=prefix)

    # Dashboard - no API prefix, served at root /dashboard
    app.include_router(dashboard.router)

    # Static file serving for rendered videos and audio
    media_dir = Path(settings.video_output_dir)
    media_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/media", StaticFiles(directory=str(media_dir)), name="media")

    # Serve OpenAI-generated image files written to local disk when S3 isn't
    # configured. Mount at /api/v1/images so URLs stamped on packages are
    # API-prefixed and stable.
    image_dir = Path(settings.image_storage_dir)
    image_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/api/v1/images", StaticFiles(directory=str(image_dir)), name="generated-images")

    return app


app = create_app()
