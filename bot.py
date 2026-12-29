#!/usr/bin/env python3
"""SID Giveaway bot — @SiDGiveawayBot.

A Telegram giveaway bot for SID-UPDATE. Sadiq creates a giveaway,
people enter with one tap, and when time ends the bot picks ONE
random winner and announces it in the group — public and fair, so
nobody can call it rigged.

Sadiq's rules for this bot (2026-12-20):
  * NO emojis anywhere in the bot's messages.
  * NO invite system in v1 (may come later).

How it works:
  * /giveaway (Sadiq only, in a DM with the bot) — asks for the
    prize, then the duration ("2 days", "5 hours", "30m"), then
    how many slots ("50" or "unlimited"), then which group to post
    in (if the bot is in more than one), then confirms and posts
    the giveaway in that group with an Enter button. Creation never
    happens inside the group (Sadiq's call 2026-12-20). The /start
    menu shows a Create Giveaway button only to Sadiq, only in a
    DM — nobody else ever sees it.
  * /code (Sadiq only, in a DM) — makes a one-use redeem code for
    the active giveaway. Anyone who sends the code to the bot
    enters the giveaway, the same as tapping Enter.
  * Enter button — one entry per user. Entry needs membership of
    @SiDUpdatE only (channel-only gate, Sadiq's call 2026-12-20),
    checked with getChatMember. The bot must be admin of the
    channel to do this check.
  * Slots — a giveaway can cap its entries. When the last slot is
    taken the giveaway ends at once: the bot picks one random
    winner and announces it, instead of waiting for the timer.
    When a giveaway is full, entering is refused with "Giveaway
    full — All slots are gone. Watch for the next one."
  * The giveaway message shows the slot count and the time left,
    updated every minute. /time shows the same on demand.
  * When time ends (or Sadiq runs /end), the bot picks one random
    winner from the entrants, edits the giveaway post, announces the
    winner in the group, and saves the winner to the winners list.
  * /winners (Sadiq only) — the saved winners list.
  * /cancel (Sadiq only) — cancel the active giveaway, no winner.

One active giveaway at a time (v1). State lives in Redis (Render Key
Value) when REDIS_URL is set, so giveaways survive redeploys; without
it the bot falls back to memory (local dev only) and warns loudly.

Config (environment variables, see .env.example):
  BOT_TOKEN        Telegram bot token from @BotFather (required)
  ADMIN_ID         Telegram user id of Sadiq (default 7086579122)
  CHANNEL_USERNAME Channel members must join (default SiDUpdatE)
  REDIS_URL        URL of the Redis store (Render Key Value).
                   When set, ALL state lives in Redis and never
                   resets. When unset, memory is used instead.

Run:  python bot.py
"""

from __future__ import annotations

import os

# --- Proxy sanitization FIRST, before importing httpx/telegram. ---
# Some hosts export a NO_PROXY value with unbracketed IPv6 entries that
# make httpx crash with "Invalid port" errors (this VM does). Pin it to
# plain localhost values; HTTP(S)_PROXY settings are left untouched.
# deploy/run_all.py does the same before launching this file, but the
# guard belongs here too so `python bot.py` works on its own.
os.environ["NO_PROXY"] = "localhost,127.0.0.1"
os.environ["no_proxy"] = "localhost,127.0.0.1"

import logging
import time

from telegram import (InlineKeyboardButton, InlineKeyboardMarkup, Update)
from telegram.error import BadRequest, Forbidden
from telegram.ext import (Application, CallbackQueryHandler,
                          ChatMemberHandler, CommandHandler, ContextTypes,
                          ConversationHandler, MessageHandler, filters)

import giveaway as gw
from store import create_store, entrant_record

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("sid-giveaway-bot")
# httpx logs full request URLs at INFO — the bot token (or its vault
# surrogate during local tests) sits in the URL path, so keep httpx
# quiet. The token must never appear in a log.
logging.getLogger("httpx").setLevel(logging.WARNING)

# --- Config ---
ADMIN_ID = int(os.environ.get("ADMIN_ID", "7086579122"))
CHANNEL_USERNAME = os.environ.get("CHANNEL_USERNAME", "SiDUpdatE")
CHANNEL_CHAT = f"@{CHANNEL_USERNAME}"

# Conversation states for /giveaway.
PRIZE, DURATION, SLOTS, GROUP, CONFIRM = range(5)

# Conversation state for the redeem-code flow (its own handler).
REDEEM_CODE = 0

# Short alert shown when someone tries to enter a full giveaway.
FULL_ALERT = "Giveaway full — All slots are gone. Watch for the next one."

# How often the giveaway message is refreshed (seconds).
COUNTDOWN_INTERVAL = 60

START_TEXT = (
    "SID Giveaway.\n"
    "Redeem a code or grab a slot in a live giveaway.\n"
    "To enter a giveaway you must join @SiDUpdatE first.\n"
    "\n"
    "Tap a button below, or send /help to see the commands."
)

