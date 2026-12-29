"""Unit tests for the giveaway store (store.py).

Both backends share one interface: MemoryStore (local dev) and
RedisStore (Render). RedisStore is tested against a tiny fake Redis
client so no server is needed.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from store import MemoryStore, RedisStore, entrant_record


class FakeRedis:
    """Minimal async Redis stand-in (enough for the store's commands)."""

    def __init__(self):
        self.kv = {}
        self.hashes = {}
        self.lists = {}

    async def get(self, k):
        return self.kv.get(k)

    async def set(self, k, v):
        self.kv[k] = v

    async def delete(self, *ks):
        for k in ks:
            self.kv.pop(k, None)
            self.hashes.pop(k, None)
            self.lists.pop(k, None)

    async def incr(self, k):
        self.kv[k] = int(self.kv.get(k, 0)) + 1
        return self.kv[k]

    async def hsetnx(self, k, f, v):
        h = self.hashes.setdefault(k, {})
        if f in h:
            return 0
        h[f] = v
        return 1

    async def hset(self, k, f, v):
        self.hashes.setdefault(k, {})[f] = v

    async def hdel(self, k, f):
        self.hashes.get(k, {}).pop(f, None)

    async def hgetall(self, k):
        return dict(self.hashes.get(k, {}))

    async def hlen(self, k):
        return len(self.hashes.get(k, {}))

    async def lpush(self, k, v):
        self.lists.setdefault(k, []).insert(0, v)

    async def ltrim(self, k, a, b):
        self.lists[k] = self.lists.get(k, [])[a:b + 1]

    async def lrange(self, k, a, b):
        return self.lists.get(k, [])[a:b + 1]


def _run(coro):
    return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(coro)


async def _lifecycle(store):
    assert await store.get_active() is None
    assert await store.entry_count("g1") == 0

    gid = await store.next_id()
    assert gid == "g1"
    assert await store.next_id() == "g2"

    giveaway = {"id": gid, "prize": "5000 naira airtime",
                "chat_id": -1001, "message_id": 10,
                "created_at": 1000, "ends_at": 2000, "status": "active"}
    await store.set_active(giveaway)
    assert (await store.get_active())["prize"] == "5000 naira airtime"

    ada = entrant_record(1, "Ada", "ada")
    bob = entrant_record(2, "Bob", None)
    assert await store.add_entry(gid, ada) is True
    assert await store.add_entry(gid, ada) is False  # no duplicates
    assert await store.add_entry(gid, bob) is True
    assert await store.entry_count(gid) == 2
    entries = await store.get_entries(gid)
    assert [e["user_id"] for e in entries] == [1, 2]

    await store.add_winner({"giveaway_id": gid, "prize": "5000 naira",
                            "winner_id": 1, "winner_name": "Ada",
                            "winner_username": "ada", "ended_at": 2000,
                            "chat_id": -1001})
    winners = await store.list_winners()
    assert len(winners) == 1 and winners[0]["winner_name"] == "Ada"

    await store.clear_entries(gid)
    assert await store.entry_count(gid) == 0
    await store.clear_active()
    assert await store.get_active() is None

    # Redeem codes: create, get, redeem once, double-redeem refused,
    # unknown code refused, clear by giveaway.
    assert await store.get_code("SID-AAAA-1111") is None
    assert await store.redeem_code("SID-AAAA-1111", 1) is False
    await store.create_code("SID-AAAA-1111", gid)
    record = await store.get_code("SID-AAAA-1111")
    assert record is not None
    assert record["giveaway_id"] == gid
    assert record["used_by"] is None
    assert await store.redeem_code("SID-AAAA-1111", 1) is True
    assert await store.redeem_code("SID-AAAA-1111", 2) is False
    record = await store.get_code("SID-AAAA-1111")
    assert record["used_by"] == 1
    assert record["used_at"] is not None
    await store.create_code("SID-BBBB-2222", "g-other")
    await store.clear_codes(gid)
    assert await store.get_code("SID-AAAA-1111") is None
    assert await store.get_code("SID-BBBB-2222") is not None
    await store.clear_codes("g-other")
    assert await store.get_code("SID-BBBB-2222") is None

    # remove_entry: drop one entrant, keep the rest.
    await store.add_entry(gid, ada)
    await store.add_entry(gid, bob)
    assert await store.entry_count(gid) == 2
    await store.remove_entry(gid, 1)
    assert await store.entry_count(gid) == 1
    assert [e["user_id"] for e in await store.get_entries(gid)] == [2]
    await store.remove_entry(gid, 999)  # unknown user: no crash
    assert await store.entry_count(gid) == 1
    await store.clear_entries(gid)

    # Group tracking (for DM creation): add, list sorted, remove.
    assert await store.list_groups() == []
    await store.add_group(-1002, "Test Group")
    await store.add_group(-1001, "SID-UPDATE")
    assert await store.list_groups() == [
        {"id": -1001, "title": "SID-UPDATE"},
        {"id": -1002, "title": "Test Group"}]
    await store.remove_group(-1002)
    assert await store.list_groups() == [
        {"id": -1001, "title": "SID-UPDATE"}]


def test_memory_store():
    _run(_lifecycle(MemoryStore()))


def test_redis_store_with_fake_client():
    _run(_lifecycle(RedisStore(FakeRedis())))
