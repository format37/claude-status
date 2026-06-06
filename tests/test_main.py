"""HTTP-level tests: auth, ack-first dispatch, health (spec §5.1, §8 D1)."""
import dataclasses
import json
import pathlib

import pytest
from fastapi.testclient import TestClient

import app.main as main
from app.main import app, cfg

FIXTURES = pathlib.Path(__file__).parent / "fixtures"
GOOD_URL = f"{cfg.webhook_path}/{cfg.statuspage_secret}"


class _FakeTelegram:
    def __init__(self):
        self.sent: list[str] = []

    async def broadcast(self, text: str):
        self.sent.append(text)
        return [200]


@pytest.fixture
def client_and_tg():
    with TestClient(app) as client:
        fake = _FakeTelegram()
        client.app.state.telegram = fake  # replace real client for the test
        yield client, fake


def test_healthz(client_and_tg):
    client, _ = client_and_tg
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_bad_secret_is_403_and_no_send(client_and_tg):
    client, fake = client_and_tg
    resp = client.post(f"{cfg.webhook_path}/wrong-secret", json={"incident": {"name": "x"}})
    assert resp.status_code == 403
    assert fake.sent == []


def test_non_ascii_secret_is_403_not_500(client_and_tg):
    # hmac.compare_digest raises TypeError on non-ASCII str; bytes keep it a 403.
    client, fake = client_and_tg
    resp = client.post(f"{cfg.webhook_path}/héllo-世界", json={"incident": {"name": "x"}})
    assert resp.status_code == 403
    assert fake.sent == []


def test_incident_accepted_and_dispatched(client_and_tg):
    client, fake = client_and_tg
    payload = json.loads((FIXTURES / "incident.json").read_text())
    resp = client.post(GOOD_URL, json=payload)
    assert resp.status_code == 200
    assert resp.json() == {"status": "accepted"}
    assert len(fake.sent) == 1
    assert "Elevated API errors" in fake.sent[0]


def test_empty_body_is_200_no_send(client_and_tg):
    client, fake = client_and_tg
    resp = client.post(GOOD_URL, content=b"")
    assert resp.status_code == 200
    assert fake.sent == []


def test_unknown_json_is_200_no_send(client_and_tg):
    client, fake = client_and_tg
    resp = client.post(GOOD_URL, json={"hello": "world"})
    assert resp.status_code == 200
    assert fake.sent == []


def test_non_json_is_200_no_send(client_and_tg):
    client, fake = client_and_tg
    resp = client.post(GOOD_URL, content=b"\xff\xfe not json")
    assert resp.status_code == 200
    assert fake.sent == []


def test_component_filter_blocks_unlisted(monkeypatch, client_and_tg):
    client, fake = client_and_tg
    filtered_cfg = dataclasses.replace(cfg, component_filter=frozenset({"Only This"}))
    monkeypatch.setattr(main, "cfg", filtered_cfg)
    payload = json.loads((FIXTURES / "component.json").read_text())
    resp = client.post(GOOD_URL, json=payload)
    assert resp.status_code == 200
    assert resp.json() == {"status": "filtered"}
    assert fake.sent == []
