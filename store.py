#!/usr/bin/env python3
"""SID Giveaway — persistence.

All giveaway state lives in ONE place with a fixed key scheme:

  * ``giveaway:active``            -> JSON of the active giveaway (or absent)
  * ``giveaway:entries:<gid>``     -> hash user_id -> JSON entrant record
  * ``giveaway:winners``           -> list of JSON winner records (newest first)
  * ``giveaway:counter``           -> integer giveaway id counter
  * ``giveaway:groups``            -> hash chat_id -> group title, for the
    groups the bot is in (so DM creation knows where to post)

Two backends share the same async interface:

  * Redis (``redis.asyncio``) when REDIS_URL is set — a Render Key
    Value instance. This is the one that survives redeploys, the same
    proven approach as Leon's brain (sid-chat-bot/brain.py).
  * In-memory dicts when REDIS_URL is unset — for local dev and tests
    only. It resets when the process restarts, so it must never be the
    backend on Render.

The redis import is lazy (inside create_client) so unit tests can use
the memory backend without the package installed.
"""

from __future__ import annotations

import json
import os
import time

REDIS_URL_ENV = "REDIS_URL"

ACTIVE_KEY = "giveaway:active"
WINNERS_KEY = "giveaway:winners"
COUNTER_KEY = "giveaway:counter"
GROUPS_KEY = "giveaway:groups"
MAX_WINNERS = 100


def entries_key(giveaway_id: str) -> str:
    return f"giveaway:entries:{giveaway_id}"


def create_redis_client(url: str | None = None):
    """Build a Redis client from REDIS_URL, or None when unset."""
    url = url or os.environ.get(REDIS_URL_ENV, "")
    if not url:
        return None
    import redis.asyncio as aioredis
    return aioredis.from_url(url, decode_responses=True)


class RedisStore:
    """Giveaway state in Redis — survives redeploys."""

    backend = "redis"

    def __init__(self, client):
        self._redis = client

    async def get_active(self) -> dict | None:
        raw = await self._redis.get(ACTIVE_KEY)
        return json.loads(raw) if raw else None

    async def set_active(self, giveaway: dict) -> None:
        await self._redis.set(ACTIVE_KEY, json.dumps(giveaway))

    async def clear_active(self) -> None:
        await self._redis.delete(ACTIVE_KEY)

    async def next_id(self) -> str:
        n = await self._redis.incr(COUNTER_KEY)
        return f"g{n}"

    async def add_entry(self, giveaway_id: str, user: dict) -> bool:
        """Add one entrant. Returns False if they already entered."""
        key = entries_key(giveaway_id)
        added = await self._redis.hsetnx(
            key, str(user["user_id"]), json.dumps(user))
        return bool(added)

    async def get_entries(self, giveaway_id: str) -> list[dict]:
        raw = await self._redis.hgetall(entries_key(giveaway_id))
        entries = [json.loads(v) for v in raw.values()]
        entries.sort(key=lambda e: e.get("entered_at", 0))
        return entries

    async def entry_count(self, giveaway_id: str) -> int:
        return await self._redis.hlen(entries_key(giveaway_id))

    async def clear_entries(self, giveaway_id: str) -> None:
        await self._redis.delete(entries_key(giveaway_id))

    async def add_winner(self, winner: dict) -> None:
        await self._redis.lpush(WINNERS_KEY, json.dumps(winner))
        await self._redis.ltrim(WINNERS_KEY, 0, MAX_WINNERS - 1)

    async def list_winners(self, limit: int = 10) -> list[dict]:
        raw = await self._redis.lrange(WINNERS_KEY, 0, limit - 1)
        return [json.loads(v) for v in raw]

    async def add_group(self, chat_id: int, title: str) -> None:
        await self._redis.hset(GROUPS_KEY, str(chat_id), title)

    async def remove_group(self, chat_id: int) -> None:
        await self._redis.hdel(GROUPS_KEY, str(chat_id))

    async def list_groups(self) -> list[dict]:
        raw = await self._redis.hgetall(GROUPS_KEY)
        groups = [{"id": int(cid), "title": title}
                  for cid, title in raw.items()]
        groups.sort(key=lambda g: (g["title"] or "").lower())
        return groups


class MemoryStore:
    """Giveaway state in memory — local dev and tests only."""

    backend = "memory"

    def __init__(self):
        self._active: dict | None = None
        self._entries: dict[str, dict[int, dict]] = {}
        self._winners: list[dict] = []
        self._counter = 0
        self._groups: dict[int, str] = {}

    async def get_active(self) -> dict | None:
        return self._active

    async def set_active(self, giveaway: dict) -> None:
        self._active = giveaway

    async def clear_active(self) -> None:
        self._active = None

    async def next_id(self) -> str:
        self._counter += 1
        return f"g{self._counter}"

    async def add_entry(self, giveaway_id: str, user: dict) -> bool:
        bucket = self._entries.setdefault(giveaway_id, {})
        if user["user_id"] in bucket:
            return False
        bucket[user["user_id"]] = user
        return True

    async def get_entries(self, giveaway_id: str) -> list[dict]:
        entries = list(self._entries.get(giveaway_id, {}).values())
        entries.sort(key=lambda e: e.get("entered_at", 0))
        return entries

    async def entry_count(self, giveaway_id: str) -> int:
        return len(self._entries.get(giveaway_id, {}))

    async def clear_entries(self, giveaway_id: str) -> None:
        self._entries.pop(giveaway_id, None)

    async def add_winner(self, winner: dict) -> None:
        self._winners.insert(0, winner)
        self._winners = self._winners[:MAX_WINNERS]

    async def list_winners(self, limit: int = 10) -> list[dict]:
        return self._winners[:limit]

    async def add_group(self, chat_id: int, title: str) -> None:
        self._groups[chat_id] = title

    async def remove_group(self, chat_id: int) -> None:
        self._groups.pop(chat_id, None)

    async def list_groups(self) -> list[dict]:
        groups = [{"id": cid, "title": title}
                  for cid, title in self._groups.items()]
        groups.sort(key=lambda g: (g["title"] or "").lower())
        return groups


def create_store():
    """Pick the backend: Redis when REDIS_URL is set, else memory.

    Returns (store, redis_client_or_None). On Render REDIS_URL must
    be set — running there without it means giveaways would be lost
    on redeploy, so the caller should warn loudly.
    """
    client = create_redis_client()
    if client is not None:
        return RedisStore(client), client
    return MemoryStore(), None


def entrant_record(user_id: int, first_name: str,
                   username: str | None) -> dict:
    """One entrant's record, as stored."""
    return {
        "user_id": user_id,
        "first_name": first_name,
        "username": username,
        "entered_at": int(time.time()),
    }
