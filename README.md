# SID Giveaway Bot — @SiDGiveawayBot

A Telegram giveaway bot for SID-UPDATE. Sadiq creates a giveaway,
people enter with one tap, and when time ends the bot picks ONE
random winner and announces it in the group — public and fair, so
nobody can call it rigged.

Sadiq's rules for this bot (2026-12-20):

- **No emojis** anywhere in the bot's messages.
- **No invite system** in v1 (may come later).

## How it works

- `/giveaway` (Sadiq only, in a DM with the bot — or the Create
  Giveaway button in his /start menu, which only he sees) — the
  bot asks for the prize, then the duration ("2 days", "5 hours",
  "30m"), then how many slots ("50", or "unlimited" for no cap),
  then which group to post in when it is in more than one, then
  confirms and posts the giveaway in that group with an Enter
  button. Creation never happens inside the group.
- **Slots** — a giveaway can cap its entries. The post shows
  "Slots: 12/50" and updates every minute. When the last slot is
  taken the giveaway ends at once: the bot picks one random
  winner and announces it, instead of waiting for the timer. A
  full giveaway says "Giveaway full — All slots are gone. Watch
  for the next one." and takes no more entries.
- **Redeem code** — `/code` (Sadiq only, in a DM) makes a one-use
  code for the active giveaway, like `SID-AB12-CD34`. Sadiq shares
  it (in the channel, for example) and anyone who taps Redeem
  code and sends it enters the giveaway. The code is spent on
  first use and dies with the giveaway when it ends or is
  cancelled. Redeeming still needs @SiDUpdatE membership, the
  same as tapping Enter.
- **Enter button** — one entry per user, no duplicates. Entry needs
  membership of **@SiDUpdatE** only (channel-only gate, Sadiq's
  call 2026-12-20), checked with `getChatMember`. The bot must be
  admin of the channel to do this check.
- The giveaway message shows the slot count and the time left,
  updated every minute. `/time` shows the same on demand.
- When time ends (or Sadiq runs `/end`, or the slots fill up),
  the bot picks one random winner from the entrants, edits the
  giveaway post, announces the winner in the group, and saves the
  winner to the winners list.
- `/winners` (Sadiq only) — the saved winners list.
- `/cancel` (Sadiq only) — cancel the active giveaway, no winner.
- `/start`, `/help` — intro and commands, with a button menu
  underneath: Redeem code, Giveaway, Winners, How it works, Join
  Channel. No emojis on the buttons. Giveaway shows the active
  giveaway with an Enter button (entry needs @SiDUpdatE only);
  Winners shows the winners list (Sadiq only). Sadiq, in a DM
  only, also sees a Create Giveaway button on top — nobody else
  ever sees it.

One active giveaway at a time (v1).

## Setup

### 1. Create the bot — done

Sadiq created the bot with @BotFather (2026-12-20):

- Display name: **𝐒𝐈𝐃 𝐆𝐢𝐯𝐞𝐚𝐰𝐚𝐲** (bold font)
- Username: **@SiDGiveawayBot**, bot id `9171123965`
- The token lives ONLY in the secure vault (`custom.telegram-bot-api`).
  Never paste it in chat, in a file, or in git.

### 2. GitHub repo

Repo: **Sadiqshaibu/sid-giveaway-bot**

Upload these files and folders — nothing more:

- `bot.py`, `giveaway.py`, `store.py`
- `requirements.txt`
- `.env.example`, `README.md`
- the whole **`deploy/`** folder
- the whole **`tests/`** folder
- the whole **`scripts/`** folder
- **One extra step:** copy `deploy/render.yaml` to the **root** of the
  repo too (same level as bot.py) — Render finds it there for a
  Blueprint. The root copy is already in this folder.

Never upload `.env` (the token) or `.venv/`. `.gitignore` guards them.

### 3. Render service — one Blueprint, one resource

Render dashboard → **New → Blueprint** → pick the
`Sadiqshaibu/sid-giveaway-bot` repo → **Apply**. The Blueprint
(`render.yaml`) creates the web service `sid-giveaway-bot` (free,
Python), which runs `deploy/run_all.py`: a tiny health server on
`$PORT` plus the bot in long-polling mode.