HELP_TEXT = (
    "SID Giveaway - commands\n"
    "\n"
    "For everyone:\n"
    "/time - time left and entries for the active giveaway\n"
    "\n"
    "For Sadiq only:\n"
    "/giveaway - create a new giveaway (use it inside the group)\n"
    "/code - make a one-use redeem code for the active giveaway\n"
    "/end - end the active giveaway now and pick the winner\n"
    "/cancel - cancel the active giveaway, no winner\n"
    "/winners - the saved winners list\n"
    "\n"
    "A giveaway ends by itself when its time runs out, or as soon "
    "as its slots fill up. The winner is picked at random from "
    "everyone who entered, and announced in the group."
)

# --- Helpers ---


def _is_admin(user_id: int | None) -> bool:
    """Only the real Sadiq (by user id, not by name) is admin."""
    return user_id == ADMIN_ID


def _store(context: ContextTypes.DEFAULT_TYPE):
    return context.bot_data["store"]


def _enter_keyboard(giveaway_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("Enter giveaway",
                             callback_data=f"enter:{giveaway_id}")
    ]])


def _menu_keyboard(show_create: bool = False) -> InlineKeyboardMarkup:
    """Button menu under /start and /help.

    No emojis (Sadiq's rule for this bot). The first row is the
    MoneyPlug-style pair — Redeem code and Giveaway — then Winners,
    How it works and Join Channel. "Join Channel" opens @SiDUpdatE,
    which members must join to enter a giveaway. The Create
    Giveaway row is shown only when show_create is true — callers
    pass it only for Sadiq in a DM, so nobody else ever sees that
    button.
    """
    rows = [
        [InlineKeyboardButton("Redeem code",
                              callback_data="menu:redeem"),
         InlineKeyboardButton("Giveaway",
                              callback_data="menu:giveaway")],
        [InlineKeyboardButton("Winners",
                              callback_data="menu:winners"),
         InlineKeyboardButton("How it works",
                              callback_data="menu:how"),
         InlineKeyboardButton("Join Channel",
                              url="https://t.me/SiDUpdatE")],
    ]
    if show_create:
        rows.insert(0, [InlineKeyboardButton(
            "Create Giveaway", callback_data="menu:create")])
    return InlineKeyboardMarkup(rows)


def _show_create(update: Update) -> bool:
    """True only for Sadiq in a DM — the only place the Create
    Giveaway button may appear."""
    return (_is_admin(update.effective_user.id)
            and update.effective_chat.type == "private")


async def _send_text(update: Update, text: str,
                     reply_markup=None) -> None:
    """Send text as a reply to a command, or by editing the message
    a button tap came from."""
    if update.callback_query is not None:
        await update.callback_query.answer()
        await update.callback_query.edit_message_text(
            text, reply_markup=reply_markup)
    else:
        await update.message.reply_text(text, reply_markup=reply_markup)


async def _is_member(bot, chat_id, user_id: int) -> bool | None:
    """Membership check. True/False, or None if the bot cannot check
    (usually: the bot is not admin of that chat yet)."""
    try:
        member = await bot.get_chat_member(chat_id, user_id)
        return member.status in ("member", "administrator", "creator")
    except (Forbidden, BadRequest) as exc:
        logger.warning("getChatMember failed for chat %s: %s", chat_id, exc)
        return None
    except Exception:
        logger.exception("getChatMember failed for chat %s", chat_id)
        return None


async def _refresh_message(context: ContextTypes.DEFAULT_TYPE,
                           giveaway: dict) -> None:
    """Rewrite the giveaway post with the current count and time left."""
    store = _store(context)
    count = await store.entry_count(giveaway["id"])
    remaining = giveaway["ends_at"] - int(time.time())
    text = gw.giveaway_text(giveaway, count, remaining)
    try:
        await context.bot.edit_message_text(
            chat_id=giveaway["chat_id"],
            message_id=giveaway["message_id"],
            text=text,
            reply_markup=_enter_keyboard(giveaway["id"]),
        )
    except BadRequest as exc:
        # "Message is not modified" is fine — nothing changed.
        if "not modified" not in str(exc).lower():
            logger.warning("refresh edit failed: %s", exc)
    except Exception:
        logger.exception("refresh edit failed")


def _remove_jobs(context: ContextTypes.DEFAULT_TYPE, giveaway_id: str) -> None:
    """Drop the countdown and end jobs for a giveaway, if any."""
    if context.job_queue is None:
        return
    for job in context.job_queue.get_jobs_by_name(f"end-{giveaway_id}"):
        job.schedule_removal()
    for job in context.job_queue.get_jobs_by_name(f"count-{giveaway_id}"):
        job.schedule_removal()


