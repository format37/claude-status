# Statuspage → Telegram Relay — Technical Specification

**Version:** 1.0
**Status:** Ready to implement
**Owner:** DNK Tech
**Target:** single-container service on a VPS, deployable in one session

---

## 1. Problem statement

`status.claude.com` runs on Atlassian Statuspage. Its only push mechanism for
custom integrations is a **webhook**: an HTTP `POST` with a Statuspage-defined
JSON body (an *incident update* or a *component status change*). The body shape
and the request URL are fully controlled by Statuspage — there is no template
substitution.

Telegram has **no incoming-webhook concept** (unlike Slack/Discord). The only
way to post a message is the Bot API `sendMessage`, which requires
`{chat_id, text}`. The two formats are incompatible, so Statuspage cannot be
pointed directly at `api.telegram.org`.

This service is the adapter that sits between them:

```
status.claude.com ──POST(statuspage json)──▶ relay ──POST sendMessage──▶ Telegram Bot API ──▶ group
```

A working single-file prototype already exists (`statuspage_relay.py`). This spec
productionises it: containerisation, TLS, config hardening, observability, tests,
and a repeatable deploy.

---

## 2. Goals / Non-goals

**Goals**
- Receive Statuspage webhooks (incident + component payloads) over HTTPS.
- Authenticate inbound requests without relying on source IP.
- Transform each payload into a readable Telegram message and deliver it.
- Never cause Statuspage to time out or quarantine the subscription.
- Be stateless, dependency-light, and trivially redeployable from a repo.

**Non-goals (v1)**
- No UI, no database, no persistence.
- No multi-tenant / multi-page support (one status page → one (set of) chat(s)).
- No incident analytics, deduplication, or postmortem rendering.
- No Slack/Discord targets (Statuspage already integrates with those natively).

---

## 3. Architecture

A single application container behind a reverse proxy that terminates TLS.

