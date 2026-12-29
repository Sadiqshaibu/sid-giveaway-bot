#!/usr/bin/env python3
"""SID Giveaway — pure giveaway logic (no Telegram imports).

This module is deliberately free of python-telegram-bot so it can be
unit-tested offline. It covers:

  * parsing a duration Sadiq types ("2 days", "5 hours", "30m")
  * formatting the time left and the end time (WAT)
  * picking a random winner from the entrants
  * building every message the bot sends (plain text, no emojis —
    Sadiq's rule for this bot)

All user-supplied text (prize, names) is HTML-escaped where a message
uses HTML parse mode, so a prize like "5k <airtime>" cannot break the
markup.
"""

from __future__ import annotations

import html
import random
import re
import secrets
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

# Sadiq's rules for this bot.
NO_EMOJI_NOTE = "Plain text only — no emojis in bot messages."

MIN_DURATION_SECONDS = 60            # 1 minute
MAX_DURATION_SECONDS = 30 * 86400    # 30 days

MAX_SLOTS = 10000                    # slot cap for a giveaway

WAT = ZoneInfo("Africa/Lagos")

_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I
_CODE_RE = re.compile(r"^SID-[A-Z0-9]{4}-[A-Z0-9]{4}$")

_DURATION_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([a-z]*)\s*$", re.IGNORECASE)

_UNITS = {
    "": 60, "m": 60, "min": 60, "mins": 60,
    "minute": 60, "minutes": 60,
    "h": 3600, "hr": 3600, "hrs": 3600,
    "hour": 3600, "hours": 3600,
    "d": 86400, "day": 86400, "days": 86400,
    "w": 604800, "week": 604800, "weeks": 604800,
}


def parse_duration(text: str) -> int | None:
    """Parse a duration Sadiq types into seconds.

    Accepts "30m", "30 minutes", "2h", "2 hours", "3d", "3 days",
    "1w", "1 week", or a bare number (taken as minutes).
    Returns None when the text is not a usable duration, or when it
    is outside the 1 minute – 30 days range.
    """
    if not text:
        return None
    match = _DURATION_RE.match(text.strip())
    if not match:
        return None
    amount = float(match.group(1))
    unit = match.group(2).lower()
    if unit not in _UNITS:
        return None
    seconds = int(amount * _UNITS[unit])
    if seconds < MIN_DURATION_SECONDS or seconds > MAX_DURATION_SECONDS:
        return None
    return seconds


def format_remaining(seconds: int) -> str:
    """Human time left, at most two units: '2 days 3 hours'."""
    seconds = max(0, int(seconds))
    if seconds < 60:
        return "less than a minute"
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    parts = []
    if days:
        parts.append(f"{days} day{'s' if days != 1 else ''}")
    if hours:
        parts.append(f"{hours} hour{'s' if hours != 1 else ''}")
    if minutes and len(parts) < 2:
        parts.append(f"{minutes} minute{'s' if minutes != 1 else ''}")
    return " ".join(parts[:2])


def format_end_time(epoch: int) -> str:
    """End time in Sadiq's timezone, e.g. '22 Dec 2026, 20:00 WAT'."""
    dt = datetime.fromtimestamp(epoch, tz=WAT)
    return dt.strftime("%d %b %Y, %H:%M WAT")


def format_date(epoch: int) -> str:
    """Short date in WAT, e.g. '22 Dec 2026'."""
    return datetime.fromtimestamp(epoch, tz=WAT).strftime("%d %b %Y")


def parse_slots(text: str) -> int | None:
    """Parse the slot count Sadiq types when creating a giveaway.

    "unlimited" (any case) means no cap — returns None. A whole
    number from 1 to MAX_SLOTS returns that int. Anything else
    (0, negative, decimal, words, empty) returns None, which the
    caller treats as "not understood" — except that the literal
    "unlimited" is the valid way to ask for no cap.
    """
    if not text:
        return None
    cleaned = text.strip().lower()
    if cleaned == "unlimited":
        return None
    if not re.fullmatch(r"\d+", cleaned):
        return None
    slots = int(cleaned)
    if slots < 1 or slots > MAX_SLOTS:
        return None
    return slots


def generate_code() -> str:
    """A one-use redeem code: SID-XXXX-XXXX, uppercase letters and
    digits (no 0/O/1/I, so a code read off a screenshot is hard to
    mistype)."""
    part = lambda: "".join(secrets.choice(_CODE_ALPHABET) for _ in range(4))
    return f"SID-{part()}-{part()}"


def is_valid_code_format(code: str) -> bool:
    """True when a string looks like a code this bot generated."""
    return bool(_CODE_RE.match(code.strip().upper()))