def _schedule_jobs(context: ContextTypes.DEFAULT_TYPE,
                   giveaway: dict) -> None:
    """Schedule the end job and the minute-by-minute countdown."""
    if context.job_queue is None:
        logger.warning("No job queue — giveaway %s will not end itself",
                       giveaway["id"])
        return
    delay = max(1, giveaway["ends_at"] - int(time.time()))
    context.job_queue.run_once(
        end_giveaway_job, when=delay,
        data={"giveaway_id": giveaway["id"]},
        chat_id=giveaway["chat_id"], name=f"end-{giveaway['id']}",
    )
    context.job_queue.run_repeating(
        countdown_job, interval=COUNTDOWN_INTERVAL, first=COUNTDOWN_INTERVAL,
        data={"giveaway_id": giveaway["id"]},
        chat_id=giveaway["chat_id"], name=f"count-{giveaway['id']}",
    )


async def _finish_giveaway(context: ContextTypes.DEFAULT_TYPE,
                           giveaway: dict) -> dict | None:
    """End a giveaway: pick the winner, announce, record, clean up.

    Returns the winner record, or None when there were no entries.
    """
    store = _store(context)
    gid = giveaway["id"]
    entries = await store.get_entries(gid)
    winner = gw.pick_winner(entries)
    _remove_jobs(context, gid)

    # Edit the giveaway post: ended, no more Enter button.
    try:
        await context.bot.edit_message_text(
            chat_id=giveaway["chat_id"],
            message_id=giveaway["message_id"],
            text=gw.ended_text(giveaway, winner, len(entries)),
            parse_mode="HTML",
        )
    except BadRequest as exc:
        logger.warning("end edit failed: %s", exc)

    # Announce the winner in the group, in public.
    try:
        await context.bot.send_message(
            chat_id=giveaway["chat_id"],
            text=gw.announcement_text(giveaway, winner, len(entries)),
            parse_mode="HTML",
        )
    except Exception:
        logger.exception("winner announcement failed")

    # Record the winner, then clear the active giveaway, its entries
    # and its redeem codes.
    if winner is not None:
        await store.add_winner({
            "giveaway_id": gid,
            "prize": giveaway["prize"],
            "winner_id": winner["user_id"],
            "winner_name": winner["first_name"],
            "winner_username": winner.get("username"),
            "ended_at": int(time.time()),
            "chat_id": giveaway["chat_id"],
        })
    await store.clear_codes(gid)
    await store.clear_entries(gid)
    await store.clear_active()
    logger.info("Giveaway %s ended: %d entries, winner=%s",
                gid, len(entries),
                winner["user_id"] if winner else None)
    return winner


# --- Commands: everyone ---


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        START_TEXT, reply_markup=_menu_keyboard(_show_create(update)))


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        HELP_TEXT, reply_markup=_menu_keyboard(_show_create(update)))


async def time_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Time left and entries for the active giveaway."""
    store = _store(context)
    giveaway = await store.get_active()
    if giveaway is None:
        await update.message.reply_text("No active giveaway right now.")
        return
    count = await store.entry_count(giveaway["id"])
    if gw.is_full(giveaway, count):
        await update.message.reply_text(gw.full_text(giveaway, count))
        return
    remaining = giveaway["ends_at"] - int(time.time())
    await update.message.reply_text(
        f"Giveaway: {giveaway['prize']}\n"
        f"{gw.format_slots(giveaway, count)}\n"
        f"Time left: {gw.format_remaining(remaining)}\n"
        f"Ends: {gw.format_end_time(giveaway['ends_at'])}"
    )


# --- Commands: Sadiq only ---


async def winners_cmd(update: Update,
                      context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_admin(update.effective_user.id):
        await update.message.reply_text(
            "Only Sadiq can see the winners list.")
        return
    store = _store(context)
    winners = await store.list_winners(limit=10)
    await update.message.reply_text(gw.winners_text(winners))


async def cancel_cmd(update: Update,
                     context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_admin(update.effective_user.id):
        await update.message.reply_text("Only Sadiq can cancel a giveaway.")
        return
    store = _store(context)
    giveaway = await store.get_active()
    if giveaway is None:
        await update.message.reply_text(
            "No active giveaway to cancel.")
        return
    count = await store.entry_count(giveaway["id"])
    _remove_jobs(context, giveaway["id"])
    try:
        await context.bot.edit_message_text(
            chat_id=giveaway["chat_id"],
            message_id=giveaway["message_id"],
            text=gw.cancelled_text(giveaway, count),
        )
    except BadRequest as exc:
        logger.warning("cancel edit failed: %s", exc)
    await store.clear_codes(giveaway["id"])
    await store.clear_entries(giveaway["id"])
    await store.clear_active()
    await update.message.reply_text(
        f"Giveaway cancelled: {giveaway['prize']} ({count} entries).")


async def end_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """End the active giveaway now and pick the winner."""
    if not _is_admin(update.effective_user.id):
        await update.message.reply_text("Only Sadiq can end a giveaway.")
        return
    store = _store(context)
    giveaway = await store.get_active()
    if giveaway is None:
        await update.message.reply_text("No active giveaway to end.")
        return
    await _finish_giveaway(context, giveaway)
    await update.message.reply_text("Giveaway ended. Winner announced above.")


async def code_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Make a one-use redeem code for the active giveaway.

    Sadiq only, DM only. He shares the code (in the channel, for
    example) and anyone who sends it to the bot enters the
    giveaway — the code is spent on first use and dies with the
    giveaway when it ends or is cancelled.
    """
    if not _is_admin(update.effective_user.id):
        await update.message.reply_text("Only Sadiq can make redeem codes.")
        return
    if update.effective_chat.type != "private":
        await update.message.reply_text(
            "Make redeem codes from my DM — open @SiDGiveawayBot and "
            "send /code there.")
        return
    store = _store(context)
    giveaway = await store.get_active()
    if giveaway is None:
        await update.message.reply_text(
            "No active giveaway right now. Create one first, then "
            "make a code for it.")
        return
    code = None
    for _ in range(10):
        candidate = gw.generate_code()
        if await store.get_code(candidate) is None:
            code = candidate
            break
    if code is None:
        await update.message.reply_text(
            "Could not make a code right now. Try again.")
        return
    await store.create_code(code, giveaway["id"])
    await update.message.reply_text(
        f"Redeem code for: {giveaway['prize']}\n"
        f"Code: {code}\n"
        "\n"
        "Share it — one use only. Anyone who sends it to me enters "
        "the giveaway.")