The bot shares Leon's Key Value instance (`leon-memory`) for its
permanent memory. Render allows only one free Key Value instance
per workspace and leon-memory already holds that slot, so this
Blueprint creates no new store. Giveaways, entrants and winners
survive redeploys there (Render's free web disk does not). The bot
namespaces all its keys under `giveaway:`, Leon uses `leon:`, so
they cannot collide.

Then add two values by hand in the Render dashboard
(**Environment → Add Environment Variable**):

- `BOT_TOKEN` — the token from @BotFather. Sadiq adds this himself,
  because the token lives only in the secure vault and Rafael cannot
  read it back out. **Never paste it in chat or git.**
- `REDIS_URL` — copy leon-memory's internal connection string from
  its Render dashboard page (same region, Oregon).

`ADMIN_ID` (`7086579122`, Sadiq) and `CHANNEL_USERNAME` (`SiDUpdatE`)
are already in the Blueprint. No other env vars are needed.

**Render does NOT auto-deploy on push** for this service
(`autoDeployTrigger: "off"`). Every push needs a manual redeploy
from the Render dashboard — same as the other SID bots.

### 4. Add the bot as admin — required for the membership check

- **@SiDUpdatE channel:** add @SiDGiveawayBot as admin. Required:
  without it the bot cannot check channel membership and nobody
  can enter — it will say so plainly.
- **The group:** add @SiDGiveawayBot (admin not needed for entry
  any more, but it must be in the group to post the giveaway and
  announce the winner). The bot remembers every group it joins,
  so DM creation knows where it can post; if it is in more than
  one group, Sadiq picks one while creating.
- **BotFather:** `/mybots` → **SID Giveaway** → **Bot Settings** →
  **Group Privacy** → **Turn off** (`/setprivacy` → Disable), so the
  bot can see group messages.

### 5. Keep-alive

Render's free service sleeps after ~15 minutes idle. A keep-alive
pinger knocks `https://sid-giveaway-bot.onrender.com/health` every
10 minutes (same as the other SID bots).

## Test checklist (after deploy)

1. Open **@SiDGiveawayBot** → send `/start` → the bot must answer
   with the button menu (Redeem code, Giveaway, Winners,
   How it works, Join Channel).
2. In a DM with **@SiDGiveawayBot**, Sadiq taps Create Giveaway
   (or sends `/giveaway`) → prize `Test prize` → duration
   `2 minutes` → slots `unlimited` → confirm. The giveaway post
   must appear in the group.
3. Enter from a test account that joined @SiDUpdatE →
   "You are in. Good luck." Tap again → "You already entered."
   (Group membership is no longer needed — channel only.)
4. Enter from an account that did NOT join @SiDUpdatE → the bot
   must refuse with "Join @SiDUpdatE first".
5. Wait 2 minutes → the bot edits the post to GIVEAWAY ENDED,
   announces the winner in the group, and `/winners` lists the win.
6. Slots: create a giveaway with 2 slots, enter with two accounts
   → the second entry ends the giveaway at once and a winner is
   announced, before the timer runs out.
7. Redeem code: Sadiq sends `/code` in the DM → a `SID-XXXX-XXXX`
   code comes back. Another account taps Redeem code, sends it →
   "Code accepted — you are in the giveaway." Send the same code
   again → "That code has already been used."
8. Redeploy the service, then send `/winners` again — the winner
   must still be there (Redis survived the redeploy).

## Local dev

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env   # fill in BOT_TOKEN, never commit it
.venv/bin/python bot.py
```

Tests (no network, no token needed):

```bash
.venv/bin/python -m pytest tests/ -v
```

Local live smoke test (Rafael's VM only — it uses the vault
surrogate, which only works there):

```bash
.venv/bin/python scripts/run_local.py 25
```

## Files

| File | What it is |
| ---- | ---------- |
| `bot.py` | Handlers, /giveaway conversation, membership gate, jobs |
| `giveaway.py` | Pure logic: durations, winner pick, message text |
| `store.py` | Persistence: Redis (Render Key Value) or memory |
| `deploy/run_all.py` | Health server + bot supervisor (Render entrypoint) |
| `deploy/render.yaml` | Blueprint: web service (memory shared with Leon) |
| `deploy/requirements-deploy.txt` | Deploy requirements |
| `scripts/run_local.py` | Local smoke test with the vault surrogate |
| `tests/` | Unit + full lifecycle tests (14 tests, all passing) |

## Notes

- Winner picking uses `random.SystemRandom` — fair and public.
- If the bot restarts mid-giveaway (redeploy, crash), it recovers
  the active giveaway from Redis on startup, reschedules the end
  and countdown jobs, and finishes it on time. If the end time
  passed while it was down, it finishes the giveaway at once.
- The token is never in this repo. The local `.env` is gitignored.
