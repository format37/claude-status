# Statuspage → Telegram relay

Adapter that receives [`status.claude.com`](https://status.claude.com) webhooks
(Atlassian Statuspage) and forwards each incident / component update to a
Telegram chat via the Bot API — in production, the
[t.me/status_claude_com](https://t.me/status_claude_com) channel. Statuspage can only POST a fixed JSON body and
Telegram has no incoming-webhook concept, so this small FastAPI service bridges
the two.

Full design: [`docs/statuspage-telegram-relay-spec.md`](docs/statuspage-telegram-relay-spec.md).

```
status.claude.com ──POST(statuspage json)──▶ relay ──sendMessage──▶ Telegram ──▶ chat
```

## Endpoints

| Method | Path | Auth | Response |
|---|---|---|---|
| `POST` | `{WEBHOOK_PATH}/{secret}` | secret in path | `200` (after auth), `403` on bad secret |
| `GET`  | `/healthz` | none | `200 {"status":"ok"}` |

**Ack-first:** the webhook validates + parses, dispatches the Telegram send as a
detached background task, and returns `2xx` immediately — Statuspage requires a
response within 30 s or it quarantines the subscription (spec §8 D1).

## Configuration (all via env — see `.env.example`)

| Variable | Required | Default | Notes |
|---|---|---|---|
| `TG_BOT_TOKEN` | yes | — | BotFather token |
| `TG_CHAT_ID` | yes | — | `-100…` id or `@username`; comma-separated for fan-out |
| `STATUSPAGE_SECRET` | recommended | "" (auth off) | `openssl rand -hex 16` |
| `WEBHOOK_PATH` | no | `/webhook` | base path before the secret |
| `LOG_LEVEL` | no | `INFO` | |
| `PORT` | no | `8099` | internal Uvicorn port |
| `TG_PARSE_MODE` | no | `HTML` | HTML only — any other value is rejected at startup |
| `TG_DISABLE_NOTIFICATION` | no | `false` | silent delivery |
| `COMPONENT_FILTER` | no | "" (all) | comma list of component names to forward |
| `MAX_RETRIES` | no | `3` | Telegram retries on 429/5xx |

`DOMAIN` from the spec is **not** used by the app — it only matters for a
standalone bundled-Caddy deploy.

## Tests

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest -q
```

## Deploy — scriptlab VPS (shared Caddy)

This host already runs a `reverse-proxy` (Caddy 2) container that terminates TLS
for `scriptlab.duckdns.org` and reaches services over the external `mcp-shared`
network. So this service ships **without its own Caddy** and **publishes no host
ports** (`docker-compose.yml` reflects that).

```bash
# on the VPS
cd ~ && git clone https://github.com/format37/claude-status.git
cd claude-status

# .env — dedicated bot + a fresh secret. @relaybot must be an administrator
# of the target channel with the "Post messages" right; -1003993601384 is the
# numeric id of t.me/status_claude_com (numeric ids survive channel renames).
cat > .env <<EOF
TG_BOT_TOKEN=<@relaybot token from @BotFather>
TG_CHAT_ID=-1003993601384
STATUSPAGE_SECRET=$(openssl rand -hex 16)
LOG_LEVEL=INFO
EOF

./compose.sh
```

Wire it into the shared proxy — paste `deploy/caddy-snippet.caddy` into the
`scriptlab.duckdns.org { … }` block of `~/reverse-proxy/Caddyfile`, then:

```bash
sudo docker exec reverse-proxy caddy reload --config /etc/caddy/Caddyfile
```

Public URLs (the `/claude-status` prefix is stripped by `handle_path`):

- Health: `https://scriptlab.duckdns.org/claude-status/healthz`
- Webhook: `https://scriptlab.duckdns.org/claude-status/webhook/<STATUSPAGE_SECRET>`

### Verify

```bash
curl https://scriptlab.duckdns.org/claude-status/healthz   # {"status":"ok"}

curl -X POST "https://scriptlab.duckdns.org/claude-status/webhook/<secret>" \
  -H "Content-Type: application/json" \
  -d '{"page":{"status_indicator":"minor"},
       "incident":{"name":"Elevated API errors","status":"investigating",
       "impact":"minor","shortlink":"https://status.claude.com",
       "incident_updates":[{"body":"We are investigating."}]}}'
```

## Register on Statuspage

`status.claude.com` → **Subscribe to updates** → **Webhook** tab →
URL `https://scriptlab.duckdns.org/claude-status/webhook/<secret>` + any email
you control (used only for the unsubscribe link). Statuspage stays silent until
Claude next changes status — that silence is normal; use the synthetic POST
above to confirm end-to-end delivery.

## Update

```bash
cd ~/claude-status && git pull && ./compose.sh
```