# --- /giveaway creation conversation ---


async def giveaway_start(update: Update,
                         context: ContextTypes.DEFAULT_TYPE) -> int:
    """Step 1 of /giveaway: only Sadiq, only in a DM with the bot.

    Creation never happens inside the group (Sadiq's call
    2026-12-20) — the giveaway is built here and posted to the
    group at the end.
    """
    if not _is_admin(update.effective_user.id):
        await update.message.reply_text("Only Sadiq can create a giveaway.")
        return ConversationHandler.END
    if update.effective_chat.type != "private":
        await update.message.reply_text(
            "Create giveaways from my DM — open @SiDGiveawayBot and "
            "tap Create Giveaway there.")
        return ConversationHandler.END
    return await _begin_creation(update, context)


async def giveaway_start_cb(update: Update,
                            context: ContextTypes.DEFAULT_TYPE) -> int:
    """"Create Giveaway" button (Sadiq's DM only): same as /giveaway."""
    query = update.callback_query
    if not _is_admin(query.from_user.id):
        await query.answer("Only Sadiq can create a giveaway.",
                           show_alert=True)
        return ConversationHandler.END
    if update.effective_chat.type != "private":
        await query.answer("Create giveaways from my DM.",
                           show_alert=True)
        return ConversationHandler.END
    return await _begin_creation(update, context)


async def _begin_creation(update: Update,
                          context: ContextTypes.DEFAULT_TYPE) -> int:
    """Shared start: refuse when one is already running, else ask
    for the prize."""
    store = _store(context)
    active = await store.get_active()
    if active is not None:
        remaining = active["ends_at"] - int(time.time())
        await _send_text(
            update,
            "A giveaway is already running:\n"
            f"{active['prize']} - {gw.format_remaining(remaining)} left.\n"
            "End it with /end or cancel it with /cancel first.")
        return ConversationHandler.END
    await _send_text(
        update,
        "New giveaway. What is the prize?\n"
        "Reply with the prize, for example: 5000 naira airtime")
    return PRIZE


async def giveaway_prize(update: Update,
                         context: ContextTypes.DEFAULT_TYPE) -> int:
    """Step 2: the prize, then ask for the duration."""
    prize = update.message.text.strip()
    if len(prize) > 200:
        await update.message.reply_text(
            "That prize text is too long. Keep it under 200 characters.")
        return PRIZE
    context.user_data["create_prize"] = prize
    await update.message.reply_text(
        "How long should it run?\n"
        "Reply like: 30 minutes, 5 hours, 2 days, 1 week")
    return DURATION


async def giveaway_duration(update: Update,
                            context: ContextTypes.DEFAULT_TYPE) -> int:
    """Step 3: the duration, then ask for the slot count."""
    seconds = gw.parse_duration(update.message.text)
    if seconds is None:
        await update.message.reply_text(
            "I did not understand that duration.\n"
            "Reply like: 30 minutes, 5 hours, 2 days, 1 week\n"
            "(minimum 1 minute, maximum 30 days)")
        return DURATION
    context.user_data["create_seconds"] = seconds
    await update.message.reply_text(
        "How many slots should this giveaway have?\n"
        "Reply with a number, or 'unlimited'.")
    return SLOTS


