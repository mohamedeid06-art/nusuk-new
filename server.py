"""
نقطة تشغيل منصة نسك (V8).
التشغيل:  .venv\\Scripts\\python.exe server.py   أو   start.bat
اللوحة:   http://127.0.0.1:8000
النسخة القديمة محفوظة في legacy/server.py
"""
import webbrowser
import threading

from nusuk_engine import config
from nusuk_engine.api import app  # noqa: F401
from nusuk_engine.events import log


def _open_browser():
    try:
        webbrowser.open(f"http://{config.HOST}:{config.PORT}")
    except Exception:
        pass


if __name__ == "__main__":
    import os
    import sys

    import uvicorn

    if "--no-browser" not in sys.argv and os.getenv("NUSUK_OPEN_BROWSER", "1") == "1":
        threading.Timer(1.5, _open_browser).start()
    log.info(f"تشغيل السيرفر على http://{config.HOST}:{config.PORT}")
    uvicorn.run(app, host=config.HOST, port=config.PORT, log_level="warning")