| Layer | Component | Responsibility |
|---|---|---|
| Edge | Caddy 2 (or Traefik) | TLS termination (Let's Encrypt, automatic), HTTP→HTTPS redirect, reverse proxy to the app |
| App | FastAPI + Uvicorn | Auth, payload parsing, transform, Telegram delivery, health endpoint |
| Outbound | httpx → Telegram Bot API | `sendMessage` with bounded retry |

Stateless: any instance can handle any request; horizontal scaling is possible
but unnecessary (volume is a handful of messages per incident).

**Why a reverse proxy and not Uvicorn on :443 directly:** the secret travels in
the URL, so HTTPS is mandatory; Caddy provides automatic certificate issuance and
renewal with a 3-line config, and keeps the app server off the public interface.

---

## 4. Tech stack

- **Language:** Python 3.12
- **Web framework:** FastAPI (async; matches the existing MCP stack)
- **Server:** Uvicorn (`uvicorn[standard]`)
- **HTTP client:** httpx (async)
- **Edge / TLS:** Caddy 2
- **Packaging:** Docker + Docker Compose
- **Tests:** pytest

Keep the dependency surface minimal. Pin exact versions in `requirements.txt`
before deploying.

---

## 5. Interface contracts

### 5.1 Inbound — HTTP endpoints exposed by the relay

| Method | Path | Auth | Response | Notes |
|---|---|---|---|---|
| `POST` | `{WEBHOOK_PATH}/{secret}` | secret in path | `200` always (after auth) | The Statuspage subscription target |
| `GET`  | `/healthz` | none | `200 {"status":"ok"}` | Liveness / uptime monitor / container healthcheck |

Rules for the webhook endpoint:
- If `STATUSPAGE_SECRET` is set and the `{secret}` path segment does not match →
  `403`, no body forwarded.
- On any accepted request, **return `2xx` within 30 s** regardless of downstream
  outcome (see §8, D1). Statuspage treats `3xx` and timeouts as failures.
- Unknown / non-JSON / test-ping bodies → log and return `200` (do not error).

### 5.2 Inbound — Statuspage payloads (fields consumed)

Statuspage sends one of two shapes. Only the fields below are required; ignore
the rest. Full reference: Atlassian "Enable webhook notifications" (see §13).

**Incident update**
```json
{
  "page":     { "status_indicator": "minor", "status_description": "..." },
  "incident": {
    "name":     "Elevated API errors",
    "status":   "investigating | identified | monitoring | resolved | postmortem",
    "impact":   "none | minor | major | critical | maintenance",
    "shortlink":"https://stspg.io/...",
    "incident_updates": [
      { "body": "We are investigating...", "status": "investigating", "created_at": "..." }
    ]
  }
}
```
> `incident_updates[0]` is the **newest** update. Use it as the message body.

**Component status change**
```json
{
  "page": { "status_indicator": "major", "status_description": "..." },
  "component_update": {
    "old_status": "operational",
    "new_status": "degraded_performance | partial_outage | major_outage | operational | under_maintenance",
    "component_id": "...",
    "created_at": "..."
  },
  "component": { "name": "API", "status": "degraded_performance" }
}
```

Branch on the presence of the `incident` vs `component_update` key.

### 5.3 Outbound — Telegram Bot API

```
POST https://api.telegram.org/bot<TG_BOT_TOKEN>/sendMessage
Content-Type: application/json

{
  "chat_id": "<TG_CHAT_ID>",
  "text":    "<= 4096 chars, HTML-formatted>",
  "parse_mode": "HTML",
  "link_preview_options": { "is_disabled": true },
  "disable_notification": false
}
```
- `disable_web_page_preview: true` (legacy) is equivalent and also accepted.
- Success: `200 {"ok": true, ...}`. On `429`, honour `parameters.retry_after`.

---

## 6. Message formatting spec

All dynamic values are **HTML-escaped** before insertion (incident bodies may
contain HTML). `parse_mode` is `HTML`. Total text is truncated to 4096 chars; if
truncated, cut the incident body and append `…`.

**Incident →**
```
{impact_emoji} <b>{incident.name}</b>
Status: <b>{incident.status}</b> • Impact: {incident.impact}

{incident.incident_updates[0].body}

<a href="{incident.shortlink}">View on status page</a>
```

**Component →**
```
{status_emoji(new_status)} <b>{component.name}</b>
{old_status} → <b>{new_status}</b>
```

**Emoji maps**

| impact | emoji | | component status | emoji |
|---|---|---|---|---|
| critical | 🔴 | | major_outage | 🔴 |
| major | 🟠 | | partial_outage | 🟠 |
| minor | 🟡 | | degraded_performance | 🟡 |
| maintenance | 🔧 | | under_maintenance | 🔧 |
| none | 🟢 | | operational | 🟢 |

| incident status | emoji |
|---|---|
| investigating | 🔍 |
| identified | 🟠 |
| monitoring | 👀 |
| resolved | ✅ |
| postmortem | 📝 |

Fallback emoji: 📣 (incident) / ⚠️ (component) for unmapped values.

---

## 7. Configuration (12-factor, all via env)

Fail fast on startup if a required variable is missing.

| Variable | Required | Default | Description |
|---|---|---|---|
| `TG_BOT_TOKEN` | yes | — | Bot token from BotFather |
| `TG_CHAT_ID` | yes | — | Target chat id; **comma-separated** for fan-out to multiple chats |
| `STATUSPAGE_SECRET` | strongly recommended | "" (check disabled) | Unguessable path segment; ≥128 bits |
| `DOMAIN` | yes (for Caddy) | — | FQDN that resolves to the VPS; used for TLS |
| `WEBHOOK_PATH` | no | `/webhook` | Base path before the secret |
| `LOG_LEVEL` | no | `INFO` | Python logging level |
| `PORT` | no | `8099` | Internal Uvicorn port |
| `TG_PARSE_MODE` | no | `HTML` | `HTML` or `MarkdownV2` |
| `TG_DISABLE_NOTIFICATION` | no | `false` | Silent delivery |
| `COMPONENT_FILTER` | no | "" (all) | Comma list of component names to forward; empty = forward all |
| `MAX_RETRIES` | no | `3` | Telegram retries on `429`/`5xx` |

Secrets are injected at runtime (`.env` / compose `env_file`), never baked into
the image, never logged.

---

## 8. Design decisions

| # | Decision | Rationale |
|---|---|---|
| D1 | **Ack first, send in background.** Return `200` immediately; perform the Telegram call in a background task. | Statuspage requires `2xx` within 30 s. A slow/hanging Telegram request must never cause a timeout → quarantine. |
| D2 | **At-least-once, no dedup (v1).** | Duplicate status alerts are harmless; dedup requires persistent state. Deferred. |
| D3 | **Escape all dynamic text; `parse_mode=HTML`.** | Incident bodies can include HTML — escaping prevents Telegram `400`s from malformed markup and any injection. |
| D4 | **Truncate to 4096 chars.** | Telegram hard limit. |
| D5 | **Forward all component updates (filter optional).** | Simpler; `COMPONENT_FILTER` available if a major incident gets chatty. |
| D6 | **Auth via secret-in-path, not IP allowlist.** | Statuspage source IPs rotate without notice and there is no HMAC signature. |
| D7 | **Stateless, no DB.** | Pure transform; nothing to persist in v1. |

---

## 9. Project layout

```
statuspage-telegram-relay/
├── app/
│   ├── __init__.py
│   ├── main.py          # FastAPI app + routes (POST webhook, GET healthz)
│   ├── transform.py     # pure: statuspage payload (dict) -> message text (str|None)
│   ├── telegram.py      # async sendMessage client with bounded retry
│   └── config.py        # env loading + startup validation
├── tests/
│   ├── fixtures/incident.json
│   ├── fixtures/component.json
│   └── test_transform.py
├── Dockerfile
├── docker-compose.yml
├── Caddyfile
├── .env.example
├── requirements.txt
└── README.md
```

`transform.py` is the only logic worth unit-testing in depth — keep it a pure
function with no I/O so the two fixtures fully cover it.

---

## 10. Infrastructure files (turnkey)

### Dockerfile
```dockerfile
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
RUN useradd -m -u 10001 appuser && chown -R appuser /app
USER appuser
EXPOSE 8099
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8099"]
```

### docker-compose.yml
```yaml
services:
  relay:
    build: .
    restart: unless-stopped
    env_file: .env
    expose: ["8099"]
    healthcheck:
      test: ["CMD", "python", "-c",
             "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8099/healthz').status==200 else 1)"]
      interval: 30s
      timeout: 5s
      retries: 3

  caddy:
    image: caddy:2
    restart: unless-stopped
    depends_on: [relay]
    env_file: .env          # exposes ${DOMAIN} to the Caddyfile
    ports: ["80:80", "443:443"]
    volumes:
      - ./Caddyfile:/etc/caddy/Caddyfile:ro
      - caddy_data:/data
      - caddy_config:/config

volumes:
  caddy_data:
  caddy_config:
```

### Caddyfile
```
{$DOMAIN} {
    reverse_proxy relay:8099
}
```
Caddy obtains and renews the certificate automatically once `DOMAIN` resolves to
this host and ports 80/443 are reachable.

### .env.example
```
TG_BOT_TOKEN=replace-me
TG_CHAT_ID=-5157335924
STATUSPAGE_SECRET=replace-with-output-of-openssl-rand-hex-16
DOMAIN=status-relay.example.com
LOG_LEVEL=INFO
```

### requirements.txt
```
fastapi==<pin>
uvicorn[standard]==<pin>
httpx==<pin>
```

---

## 11. Security

- **HTTPS only** — enforced by Caddy; the app never listens publicly in plaintext.
- **Secret path** — `403` on mismatch; generate with `openssl rand -hex 16`
  (128-bit). Treat it as a bearer token.
- **No IP allowlist** — Statuspage IPs rotate; the secret is the control.
- **No secrets in logs** — never log `TG_BOT_TOKEN` or `STATUSPAGE_SECRET`; log
  incident name/status and the Telegram HTTP status only.
- **Container hardening** — non-root user, slim base image, secrets via runtime
  env; add `.env` to `.gitignore`.
- **Defense in depth (optional)** — a low rate-limit at the proxy; volume is tiny
  so a conservative cap is safe.

---

## 12. Observability & operations

- **Logging:** Python `logging` at `LOG_LEVEL`; one structured line per webhook
  (type, incident/component name, resulting Telegram status).
- **Health:** `GET /healthz` for the Docker healthcheck and an external uptime
  monitor (e.g. UptimeRobot) so you're alerted if the *relay itself* dies.
- **Restart policy:** `unless-stopped` (compose) — survives reboots.
- **Updates:** `git pull && docker compose up -d --build`.

**Troubleshooting**
- No message after registering → confirm `/healthz` is reachable over HTTPS and
  fire the synthetic payload (§ Testing). Statuspage stays silent until Claude
  next changes status — that silence is normal.
- Telegram `chat not found` / `bot was kicked` → the bot must be a member of the
  group (admin for a channel).
- Messages suddenly stop → if the group was upgraded to a **supergroup**, its id
  changes to a `-100…` form; update `TG_CHAT_ID`.

---

## Testing strategy

**Unit (pytest):** feed `tests/fixtures/incident.json` and `component.json` into
`transform()` and assert the produced text (emoji, escaping, truncation).
Also assert: bad secret → `403`; empty/unknown body → `200` with no send.

**Integration (synthetic, no real outage needed):**
```bash
# liveness
curl https://$DOMAIN/healthz

# end-to-end: fake Statuspage incident -> message should land in the group
curl -X POST "https://$DOMAIN/webhook/$STATUSPAGE_SECRET" \
  -H "Content-Type: application/json" \
  -d '{
    "page": {"status_indicator":"minor","status_description":"Partial Outage"},
    "incident": {
      "name":"Elevated API errors","status":"investigating","impact":"minor",
      "shortlink":"https://status.claude.com",
      "incident_updates":[{"body":"We are investigating elevated error rates.","status":"investigating"}]
    }
  }'
```

---

## Deployment checklist (today)

1. **DNS** — point `DOMAIN` (a subdomain is fine) at the VPS public IP (A record).
2. **VPS prep** — install Docker Engine + Compose plugin; ensure ports **80** and
   **443** are open in the firewall/security group.
3. **Repo** — clone; `cp .env.example .env`; fill `TG_BOT_TOKEN`, `TG_CHAT_ID`,
   `DOMAIN`, and `STATUSPAGE_SECRET=$(openssl rand -hex 16)`.
4. **Up** — `docker compose up -d --build`; Caddy issues TLS automatically.
5. **Verify** — `/healthz` returns `200`; the synthetic POST lands a message.
6. **Register** — on `status.claude.com` → *Subscribe to updates* → **Webhook**
   tab → URL `https://$DOMAIN/webhook/<secret>` + any email you control (used only
   for the unsubscribe link).
7. **Rotate the bot token** — it has been shared in plaintext during prototyping;
   `@BotFather` → `/revoke`, then put the new token only in `.env`.

---

## Future enhancements (out of scope for v1)

- Dedup by `incident_updates[].id` (needs a small persistent store, e.g. SQLite).
- `COMPONENT_FILTER` wired to per-chat routing (different components → different chats).
- Prometheus `/metrics` endpoint.
- RSS-poll fallback (`https://status.claude.com/history.rss`) for environments
  where no inbound endpoint can be exposed.
- Per-severity notification toggles (`disable_notification` for `minor`/`none`).

---

## 13. References

- Atlassian Statuspage — *Enable webhook notifications* (payload schemas, the
  2xx-within-30s requirement, rotating source IPs):
  `https://support.atlassian.com/statuspage/docs/enable-webhook-notifications/`
- Telegram Bot API — `sendMessage` (parameters, 4096-char limit, rate limits):
  `https://core.telegram.org/bots/api#sendmessage`
- Claude status page (subscribe): `https://status.claude.com`