async def giveaway_slots(update: Update,
                         context: ContextTypes.DEFAULT_TYPE) -> int:
    """Step 4: the slot count, then pick the group and confirm.

    A number caps the entries — when the last slot is taken the
    giveaway ends at once and the winner is picked. "unlimited"
    means no cap, like before.
    """
    text = update.message.text.strip()
    if text.lower() == "unlimited":
        context.user_data["create_max_slots"] = None
    else:
        slots = gw.parse_slots(text)
        if slots is None:
            await update.message.reply_text(
                "I did not understand that.\n"
                "Reply with a number of slots, or 'unlimited'.")
            return SLOTS
        context.user_data["create_max_slots"] = slots
    groups = await _store(context).list_groups()
    if not groups:
        await update.message.reply_text(
            "Add me to your group first, then tap Create Giveaway "
            "again. I need to know where to post the giveaway.")
        return ConversationHandler.END
    if len(groups) == 1:
        context.user_data["create_chat_id"] = groups[0]["id"]
        context.user_data["create_chat_title"] = groups[0]["title"]
        await update.message.reply_text(
            _confirm_text(context), reply_markup=_confirm_keyboard())
        return CONFIRM
    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton(g["title"] or str(g["id"]),
                             callback_data=f"pickgroup:{g['id']}")
    ] for g in groups])
    await update.message.reply_text(
        "Which group should the giveaway run in?",
        reply_markup=keyboard)
    return GROUP


def _confirm_text(context: ContextTypes.DEFAULT_TYPE) -> str:
    """Confirm screen: prize, group, duration, slots, end time."""
    seconds = context.user_data["create_seconds"]
    max_slots = context.user_data.get("create_max_slots")
    slots_line = (f"Slots: {max_slots}" if max_slots is not None
                  else "Slots: Unlimited")
    return (
        "Confirm this giveaway:\n"
        f"Prize: {context.user_data['create_prize']}\n"
        f"Group: {context.user_data.get('create_chat_title', '')}\n"
        f"Duration: {gw.format_remaining(seconds)}\n"
        f"{slots_line}\n"
        f"Ends: {gw.format_end_time(int(time.time()) + seconds)}\n"
        "\n"
        "Entry needs @SiDUpdatE."
    )


def _confirm_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("Yes, post it", callback_data="create:yes"),
        InlineKeyboardButton("No, cancel", callback_data="create:no"),
    ]])


async def giveaway_group_pick(update: Update,
                              context: ContextTypes.DEFAULT_TYPE) -> int:
    """Sadiq picked the group (bot is in more than one): confirm."""
    query = update.callback_query
    await query.answer()
    chat_id = int(query.data.split(":", 1)[1])
    groups = {g["id"]: g for g in await _store(context).list_groups()}
    if chat_id not in groups:
        await query.edit_message_text(
            "That group is no longer available. "
            "Tap Create Giveaway to start again.")
        return ConversationHandler.END
    context.user_data["create_chat_id"] = chat_id
    context.user_data["create_chat_title"] = groups[chat_id]["title"]
    await query.edit_message_text(_confirm_text(context),
                                  reply_markup=_confirm_keyboard())
    return CONFIRM


async def giveaway_confirm(update: Update,
                           context: ContextTypes.DEFAULT_TYPE) -> int:
    """Step 4: Sadiq confirms — post the giveaway and start the clock."""
    query = update.callback_query
    await query.answer()
    if query.data == "create:no":
        await query.edit_message_text("Giveaway cancelled. Nothing was posted.")
        return ConversationHandler.END

    store = _store(context)
    chat_id = context.user_data["create_chat_id"]
    seconds = context.user_data["create_seconds"]
    now = int(time.time())
    giveaway_id = await store.next_id()
    giveaway = {
        "id": giveaway_id,
        "prize": context.user_data["create_prize"],
        "chat_id": chat_id,
        "chat_title": context.user_data.get("create_chat_title", ""),
        "created_by": update.effective_user.id,
        "created_at": now,
        "ends_at": now + seconds,
        "duration_seconds": seconds,
        "max_slots": context.user_data.get("create_max_slots"),
        "status": "active",
    }
    message = await context.bot.send_message(
        chat_id=chat_id,
        text=gw.giveaway_text(giveaway, 0, seconds),
        reply_markup=_enter_keyboard(giveaway_id),
    )
    giveaway["message_id"] = message.message_id
    await store.set_active(giveaway)
    _schedule_jobs(context, giveaway)
    await query.edit_message_text(
        f"Giveaway posted: {giveaway['prize']} - "
        f"{gw.format_remaining(seconds)}. Good luck to everyone.")
    logger.info("Giveaway %s created in chat %s: %s for %ss",
                giveaway_id, chat_id, giveaway["prize"], seconds)
    return ConversationHandler.END


async def giveaway_cancel(update: Update,
                          context: ContextTypes.DEFAULT_TYPE) -> int:
    """Sadiq backs out of the /giveaway conversation."""
    await update.message.reply_text("Giveaway creation cancelled.")
    return ConversationHandler.END


# --- Redeem-code conversation ---


def _redeem_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("Cancel", callback_data="redeem:cancel"),
    ]])


async def redeem_start(update: Update,
                       context: ContextTypes.DEFAULT_TYPE) -> int:
    """'Redeem code' button: ask for the code, with a Cancel button."""
    query = update.callback_query
    await query.answer()
    await query.edit_message_text(
        "Redeem code — Send your code below.",
        reply_markup=_redeem_keyboard())
    return REDEEM_CODE


