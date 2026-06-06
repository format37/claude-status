"""Environment configuration with fail-fast validation (12-factor).

All knobs come from the environment (see .env.example). Required variables are
checked at import time so the container crashes loudly instead of silently
mis-delivering.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass

log = logging.getLogger("relay.config")


class ConfigError(RuntimeError):
    """Raised when required configuration is missing or malformed."""


def _split_csv(raw: str) -> list[str]:
    return [item.strip() for item in raw.split(",") if item.strip()]


def _normalize_path(raw: str) -> str:
    """Force a single leading slash, drop trailing slash; never empty."""
    cleaned = "/" + raw.strip().strip("/")
    return cleaned if cleaned != "/" else "/webhook"


def _as_bool(raw: str) -> bool:
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Config:
    tg_bot_token: str
    tg_chat_ids: tuple[str, ...]
    statuspage_secret: str
    webhook_path: str
    log_level: str
    port: int
    tg_parse_mode: str
    tg_disable_notification: bool
    component_filter: frozenset[str]
    max_retries: int

    @property
    def secret_required(self) -> bool:
        return bool(self.statuspage_secret)


def load_config(env: dict[str, str] | None = None) -> Config:
    env = os.environ if env is None else env

    missing = [k for k in ("TG_BOT_TOKEN", "TG_CHAT_ID") if not env.get(k, "").strip()]
    if missing:
        raise ConfigError(
            "Missing required environment variable(s): " + ", ".join(missing)
        )

    chat_ids = tuple(_split_csv(env["TG_CHAT_ID"]))
    if not chat_ids:
        raise ConfigError("TG_CHAT_ID is set but contains no usable chat id")

    try:
        port = int(env.get("PORT", "8099"))
        max_retries = int(env.get("MAX_RETRIES", "3"))
    except ValueError as exc:
        raise ConfigError(f"PORT / MAX_RETRIES must be integers: {exc}") from exc

    secret = env.get("STATUSPAGE_SECRET", "").strip()
    if not secret:
        log.warning(
            "STATUSPAGE_SECRET is not set — the webhook endpoint is UNAUTHENTICATED. "
            "Generate one with `openssl rand -hex 16` before exposing this publicly."
        )

    # The message builder (transform.py) emits HTML only. Reject any other mode
    # at startup instead of silently shipping HTML tagged as MarkdownV2, which
    # Telegram 400s on every message.
    parse_mode = (env.get("TG_PARSE_MODE", "HTML").strip() or "HTML")
    if parse_mode.upper() != "HTML":
        raise ConfigError(
            f"TG_PARSE_MODE={parse_mode!r} is not supported — the relay produces "
            "HTML markup only. Set TG_PARSE_MODE=HTML or leave it unset."
        )

    return Config(
        tg_bot_token=env["TG_BOT_TOKEN"].strip(),
        tg_chat_ids=chat_ids,
        statuspage_secret=secret,
        webhook_path=_normalize_path(env.get("WEBHOOK_PATH", "/webhook")),
        log_level=(env.get("LOG_LEVEL", "INFO").strip().upper() or "INFO"),
        port=port,
        tg_parse_mode="HTML",
        tg_disable_notification=_as_bool(env.get("TG_DISABLE_NOTIFICATION", "false")),
        component_filter=frozenset(_split_csv(env.get("COMPONENT_FILTER", ""))),
        max_retries=max(0, max_retries),
    )
