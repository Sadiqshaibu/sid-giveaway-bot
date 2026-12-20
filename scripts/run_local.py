#!/usr/bin/env python3
"""Run the giveaway bot locally for a smoke test (Rafael's VM only).

The real BotFather token lives in the secure vault and can never be
read back. For a LOCAL test only, this launcher fetches the vault
surrogate and runs bot.py with BOT_TOKEN set to the RAW surrogate —
exactly the method in custom.telegram-bot-api/bin/verify_token.py.
Sentinel swaps the surrogate for the real token on egress to
api.telegram.org, so the bot polls Telegram for real. The surrogate
only works on this VM; it is useless anywhere else, and it is never
written to a file or a log.

Do NOT use this on Render: Render needs the real token as the
BOT_TOKEN env var, added in the Render dashboard by Sadiq.

Usage:  python scripts/run_local.py [seconds-to-run]
Default run is 25 seconds: long enough to prove polling connects
(PTB fetches the bot identity on startup) and the health of the
handlers, short enough to stop before Render exists. Never run this
while the Render service is live (polling conflict).
"""
import os
import subprocess
import sys
import time

# Proxy sanitization, same as bot.py (NO_PROXY breaks httpx otherwise).
os.environ["NO_PROXY"] = "localhost,127.0.0.1"
os.environ["no_proxy"] = "localhost,127.0.0.1"

sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
from dynamic_credentials import dynamic_credential_entry

HERE = os.path.dirname(os.path.abspath(__file__))
BOT_DIR = os.path.dirname(HERE)
BOT_PY = os.path.join(BOT_DIR, "bot.py")


def main() -> int:
    seconds = int(sys.argv[1]) if len(sys.argv) > 1 else 25
    entry = dynamic_credential_entry("custom.telegram-bot-api")
    surrogate = str(entry["surrogate"]).strip()
    env = dict(os.environ)
    env["BOT_TOKEN"] = surrogate  # raw surrogate, never the real token
    env.setdefault("ADMIN_ID", "7086579122")
    env.setdefault("CHANNEL_USERNAME", "SiDUpdatE")
    print(f"Starting bot.py with the vault surrogate for {seconds}s ...",
          flush=True)
    proc = subprocess.Popen(
        [sys.executable, BOT_PY], cwd=BOT_DIR, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        proc.wait(timeout=seconds)
        print(f"Bot exited on its own with code {proc.returncode}")
    except subprocess.TimeoutExpired:
        print(f"Still running after {seconds}s — stopping it now.")
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
    out, _ = proc.communicate()
    # Never print a credential placeholder: httpx logs request URLs,
    # and the surrogate sits in the URL path. Redact it.
    import re
    out = re.sub(r"hsurr:[A-Za-z0-9:_-]+", "[surrogate]", out)
    print("---- bot output ----")
    print(out[-4000:])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