async def redeem_code_msg(update: Update,
                          context: ContextTypes.DEFAULT_TYPE) -> int:
    """A code was sent. Validate it step by step; the code is only
    spent once the sender is actually entered in the giveaway."""
    code = update.message.text.strip().upper()
    user = update.effective_user
    store = _store(context)
    record = await store.get_code(code)
    if record is None:
        await update.message.reply_text(
            "That code is not valid. Check it and try again.")
        return REDEEM_CODE
    giveaway = await store.get_active()
    if giveaway is None or giveaway["id"] != record["giveaway_id"]:
        await update.message.reply_text(
            "That code is for a giveaway that is not running.")
        return ConversationHandler.END
    if record.get("used_by") is not None:
        await update.message.reply_text("That code has already been used.")
        return ConversationHandler.END

    # --- Membership gate: channel only (same as tapping Enter). ---
    in_channel = await _is_member(context.bot, CHANNEL_CHAT, user.id)
    if in_channel is None:
        await update.message.reply_text(
            "The bot cannot check membership yet. Sadiq needs to add "
            "the bot as admin of @SiDUpdatE first.")
        return REDEEM_CODE
    if not in_channel:
        await update.message.reply_text(
            "Join @SiDUpdatE first, then send your code again.")
        return REDEEM_CODE

    if gw.is_full(giveaway, await store.entry_count(giveaway["id"])):
        await update.message.reply_text(
            gw.full_text(giveaway,
                         await store.entry_count(giveaway["id"])))
        return ConversationHandler.END

    added = await store.add_entry(
        giveaway["id"],
        entrant_record(user.id, user.first_name, user.username))
    if not added:
        await update.message.reply_text("You already entered this giveaway.")
        return ConversationHandler.END
    count = await store.entry_count(giveaway["id"])
    if (giveaway.get("max_slots") is not None
            and count > giveaway["max_slots"]):
        # A race pushed this entry past the cap: bounce it, and do
        # not spend the code.
        await store.remove_entry(giveaway["id"], user.id)
        await update.message.reply_text(
            gw.full_text(giveaway, giveaway["max_slots"]))
        return ConversationHandler.END
    await store.redeem_code(code, user.id)
    await update.message.reply_text(
        "Code accepted — you are in the giveaway. Good luck.")
    if gw.is_full(giveaway, count):
        # Last slot taken: draw the winner now.
        await _finish_giveaway(context, giveaway)
        return ConversationHandler.END
    await _refresh_message(context, giveaway)
    return ConversationHandler.END


async def redeem_cancel(update: Update,
                        context: ContextTypes.DEFAULT_TYPE) -> int:
    """Cancel button on the redeem screen: back to the menu."""
    query = update.callback_query
    await query.answer()
    await _edit_menu(query, START_TEXT,
                     reply_markup=_menu_keyboard(_show_create(update)))
    return ConversationHandler.END


async def redeem_cancel_text(update: Update,
                             context: ContextTypes.DEFAULT_TYPE) -> int:
    """Sadiq or anyone sends /cancel while redeeming a code."""
    await update.message.reply_text("Code redeem cancelled.")
    return ConversationHandler.END


# --- Menu buttons (under /start and /help) ---


async def _edit_menu(query, text: str, reply_markup=None) -> None:
    """Edit the menu message, ignoring 'message is not modified'
    (tapping the same button twice is not an error)."""
    try:
        await query.edit_message_text(text, reply_markup=reply_markup)
    except BadRequest as exc:
        if "not modified" not in str(exc).lower():
            raise


async def menu_callback(update: Update,
                        context: ContextTypes.DEFAULT_TYPE) -> None:
    """Menu buttons: Giveaway, How it works, Winners."""
    query = update.callback_query
    action = query.data.split(":", 1)[1]
    if action == "giveaway":
        await query.answer()
        giveaway = await _store(context).get_active()
        if giveaway is None:
            await _edit_menu(
                query,
                "No active giveaway right now.\n"
                "Watch @SiDUpdatE and the group for the next one.",
                reply_markup=_menu_keyboard(_show_create(update)))
            return
        remaining = giveaway["ends_at"] - int(time.time())
        if remaining <= 0:
            await _edit_menu(
                query,
                "That giveaway has just ended.",
                reply_markup=_menu_keyboard(_show_create(update)))
            return
        count = await _store(context).entry_count(giveaway["id"])
        if gw.is_full(giveaway, count):
            await _edit_menu(
                query,
                gw.full_text(giveaway, count),
                reply_markup=_menu_keyboard(_show_create(update)))
            return
        await _edit_menu(
            query,
            gw.giveaway_text(giveaway, count, remaining),
            reply_markup=_enter_keyboard(giveaway["id"]))
        return
    if action == "how":
        await query.answer()
        await _edit_menu(query, HELP_TEXT,
                         reply_markup=_menu_keyboard(_show_create(update)))
        return
    if action == "winners":
        if not _is_admin(query.from_user.id):
            await query.answer("Only Sadiq can see the winners list.",
                               show_alert=True)
            return
        await query.answer()
        winners = await _store(context).list_winners(limit=10)
        await _edit_menu(query, gw.winners_text(winners),
                         reply_markup=_menu_keyboard(_show_create(update)))
        return


