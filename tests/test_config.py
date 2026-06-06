"""Config validation: fail-fast on missing/unsupported values (spec §7)."""
import pytest

from app.config import ConfigError, load_config

BASE = {"TG_BOT_TOKEN": "111:tok", "TG_CHAT_ID": "-100123"}


def test_minimal_env_loads():
    cfg = load_config({**BASE})
    assert cfg.tg_chat_ids == ("-100123",)
    assert cfg.webhook_path == "/webhook"
    assert cfg.tg_parse_mode == "HTML"
    assert cfg.secret_required is False


def test_missing_required_raises():
    with pytest.raises(ConfigError):
        load_config({"TG_BOT_TOKEN": "x"})  # no TG_CHAT_ID
    with pytest.raises(ConfigError):
        load_config({"TG_CHAT_ID": "-1"})  # no TG_BOT_TOKEN


def test_chat_id_fanout_split():
    cfg = load_config({**BASE, "TG_CHAT_ID": " -1 , -2 ,, -3 "})
    assert cfg.tg_chat_ids == ("-1", "-2", "-3")


def test_markdownv2_parse_mode_rejected():
    # transform.py emits HTML only — non-HTML modes must fail fast, not silently
    # ship HTML tagged as MarkdownV2 (Telegram 400s every message).
    with pytest.raises(ConfigError):
        load_config({**BASE, "TG_PARSE_MODE": "MarkdownV2"})


def test_html_parse_mode_accepted_case_insensitive():
    assert load_config({**BASE, "TG_PARSE_MODE": "html"}).tg_parse_mode == "HTML"


def test_webhook_path_normalized():
    assert load_config({**BASE, "WEBHOOK_PATH": "hook/"}).webhook_path == "/hook"
    assert load_config({**BASE, "WEBHOOK_PATH": ""}).webhook_path == "/webhook"