def is_full(giveaway: dict, entry_count: int) -> bool:
    """True when a slot-limited giveaway has no slots left."""
    max_slots = giveaway.get("max_slots")
    if max_slots is None:
        return False
    return entry_count >= max_slots


def format_slots(giveaway: dict, entry_count: int) -> str:
    """Slots line for a giveaway: 'Slots: 12/50' when limited, or
    'Entries: 12' when unlimited."""
    max_slots = giveaway.get("max_slots")
    if max_slots is None:
        return f"Entries: {entry_count}"
    return f"Slots: {entry_count}/{max_slots}"


def full_text(giveaway: dict, entry_count: int) -> str:
    """Shown when a slot-limited giveaway is full (plain text)."""
    return (
        "GIVEAWAY FULL\n"
        "\n"
        f"Prize: {giveaway['prize']}\n"
        f"{format_slots(giveaway, entry_count)}\n"
        "\n"
        "All slots are gone. Watch for the next one.\n"
    )


def pick_winner(entries: list[dict]) -> dict | None:
    """Pick ONE random winner from the entrants, or None if no entries.

    Uses SystemRandom so the pick is fair — nobody can call it rigged.
    """
    if not entries:
        return None
    return random.SystemRandom().choice(entries)


def giveaway_text(giveaway: dict, entry_count: int,
                  remaining_seconds: int) -> str:
    """The giveaway post shown in the group (plain text)."""
    return (
        "GIVEAWAY - SID-UPDATE\n"
        "\n"
        f"Prize: {giveaway['prize']}\n"
        "\n"
        "How to enter:\n"
        "1. Join @SiDUpdatE\n"
        "2. Tap the Enter button below\n"
        "\n"
        f"{format_slots(giveaway, entry_count)}\n"
        f"Time left: {format_remaining(remaining_seconds)}\n"
        f"Ends: {format_end_time(giveaway['ends_at'])}\n"
    )


def ended_text(giveaway: dict, winner: dict | None,
               entry_count: int) -> str:
    """The giveaway post after it ends (HTML — winner is a mention)."""
    prize = html.escape(giveaway["prize"])
    if winner is None:
        winner_line = "Winner: none - no entries"
    else:
        winner_line = (
            "Winner: "
            f"<a href=\"tg://user?id={winner['user_id']}\">"
            f"{html.escape(winner['first_name'])}</a>"
        )
        if winner.get("username"):
            winner_line += f" (@{html.escape(winner['username'])})"
    return (
        "GIVEAWAY ENDED\n"
        "\n"
        f"Prize: {prize}\n"
        f"{winner_line}\n"
        f"Entries: {entry_count}\n"
        f"Ended: {format_end_time(giveaway['ends_at'])}\n"
    )


def announcement_text(giveaway: dict, winner: dict | None,
                      entry_count: int) -> str:
    """Public winner announcement sent to the group (HTML)."""
    prize = html.escape(giveaway["prize"])
    if winner is None:
        return (
            "GIVEAWAY ENDED\n"
            "\n"
            f"Prize: {prize}\n"
            "No entries, so no winner this time.\n"
            f"Entries: {entry_count}\n"
        )
    name = html.escape(winner["first_name"])
    mention = f"<a href=\"tg://user?id={winner['user_id']}\">{name}</a>"
    if winner.get("username"):
        mention += f" (@{html.escape(winner['username'])})"
    return (
        "GIVEAWAY ENDED - WE HAVE A WINNER\n"
        "\n"
        f"Prize: {prize}\n"
        f"Winner: {mention}\n"
        f"Entries: {entry_count}\n"
        "\n"
        "Sadiq will contact the winner to arrange the prize.\n"
        "Thank you to everyone who entered.\n"
    )


def cancelled_text(giveaway: dict, entry_count: int) -> str:
    """The giveaway post after Sadiq cancels it (plain text)."""
    return (
        "GIVEAWAY CANCELLED\n"
        "\n"
        f"Prize: {giveaway['prize']}\n"
        f"Entries: {entry_count}\n"
        "\n"
        "This giveaway was cancelled by Sadiq. No winner was picked.\n"
    )


def winners_text(winners: list[dict]) -> str:
    """The saved winners list Sadiq sees with /winners (plain text)."""
    if not winners:
        return "No winners yet. Winners will show here after the first giveaway ends."
    lines = ["WINNERS LIST - SID GIVEAWAY", ""]
    for i, w in enumerate(winners, start=1):
        name = w.get("winner_name", "Unknown")
        username = w.get("winner_username")
        who = f"{name} (@{username})" if username else name
        lines.append(
            f"{i}. {w['prize']} - {who} - {format_date(w['ended_at'])}"
        )
    return "\n".join(lines) + "\n"
