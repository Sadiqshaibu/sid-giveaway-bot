#!/usr/bin/env python3
"""
SID Giveaway bot — combined launcher for deployment.

Same pattern as the SID chat bot (../sid-chat-bot/deploy) and the SID
Airdrop bot (../sid-update-airdrop-bot/deploy): one Render free web
service runs BOTH:

  1. A tiny aiohttp web server on $PORT (default 8080) with a public
     GET /health route — Render needs a web service to listen, and a
     keep-alive pinger knocks /health every few minutes so the free
     service does not sleep.
  2. The Telegram bot (../bot.py) in long-polling mode, run as a
     MANAGED SUBPROCESS and restarted if it exits.

IMPORTANT — proxy sanitization: this must happen BEFORE anything
imports httpx/telegram code. Some hosts export a NO_PROXY value with
unbracketed IPv6 entries that make httpx crash with "Invalid port"
errors. We pin NO_PROXY/no_proxy to plain localhost values.

Run:  python deploy/run_all.py
"""

import os

# --- Proxy sanitization FIRST, before any other imports that matter. ---
os.environ["NO_PROXY"] = "localhost,127.0.0.1"
os.environ["no_proxy"] = "localhost,127.0.0.1"

import logging
import subprocess
import sys
import threading

# ---------------------------------------------------------------------------
# Paths — resolved from this file's location, works from any cwd.
# ---------------------------------------------------------------------------

DEPLOY_DIR = os.path.dirname(os.path.abspath(__file__))  # .../deploy
BOT_DIR = os.path.dirname(DEPLOY_DIR)                    # project root
BOT_PY = os.path.join(BOT_DIR, "bot.py")

from aiohttp import web  # noqa: E402

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("sid-giveaway-run-all")

PORT = int(os.environ.get("PORT", "8080"))
BOT_RESTART_DELAY = 5  # seconds before restarting a dead bot

_stop = threading.Event()
_bot_proc = None
_bot_lock = threading.Lock()


def _bot_supervisor() -> None:
    """Keep bot.py alive: start it, wait, restart if it exits."""
    global _bot_proc
    while not _stop.is_set():
        logger.info("Starting bot subprocess: %s", BOT_PY)
        env = dict(os.environ)
        try:
            proc = subprocess.Popen([sys.executable, BOT_PY],
                                    cwd=BOT_DIR, env=env)
        except Exception:
            logger.exception("Bot subprocess failed to start; retrying "
                             "in %ss", BOT_RESTART_DELAY)
            _stop.wait(BOT_RESTART_DELAY)
            continue
        with _bot_lock:
            _bot_proc = proc
        return_code = proc.wait()
        with _bot_lock:
            _bot_proc = None
        if _stop.is_set():
            logger.info("Bot subprocess stopped (shutdown).")
            break
        logger.warning("Bot subprocess exited with code %s; restarting "
                       "in %ss", return_code, BOT_RESTART_DELAY)
        _stop.wait(BOT_RESTART_DELAY)


def _stop_bot() -> None:
    """Terminate the bot subprocess, if running. Idempotent."""
    _stop.set()
    with _bot_lock:
        proc = _bot_proc
    if proc is not None and proc.poll() is None:
        logger.info("Stopping bot subprocess (pid %s)…", proc.pid)
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


async def health(request: web.Request) -> web.Response:
    return web.json_response({"ok": True, "service": "sid-giveaway-bot"})


def build_web_app() -> web.Application:
    app = web.Application()
    app.router.add_get("/health", health)
    app.router.add_get("/", health)

    async def _on_cleanup(_app: web.Application) -> None:
        _stop_bot()

    app.on_cleanup.append(_on_cleanup)
    return app


def main() -> None:
    supervisor = threading.Thread(target=_bot_supervisor, daemon=True,
                                  name="bot-supervisor")
    supervisor.start()
    web.run_app(build_web_app(), host="0.0.0.0", port=PORT)


if __name__ == "__main__":
    main()