# --- Enter button ---


async def enter_callback(update: Update,
                         context: ContextTypes.DEFAULT_TYPE) -> None:
    """One tap to enter. Membership of the channel is checked
    first; one entry per user, no duplicates. When a slot-limited
    giveaway fills up with this entry, it ends at once and the
    winner is picked instead of waiting for the timer."""
    query = update.callback_query
    user = query.from_user
    gid = query.data.split(":", 1)[1]
    store = _store(context)
    giveaway = await store.get_active()
    if giveaway is None or giveaway["id"] != gid:
        await query.answer("This giveaway has ended.", show_alert=True)
        return
    if giveaway["ends_at"] <= int(time.time()):
        await query.answer("This giveaway has ended.", show_alert=True)
        return

    # --- Membership gate: channel only. ---
    in_channel = await _is_member(context.bot, CHANNEL_CHAT, user.id)
    if in_channel is None:
        await query.answer(
            "The bot cannot check membership yet. Sadiq needs to add "
            "the bot as admin of @SiDUpdatE first.",
            show_alert=True)
        return
    if not in_channel:
        await query.answer(
            "Join @SiDUpdatE first, then tap Enter again.",
            show_alert=True)
        return

    # --- Slot cap: refuse when the giveaway is already full. ---
    if gw.is_full(giveaway, await store.entry_count(gid)):
        await query.answer(FULL_ALERT, show_alert=True)
        return

    added = await store.add_entry(
        gid, entrant_record(user.id, user.first_name, user.username))
    if not added:
        await query.answer("You already entered this giveaway.")
        return
    count = await store.entry_count(gid)
    if (giveaway.get("max_slots") is not None
            and count > giveaway["max_slots"]):
        # A race pushed this entry past the cap: bounce it.
        await store.remove_entry(gid, user.id)
        await query.answer(FULL_ALERT, show_alert=True)
        return
    await query.answer("You are in. Good luck.")
    if gw.is_full(giveaway, count):
        # Last slot taken: draw the winner now.
        await _finish_giveaway(context, giveaway)
        return
    await _refresh_message(context, giveaway)


# --- Group tracking (for DM creation) ---


async def track_group(update: Update,
                      context: ContextTypes.DEFAULT_TYPE) -> None:
    """Remember groups the bot joins or leaves, so DM creation
    knows where the giveaway can be posted."""
    member_update = update.my_chat_member
    chat = member_update.chat
    if chat.type not in ("group", "supergroup"):
        return
    store = _store(context)
    if member_update.new_chat_member.status in ("member", "administrator"):
        await store.add_group(chat.id, chat.title or "")
        logger.info("Bot added to group %s (%s)", chat.id, chat.title)
    elif member_update.new_chat_member.status in ("left", "kicked"):
        await store.remove_group(chat.id)
        logger.info("Bot removed from group %s", chat.id)


# --- Jobs ---


async def countdown_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Every minute: refresh the giveaway post (count + time left)."""
    store = _store(context)
    giveaway = await store.get_active()
    if giveaway is None:
        return
    if giveaway["ends_at"] <= int(time.time()):
        return  # the end job will finish it
    await _refresh_message(context, giveaway)


async def end_giveaway_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Time is up: finish the giveaway and announce the winner."""
    store = _store(context)
    giveaway = await store.get_active()
    if giveaway is None:
        return
    await _finish_giveaway(context, giveaway)


# --- Startup ---


async def post_init(app: Application) -> None:
    """Create the store and recover any giveaway that was active when
    the bot last stopped (redeploy or crash)."""
    store, _client = create_store()
    app.bot_data["store"] = store
    logger.info("store backend: %s", store.backend)
    if store.backend != "redis":
        logger.warning(
            "REDIS_URL is not set — state lives in memory and will be "
            "lost on restart. Set REDIS_URL on Render (Render Key Value).")
    giveaway = await store.get_active()
    if giveaway is None:
        return
    logger.info("Recovering active giveaway %s (ends %s)",
                giveaway["id"], gw.format_end_time(giveaway["ends_at"]))
    if giveaway["ends_at"] <= int(time.time()):
        # It ended while the bot was down — finish it now.
        await _finish_giveaway_from_app(app, giveaway)
    else:
        _schedule_jobs_from_app(app, giveaway)


