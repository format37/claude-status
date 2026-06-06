"""Unit tests for the pure transform (spec §6)."""
import json
import pathlib

from app.transform import TELEGRAM_MAX, transform

FIXTURES = pathlib.Path(__file__).parent / "fixtures"


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def test_incident_message():
    msg = transform(_load("incident.json"))
    # leading emoji = impact (minor -> 🟡); status emoji on the Status line
    assert msg.startswith("🟡 <b>Elevated API errors</b>")
    assert "Status: 🔍 <b>investigating</b> • Impact: minor" in msg
    # newest update only, HTML-escaped (< > &)
    assert "elevated error rates affecting &lt;API&gt; &amp; related endpoints." in msg
    assert "Older update that must be ignored" not in msg
    # footer link present and intact
    assert '<a href="https://stspg.io/abc123">View on status page</a>' in msg


def test_component_message():
    msg = transform(_load("component.json"))
    assert msg.startswith("🔴 <b>API &amp; Web</b>")  # major_outage -> 🔴, & escaped
    assert "operational → <b>major_outage</b>" in msg


def test_incident_fallback_emoji_for_unknown_impact():
    payload = {"incident": {"name": "X", "impact": "wat", "status": "weird",
                            "shortlink": "", "incident_updates": []}}
    msg = transform(payload)
    assert msg.startswith("📣 <b>X</b>")  # unmapped impact -> incident fallback
    # unmapped status -> no status emoji, just the bold word
    assert "Status: <b>weird</b>" in msg


def test_component_fallback_emoji():
    payload = {"component_update": {"old_status": "operational", "new_status": "weird"},
               "component": {"name": "Edge"}}
    msg = transform(payload)
    assert msg.startswith("⚠️ <b>Edge</b>")


def test_truncation_trims_body_keeps_title_and_link():
    long_body = "A" * 10000
    payload = {"incident": {
        "name": "Big incident", "status": "investigating", "impact": "critical",
        "shortlink": "https://stspg.io/zzz",
        "incident_updates": [{"body": long_body}],
    }}
    msg = transform(payload)
    assert len(msg) <= TELEGRAM_MAX
    assert msg.startswith("🔴 <b>Big incident</b>")           # title kept
    assert msg.endswith('View on status page</a>')          # link kept
    assert "…" in msg                                        # body was cut


def test_pathological_long_name_stays_under_limit_without_split_entity():
    # Over-limit overhead must not leave a dangling '&...' or '<...' at the cut.
    payload = {"incident": {
        "name": "A&" * 3000, "status": "investigating", "impact": "critical",
        "shortlink": "https://stspg.io/x", "incident_updates": [{"body": "b"}],
    }}
    msg = transform(payload)
    assert len(msg) <= TELEGRAM_MAX
    assert msg.rfind("&") <= msg.rfind(";")   # no dangling partial entity
    assert msg.rfind("<") <= msg.rfind(">")   # no dangling partial tag

    comp = {"component_update": {"old_status": "operational", "new_status": "x"},
            "component": {"name": "Z&" * 3000}}
    cmsg = transform(comp)
    assert len(cmsg) <= TELEGRAM_MAX
    assert cmsg.rfind("&") <= cmsg.rfind(";")
    assert cmsg.rfind("<") <= cmsg.rfind(">")


def test_unknown_and_empty_payloads_return_none():
    assert transform({}) is None
    assert transform({"page": {"status_indicator": "none"}}) is None
    assert transform({"incident": {}}) is None  # no name
    assert transform("not a dict") is None
