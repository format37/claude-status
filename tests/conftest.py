"""Set the minimal env the app needs at import time, before app.main loads."""
import os

os.environ.setdefault("TG_BOT_TOKEN", "111:TEST-TOKEN")
os.environ.setdefault("TG_CHAT_ID", "-100123456789")
os.environ.setdefault("STATUSPAGE_SECRET", "testsecret123")
os.environ.setdefault("LOG_LEVEL", "WARNING")