def _schedule_jobs_from_app(app: Application, giveaway: dict) -> None:
    """Schedule end + countdown jobs without a handler context."""
    if app.job_queue is None:
        return
    delay = max(1, giveaway["ends_at"] - int(time.time()))
    app.job_queue.run_once(
        end_giveaway_job, when=delay,
        data={"giveaway_id": giveaway["id"]},
        chat_id=giveaway["chat_id"], name=f"end-{giveaway['id']}",
    )
    app.job_queue.run_repeating(
        countdown_job, interval=COUNTDOWN_INTERVAL, first=COUNTDOWN_INTERVAL,
        data={"giveaway_id": giveaway["id"]},
        chat_id=giveaway["chat_id"], name=f"count-{giveaway['id']}",
    )


async def _finish_giveaway_from_app(app: Application,
                                    giveaway: dict) -> None:
    """Finish a giveaway at startup (it ended while the bot was down)."""
    store = app.bot_data["store"]
    entries = await store.get_entries(giveaway["id"])
    winner = gw.pick_winner(entries)
    try:
        await app.bot.edit_message_text(
            chat_id=giveaway["chat_id"],
            message_id=giveaway["message_id"],
            text=gw.ended_text(giveaway, winner, len(entries)),
            parse_mode="HTML",
        )
    except BadRequest as exc:
        logger.warning("recovery end edit failed: %s", exc)
    try:
        await app.bot.send_message(
            chat_id=giveaway["chat_id"],
            text=gw.announcement_text(giveaway, winner, len(entries)),
            parse_mode="HTML",
        )
    except Exception:
        logger.exception("recovery winner announcement failed")
    if winner is not None:
        await store.add_winner({
            "giveaway_id": giveaway["id"],
            "prize": giveaway["prize"],
            "winner_id": winner["user_id"],
            "winner_name": winner["first_name"],
            "winner_username": winner.get("username"),
            "ended_at": int(time.time()),
            "chat_id": giveaway["chat_id"],
        })
    await store.clear_codes(giveaway["id"])
    await store.clear_entries(giveaway["id"])
    await store.clear_active()


def build_app(token: str) -> Application:
    app = (
        Application.builder()
        .token(token)
        .post_init(post_init)
        .build()
    )
    conversation = ConversationHandler(
        entry_points=[CommandHandler("giveaway", giveaway_start),
                      CallbackQueryHandler(giveaway_start_cb,
                                           pattern=r"^menu:create$")],
        states={
            PRIZE: [MessageHandler(filters.TEXT & ~filters.COMMAND,
                                   giveaway_prize)],
            DURATION: [MessageHandler(filters.TEXT & ~filters.COMMAND,
                                      giveaway_duration)],
            SLOTS: [MessageHandler(filters.TEXT & ~filters.COMMAND,
                                   giveaway_slots)],
            GROUP: [CallbackQueryHandler(giveaway_group_pick,
                                         pattern=r"^pickgroup:")],
            CONFIRM: [CallbackQueryHandler(giveaway_confirm,
                                           pattern=r"^create:(yes|no)$")],
        },
        fallbacks=[CommandHandler("cancel", giveaway_cancel)],
        per_chat=True,
        per_user=True,
    )
    redeem_conversation = ConversationHandler(
        entry_points=[CallbackQueryHandler(redeem_start,
                                           pattern=r"^menu:redeem$")],
        states={
            REDEEM_CODE: [MessageHandler(filters.TEXT & ~filters.COMMAND,
                                         redeem_code_msg)],
        },
        fallbacks=[CallbackQueryHandler(redeem_cancel,
                                        pattern=r"^redeem:cancel$"),
                   CommandHandler("cancel", redeem_cancel_text)],
        per_chat=True,
        per_user=True,
    )
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("time", time_cmd))
    app.add_handler(CommandHandler("winners", winners_cmd))
    app.add_handler(CommandHandler("code", code_cmd))
    app.add_handler(CommandHandler("end", end_cmd))
    # Group join/leave tracking: remembers where the bot can post.
    app.add_handler(ChatMemberHandler(
        track_group, chat_member_types=ChatMemberHandler.MY_CHAT_MEMBER))
    # The /giveaway conversation comes BEFORE the standalone /cancel
    # handler: while Sadiq is mid-conversation, /cancel must back out
    # of the conversation (the fallback); when no conversation is
    # active, the update falls through to cancel_cmd below.
    app.add_handler(conversation)
    app.add_handler(redeem_conversation)
    app.add_handler(CommandHandler("cancel", cancel_cmd))
    app.add_handler(CallbackQueryHandler(menu_callback,
                                         pattern=r"^menu:(giveaway|how|winners)$"))
    app.add_handler(CallbackQueryHandler(enter_callback,
                                         pattern=r"^enter:"))
    return app


def main() -> None:
    token = os.environ.get("BOT_TOKEN", "")
    if not token or token.startswith("PASTE_"):
        raise SystemExit(
            "BOT_TOKEN is missing. Create the bot with @BotFather, put "
            "the token in .env (local) or in Render environment variables, "
            "then start again. See README.md.")
    logger.info("SID Giveaway bot starting… (channel: @%s, admin: %s)",
                CHANNEL_USERNAME, ADMIN_ID)
    build_app(token).run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
