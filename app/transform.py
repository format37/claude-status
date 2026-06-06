"""Pure transforms: Statuspage webhook payload (dict) -> Telegram message text.

No I/O, no config — fully covered by tests/fixtures/{incident,component}.json.
Returns the message string, or None when the payload should be skipped.
"""
from __future__ import annotations

import html

TELEGRAM_MAX = 4096

_IMPACT_EMOJI = {
    "critical": "🔴",
    "major": "🟠",
    "minor": "🟡",
    "maintenance": "🔧",
    "none": "🟢",
}
_INCIDENT_STATUS_EMOJI = {
    "investigating": "🔍",
    "identified": "🟠",
    "monitoring": "👀",
    "resolved": "✅",
    "postmortem": "📝",
}
_COMPONENT_STATUS_EMOJI = {
    "major_outage": "🔴",
    "partial_outage": "🟠",
    "degraded_performance": "🟡",
    "under_maintenance": "🔧",
    "operational": "🟢",
}
_INCIDENT_FALLBACK = "📣"
_COMPONENT_FALLBACK = "⚠️"


def _esc(value) -> str:
    """HTML-escape any value (incl. quotes, for use inside attributes)."""
    return html.escape("" if value is None else str(value))


def _safe_clamp(text: str, limit: int = TELEGRAM_MAX) -> str:
    """Last-resort hard cap that won't split a trailing HTML entity or tag.

    Normal truncation happens body-only in _fit_body; this only fires for the
    pathological case where the title/link alone already exceed the limit.
    """
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if cut.rfind("&") > cut.rfind(";"):   # dangling partial entity (e.g. '&am')
        cut = cut[: cut.rfind("&")]
    if cut.rfind("<") > cut.rfind(">"):   # dangling partial tag (e.g. '<a hre')
        cut = cut[: cut.rfind("<")]
    return cut


def _fit_body(raw: str, budget: int) -> str:
    """Escape `raw` so the result fits in `budget` chars; append '…' if cut.

    Truncates the *raw* text and escapes afterwards, so a multi-char HTML entity
    (e.g. ``&amp;``) is never split — which would make Telegram reject the
    message with a 400.
    """
    escaped = html.escape(raw)
    if len(escaped) <= budget:
        return escaped
    if budget <= 1:
        return "…"
    target = budget - 1  # leave room for the ellipsis
    lo, hi = 0, len(raw)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if len(html.escape(raw[:mid])) <= target:
            lo = mid
        else:
            hi = mid - 1
    return html.escape(raw[:lo]) + "…"


def transform(payload: dict) -> str | None:
    """Map a Statuspage webhook payload to Telegram message text (or None)."""
    if not isinstance(payload, dict):
        return None
    if isinstance(payload.get("incident"), dict):
        return _incident(payload["incident"])
    if isinstance(payload.get("component_update"), dict):
        return _component(payload)
    return None


def _incident(incident: dict) -> str | None:
    name = incident.get("name")
    if not name:
        return None

    impact_raw = incident.get("impact", "none")
    status_raw = incident.get("status", "")
    lead = _IMPACT_EMOJI.get(str(impact_raw).lower(), _INCIDENT_FALLBACK)
    status_emoji = _INCIDENT_STATUS_EMOJI.get(str(status_raw).lower(), "")

    updates = incident.get("incident_updates") or []
    body = ""
    if isinstance(updates, list) and updates and isinstance(updates[0], dict):
        body = updates[0].get("body") or ""
    shortlink = incident.get("shortlink") or ""

    status_label = (f"{status_emoji} " if status_emoji else "") + f"<b>{_esc(status_raw)}</b>"
    head = (
        f"{lead} <b>{_esc(name)}</b>\n"
        f"Status: {status_label} • Impact: {_esc(impact_raw)}"
    )
    foot = f'<a href="{_esc(shortlink)}">View on status page</a>' if shortlink else ""
    after = ("\n\n" + foot) if foot else ""

    if not body:
        return _safe_clamp(head + after)

    # Trim only the body so the 4096 cap never eats the title/link (spec §6).
    overhead = len(head) + 2 + len(after)  # 2 == the "\n\n" before the body
    body_html = _fit_body(body, max(TELEGRAM_MAX - overhead, 1))
    return _safe_clamp(head + "\n\n" + body_html + after)


def _component(payload: dict) -> str:
    component = payload.get("component") or {}
    update = payload.get("component_update") or {}
    name = component.get("name") or "Component"
    new_status = str(update.get("new_status") or component.get("status") or "").lower()
    old_status = str(update.get("old_status") or "").lower()
    emoji = _COMPONENT_STATUS_EMOJI.get(new_status, _COMPONENT_FALLBACK)
    msg = (
        f"{emoji} <b>{_esc(name)}</b>\n"
        f"{_esc(old_status)} → <b>{_esc(new_status)}</b>"
    )
    return _safe_clamp(msg)
