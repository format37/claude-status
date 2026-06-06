"""FastAPI relay: Statuspage webhook -> Telegram.

Design highlight (spec §8 D1): **ack first**. We validate + parse, then dispatch
the Telegram call as a detached background task and return 2xx immediately, so a
slow Telegram never makes Statuspage time out and quarantine the subscription.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from .config import load_config
from .telegram import TelegramClient
from .transform import transform

cfg = load_config()
logging.basicConfig(
    level=getattr(logging, cfg.log_level, logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
# Silence loggers that would leak secrets (spec §11): httpx logs the full
# sendMessage URL incl. the bot token; uvicorn's access log records the webhook
# path incl. STATUSPAGE_SECRET (disabled via --no-access-log in the Dockerfile).
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
log = logging.getLogger("relay")

_background_tasks: set[asyncio.Task] = set()


@asynccontextmanager
async def lifespan(app: FastAPI):
    timeout = httpx.Timeout(15.0, connect=5.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        app.state.telegram = TelegramClient(
            client,
            cfg.tg_bot_token,
            cfg.tg_chat_ids,
            parse_mode=cfg.tg_parse_mode,
            disable_notification=cfg.tg_disable_notification,
            max_retries=cfg.max_retries,
        )
        log.info(
            "relay up: chats=%d auth=%s filter=%s webhook_path=%s",
            len(cfg.tg_chat_ids),
            "on" if cfg.secret_required else "OFF",
            sorted(cfg.component_filter) or "all",
            cfg.webhook_path,
        )
        yield
        if _background_tasks:  # let in-flight sends finish, but bound the wait
            try:
                await asyncio.wait_for(
                    asyncio.gather(*_background_tasks, return_exceptions=True),
                    timeout=8,
                )
            except asyncio.TimeoutError:
                log.warning("shutdown: %d telegram send(s) still in flight, abandoning",
                            len(_background_tasks))


app = FastAPI(title="Statuspage → Telegram relay", lifespan=lifespan)


@app.get("/healthz")
async def healthz():
    return JSONResponse({"status": "ok"})


def _dispatch(text: str) -> None:
    """Fire-and-forget Telegram send; keep a ref so the task isn't GC'd."""
    task = asyncio.create_task(app.state.telegram.broadcast(text))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


@app.post(cfg.webhook_path + "/{secret}")
async def webhook(secret: str, request: Request):
    # Compare bytes: hmac.compare_digest raises TypeError on non-ASCII str, and
    # the {secret} segment is attacker-controlled — bytes keep it a clean 403.
    if cfg.secret_required and not hmac.compare_digest(
        secret.encode("utf-8"), cfg.statuspage_secret.encode("utf-8")
    ):
        log.warning("rejected webhook: bad secret")
        return Response(status_code=403)

    raw = await request.body()
    try:
        payload = json.loads(raw) if raw else {}
    except (json.JSONDecodeError, UnicodeDecodeError):
        log.info("ignored non-JSON webhook body (%d bytes)", len(raw))
        return JSONResponse({"status": "ignored"})

    if not isinstance(payload, dict):
        log.info("ignored webhook: top-level payload is not an object")
        return JSONResponse({"status": "ignored"})

    # Optional component allow-list (kept out of transform to keep it pure).
    if cfg.component_filter and isinstance(payload.get("component"), dict):
        cname = payload["component"].get("name")
        if cname not in cfg.component_filter:
            log.info("filtered component update name=%r", cname)
            return JSONResponse({"status": "filtered"})

    text = transform(payload)
    if not text:
        log.info("no message produced (test ping / unknown shape)")
        return JSONResponse({"status": "ignored"})

    # One structured line per accepted webhook (no secrets, no token).
    if isinstance(payload.get("incident"), dict):
        inc = payload["incident"]
        log.info("incident name=%r status=%s impact=%s -> dispatch",
                 inc.get("name"), inc.get("status"), inc.get("impact"))
    else:
        comp = payload.get("component") or {}
        upd = payload.get("component_update") or {}
        log.info("component name=%r %s->%s -> dispatch",
                 comp.get("name"), upd.get("old_status"), upd.get("new_status"))

    _dispatch(text)  # ack-first (D1): return now, deliver in the background
    return JSONResponse({"status": "accepted"})
