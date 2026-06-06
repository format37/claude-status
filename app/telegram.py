"""Async Telegram `sendMessage` client with bounded retry.

Never logs the bot token (it lives only in the URL, which is never logged).
"""
from __future__ import annotations

import asyncio
import logging
from typing import Iterable

import httpx

log = logging.getLogger("relay.telegram")

_TELEGRAM_TEXT_LIMIT = 4096
_MAX_BACKOFF = 10
_MAX_RETRY_AFTER = 30


class TelegramClient:
    def __init__(
        self,
        client: httpx.AsyncClient,
        bot_token: str,
        chat_ids: Iterable[str],
        parse_mode: str = "HTML",
        disable_notification: bool = False,
        max_retries: int = 3,
    ) -> None:
        self._client = client
        self._url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
        self._chat_ids = list(chat_ids)
        self._parse_mode = parse_mode
        self._disable_notification = disable_notification
        self._max_retries = max_retries

    async def broadcast(self, text: str) -> list[object]:
        """Fan a message out to every configured chat; never raises."""
        results = await asyncio.gather(
            *(self._send_one(cid, text) for cid in self._chat_ids),
            return_exceptions=True,
        )
        for cid, res in zip(self._chat_ids, results):
            if isinstance(res, Exception):
                log.error("telegram send raised chat=%s err=%s", cid, res)
        return list(results)

    async def _send_one(self, chat_id: str, text: str):
        payload = {
            "chat_id": chat_id,
            "text": text[:_TELEGRAM_TEXT_LIMIT],
            "parse_mode": self._parse_mode,
            "link_preview_options": {"is_disabled": True},
            "disable_notification": self._disable_notification,
        }
        attempt = 0
        while True:
            attempt += 1
            try:
                resp = await self._client.post(self._url, json=payload)
            except httpx.HTTPError as exc:
                if attempt > self._max_retries:
                    log.error("telegram transport error chat=%s attempts=%d err=%s",
                              chat_id, attempt, exc)
                    return None
                await asyncio.sleep(min(2 ** (attempt - 1), _MAX_BACKOFF))
                continue

            code = resp.status_code
            if code == 200:
                log.info("telegram ok chat=%s", chat_id)
                return code
            if code == 429:
                retry_after = 1
                try:
                    retry_after = int(resp.json().get("parameters", {}).get("retry_after", 1))
                except Exception:  # noqa: BLE001 — best effort
                    pass
                if attempt > self._max_retries:
                    log.error("telegram 429 giving up chat=%s", chat_id)
                    return code
                await asyncio.sleep(min(retry_after, _MAX_RETRY_AFTER))
                continue
            if 500 <= code < 600:
                if attempt > self._max_retries:
                    log.error("telegram %d giving up chat=%s", code, chat_id)
                    return code
                await asyncio.sleep(min(2 ** (attempt - 1), _MAX_BACKOFF))
                continue

            # Other 4xx: not retryable (bad chat id, kicked, malformed markup).
            # Response body carries no secret — safe to log a snippet for triage.
            log.error("telegram %d chat=%s body=%s", code, chat_id, resp.text[:300])
            return code
