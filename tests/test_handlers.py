"""End-to-end lifecycle test through the real bot handlers.

Simulates the whole giveaway flow with fake Telegram objects (no
network): Sadiq creates a giveaway in the group, three users tap
Enter (one is not a channel member, one taps twice), time ends, the
winner is picked and announced, and the winners list records it.

Run:  python -m pytest tests/ -v
"""
import asyncio
import os
import sys
from unittest.mock import Mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("ADMIN_ID", "7086579122")
os.environ.setdefault("CHANNEL_USERNAME", "SiDUpdatE")

import bot as botmod
from store import MemoryStore

SADIQ_ID = 7086579122
GROUP_ID = -100123456789
CHANNEL = "@SiDUpdatE"


# --- Fake Telegram objects -----------------------------------------------

class FakeUser:
    def __init__(self, user_id, first_name, username=None):
        self.id = user_id
        self.first_name = first_name
        self.username = username


class FakeChat:
    def __init__(self, chat_id, chat_type="supergroup", title="SID-UPDATE"):
        self.id = chat_id
        self.type = chat_type
        self.title = title


class FakeMessage:
    _next_id = 1

    def __init__(self, text, chat, user):
        self.text = text
        self.chat = chat
        self.from_user = user
        self.message_id = FakeMessage._next_id
        FakeMessage._next_id += 1
        self.replies = []

    async def reply_text(self, text, **kwargs):
        reply = FakeMessage(text, self.chat, self.from_user)
        reply.reply_markup = kwargs.get("reply_markup")
        self.replies.append(reply)
        return reply


class FakeCallbackQuery:
    def __init__(self, data, user, message):
        self.data = data
        self.from_user = user
        self.message = message
        self.answers = []

    async def answer(self, text=None, show_alert=False):
        self.answers.append((text, show_alert))

    async def edit_message_text(self, text, **kwargs):
        self.message.text = text
        self.message.reply_markup = kwargs.get("reply_markup")
        return self.message


class FakeBot:
    def __init__(self):
        self.sent = []   # (chat_id, text, kwargs)
        self.edits = []  # (chat_id, message_id, text, kwargs)
        self.members = {}  # (chat_id, user_id) -> status
        self.username = "SiDGiveawayBot"
        self.id = 9171123965
        self._next_msg = 100

    async def send_message(self, chat_id, text, **kwargs):
        self.sent.append((chat_id, text, kwargs))
        msg = FakeMessage(text, FakeChat(chat_id), None)
        self._next_msg += 1
        msg.message_id = self._next_msg
        return msg

    async def edit_message_text(self, chat_id, message_id, text, **kwargs):
        self.edits.append((chat_id, message_id, text, kwargs))

    async def get_chat_member(self, chat_id, user_id):
        m = Mock()
        m.status = self.members.get((chat_id, user_id), "left")
        return m


class FakeJob:
    def __init__(self, callback, data, chat_id, name):
        self.callback = callback
        self.data = data
        self.chat_id = chat_id
        self.name = name
        self.removed = False

    def schedule_removal(self):
        self.removed = True


class FakeJobQueue:
    def __init__(self):
        self.jobs = []

    def run_once(self, callback, when, data=None, chat_id=None, name=None):
        job = FakeJob(callback, data, chat_id, name)
        self.jobs.append(job)
        return job

    def run_repeating(self, callback, interval, first=None, data=None,
                      chat_id=None, name=None):
        job = FakeJob(callback, data, chat_id, name)
        self.jobs.append(job)
        return job

    def get_jobs_by_name(self, name):
        return [j for j in self.jobs if j.name == name and not j.removed]


class FakeContext:
    def __init__(self, bot, store):
        self.bot = bot
        self.bot_data = {"store": store}
        self.user_data = {}
        self.job_queue = FakeJobQueue()
        self.job = None


def _update_msg(text, user, chat):
    u = Mock()
    msg = FakeMessage(text, chat, user)
    u.message = msg
    u.effective_user = user
    u.effective_chat = chat
    u.callback_query = None
    return u, msg


def _update_cb(data, user, message):
    u = Mock()
    q = FakeCallbackQuery(data, user, message)
    u.callback_query = q
    u.effective_user = user
    u.effective_chat = message.chat
    u.message = None
    return u, q


def _run(coro):
    return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(coro)


# --- The lifecycle --------------------------------------------------------


def test_full_lifecycle():
    async def scenario():
        store = MemoryStore()
        fake_bot = FakeBot()
        ctx = FakeContext(fake_bot, store)
        sadiq = FakeUser(SADIQ_ID, "Sadiq", "SiDUpdatE_TG")
        group = FakeChat(GROUP_ID)

        # 1. Non-admin cannot create a giveaway.
        stranger = FakeUser(999, "Stranger")
        u, msg = _update_msg("/giveaway", stranger, group)
        assert await botmod.giveaway_start(u, ctx) == botmod.ConversationHandler.END
        assert "Only Sadiq" in msg.replies[0].text

        # 2. Sadiq creates one: /giveaway -> prize -> duration -> confirm.
        u, msg = _update_msg("/giveaway", sadiq, group)
        assert await botmod.giveaway_start(u, ctx) == botmod.PRIZE
        assert "prize" in msg.replies[0].text.lower()

        u, msg = _update_msg("5000 naira airtime", sadiq, group)
        assert await botmod.giveaway_prize(u, ctx) == botmod.DURATION

        u, msg = _update_msg("2 minutes", sadiq, group)
        assert await botmod.giveaway_duration(u, ctx) == botmod.CONFIRM
        confirm_msg = msg.replies[0]
        assert "5000 naira airtime" in confirm_msg.text

        u, q = _update_cb("create:yes", sadiq, confirm_msg)
        assert await botmod.giveaway_confirm(u, ctx) == botmod.ConversationHandler.END
        # Giveaway posted in the group, active in the store, jobs set.
        assert len(fake_bot.sent) == 1
        chat_id, text, kwargs = fake_bot.sent[0]
        assert chat_id == GROUP_ID
        assert "5000 naira airtime" in text and "Entries: 0" in text
        active = await store.get_active()
        assert active is not None and active["prize"] == "5000 naira airtime"
        assert {j.name for j in ctx.job_queue.jobs} == {
            f"end-{active['id']}", f"count-{active['id']}"}
        posted_id = active["message_id"]

        # 3. Entries. Ada and Chidi are members; Bola is not in the channel.
        ada = FakeUser(1, "Ada", "ada")
        chidi = FakeUser(2, "Chidi", None)
        bola = FakeUser(3, "Bola", "bola")
        for uid in (1, 2, 3):
            fake_bot.members[(CHANNEL, uid)] = "member"
            fake_bot.members[(GROUP_ID, uid)] = "member"
        fake_bot.members[(CHANNEL, 3)] = "left"  # Bola not in the channel

        async def tap(user):
            u2, q2 = _update_cb(f"enter:{active['id']}", user,
                                FakeMessage(text, group, None))
            await botmod.enter_callback(u2, ctx)
            return q2.answers[-1]

        assert (await tap(ada)) == ("You are in. Good luck.", False)
        assert (await tap(ada)) == ("You already entered this giveaway.", False)
        assert (await tap(bola))[0].startswith("Join @SiDUpdatE first")
        assert (await tap(bola))[1] is True  # alert shown
        assert (await tap(chidi)) == ("You are in. Good luck.", False)
        assert await store.entry_count(active["id"]) == 2

        # 4. /time shows count and time left.
        u, msg = _update_msg("/time", ada, group)
        await botmod.time_cmd(u, ctx)
        assert "Entries: 2" in msg.replies[0].text

        # 4b. Channel-only gate: Didi joined the channel but NOT the
        # group, and she still gets in.
        didi = FakeUser(4, "Didi", "didi")
        fake_bot.members[(CHANNEL, 4)] = "member"
        assert (await tap(didi)) == ("You are in. Good luck.", False)
        assert await store.entry_count(active["id"]) == 3

        # 5. Time ends: run the end job. A winner is picked, announced
        # in public, the post is edited, the winners list records it.
        end_job = [j for j in ctx.job_queue.jobs
                   if j.name == f"end-{active['id']}"][0]
        ctx.job = end_job
        await botmod.end_giveaway_job(ctx)
        assert await store.get_active() is None
        assert len(fake_bot.sent) == 2  # giveaway post + announcement
        announcement = fake_bot.sent[1][1]
        assert "WINNER" in announcement
        assert "5000 naira airtime" in announcement
        # Exactly one of the three entrants is the winner.
        names = [n for n in ("Ada", "Chidi", "Didi")
                 if n in announcement]
        assert len(names) == 1
        winner_name = names[0]
        assert winner_name in announcement
        # The giveaway post was edited to ENDED with no Enter button.
        end_edits = [e for e in fake_bot.edits if e[1] == posted_id]
        assert end_edits and "GIVEAWAY ENDED" in end_edits[-1][2]
        assert end_edits[-1][3].get("reply_markup") is None
        winners = await store.list_winners()
        assert len(winners) == 1
        assert winners[0]["winner_name"] == winner_name
        assert winners[0]["prize"] == "5000 naira airtime"

        # 6. /winners shows it to Sadiq, not to strangers.
        u, msg = _update_msg("/winners", sadiq, group)
        await botmod.winners_cmd(u, ctx)
        assert winner_name in msg.replies[0].text
        u, msg = _update_msg("/winners", stranger, group)
        await botmod.winners_cmd(u, ctx)
        assert "Only Sadiq" in msg.replies[0].text

        # 7. Entering after the end is refused.
        assert (await tap(ada))[0] == "This giveaway has ended."

        # 8. /time with no active giveaway.
        u, msg = _update_msg("/time", ada, group)
        await botmod.time_cmd(u, ctx)
        assert "No active giveaway" in msg.replies[0].text

    _run(scenario())


def test_cancel_and_bad_duration():
    async def scenario():
        store = MemoryStore()
        fake_bot = FakeBot()
        ctx = FakeContext(fake_bot, store)
        sadiq = FakeUser(SADIQ_ID, "Sadiq", "SiDUpdatE_TG")
        group = FakeChat(GROUP_ID)

        u, msg = _update_msg("/giveaway", sadiq, group)
        await botmod.giveaway_start(u, ctx)
        u, msg = _update_msg("Data bundle", sadiq, group)
        await botmod.giveaway_prize(u, ctx)
        # Bad duration -> asked again, stays in DURATION.
        u, msg = _update_msg("next week maybe", sadiq, group)
        assert await botmod.giveaway_duration(u, ctx) == botmod.DURATION
        assert "did not understand" in msg.replies[0].text
        # Good duration, then cancel at the confirm screen.
        u, msg = _update_msg("1 day", sadiq, group)
        assert await botmod.giveaway_duration(u, ctx) == botmod.CONFIRM
        u, q = _update_cb("create:no", sadiq, msg.replies[0])
        assert await botmod.giveaway_confirm(u, ctx) == botmod.ConversationHandler.END
        assert await store.get_active() is None
        assert fake_bot.sent == []  # nothing posted

        # Create again, then /cancel the running giveaway.
        u, msg = _update_msg("/giveaway", sadiq, group)
        await botmod.giveaway_start(u, ctx)
        u, msg = _update_msg("Data bundle", sadiq, group)
        await botmod.giveaway_prize(u, ctx)
        u, msg = _update_msg("1 day", sadiq, group)
        await botmod.giveaway_duration(u, ctx)
        u, q = _update_cb("create:yes", sadiq, msg.replies[0])
        await botmod.giveaway_confirm(u, ctx)
        active = await store.get_active()
        assert active is not None
        u, msg = _update_msg("/cancel", sadiq, group)
        await botmod.cancel_cmd(u, ctx)
        assert await store.get_active() is None
        assert "cancelled" in msg.replies[0].text.lower()
        assert await store.list_winners() == []  # no winner on cancel

    _run(scenario())


def test_start_help_menu():
    """ /start and /help carry the Group Help-style button menu. """
    async def scenario():
        store = MemoryStore()
        fake_bot = FakeBot()
        ctx = FakeContext(fake_bot, store)
        user = FakeUser(1, "Ada", "ada")
        dm = FakeChat(1, chat_type="private", title=None)

        u, msg = _update_msg("/start", user, dm)
        await botmod.start(u, ctx)
        kb = msg.replies[0].reply_markup
        rows = [[b.text for b in row] for row in kb.inline_keyboard]
        assert rows == [["Giveaway", "Join Channel"],
                        ["Winners", "How it works"]]
        # No emojis on any button (Sadiq's rule for this bot).
        assert all(ord(c) < 128 for row in rows for t in row for c in t)
        # URL button goes to the channel; the rest are callbacks.
        flat = [b for row in kb.inline_keyboard for b in row]
        assert flat[0].callback_data == "menu:giveaway"
        assert flat[1].url == "https://t.me/SiDUpdatE"
        assert flat[2].callback_data == "menu:winners"
        assert flat[3].callback_data == "menu:how"

        # /help shows the same menu.
        u, msg = _update_msg("/help", user, dm)
        await botmod.help_cmd(u, ctx)
        assert msg.replies[0].reply_markup is not None

    _run(scenario())


def test_menu_buttons():
    """Menu taps: How it works, Winners."""
    async def scenario():
        store = MemoryStore()
        fake_bot = FakeBot()
        ctx = FakeContext(fake_bot, store)
        ada = FakeUser(1, "Ada", "ada")
        sadiq = FakeUser(SADIQ_ID, "Sadiq", "SiDUpdatE_TG")
        dm = FakeChat(1, chat_type="private", title=None)

        # /start in DM, then "How it works" swaps the text, menu stays.
        u, msg = _update_msg("/start", ada, dm)
        await botmod.start(u, ctx)
        start_msg = msg.replies[0]
        u, q = _update_cb("menu:how", ada, start_msg)
        await botmod.menu_callback(u, ctx)
        assert "commands" in start_msg.text.lower()
        assert start_msg.reply_markup is not None

        # "Winners" as a stranger: alert, no edit.
        u, q = _update_cb("menu:winners", ada, start_msg)
        await botmod.menu_callback(u, ctx)
        assert q.answers[-1] == ("Only Sadiq can see the winners list.",
                                  True)

        # "Winners" as Sadiq: list shown, menu stays.
        u, q = _update_cb("menu:winners", sadiq, start_msg)
        await botmod.menu_callback(u, ctx)
        assert "winner" in start_msg.text.lower()
        assert start_msg.reply_markup is not None

        # "Giveaway" with nothing running: says so, menu stays.
        u, q = _update_cb("menu:giveaway", ada, start_msg)
        await botmod.menu_callback(u, ctx)
        assert "no active giveaway" in start_msg.text.lower()
        assert start_msg.reply_markup is not None

        # "Giveaway" with one running: shows it with an Enter button.
        group = FakeChat(GROUP_ID)
        giveaway = {"id": "g1", "prize": "Test prize",
                    "chat_id": GROUP_ID, "message_id": 5,
                    "created_at": 1000, "ends_at": 9999999999,
                    "status": "active"}
        await store.set_active(giveaway)
        u, q = _update_cb("menu:giveaway", ada, start_msg)
        await botmod.menu_callback(u, ctx)
        assert "Test prize" in start_msg.text
        enter_kb = start_msg.reply_markup
        enter_btn = enter_kb.inline_keyboard[0][0]
        assert enter_btn.text == "Enter giveaway"
        assert enter_btn.callback_data == "enter:g1"

        # Entering from that view without joining the channel is
        # refused: the channel gate holds.
        u, q = _update_cb("enter:g1", ada, start_msg)
        await botmod.enter_callback(u, ctx)
        text, alert = q.answers[-1]
        assert text.startswith("Join @SiDUpdatE first")
        assert alert is True
        assert await store.entry_count("g1") == 0

    _run(scenario())


def test_membership_gate_needs_admin():
    """When the bot is not admin of the channel yet, entry fails with
    a clear message instead of silently letting people in."""
    async def scenario():
        store = MemoryStore()
        fake_bot = FakeBot()
        ctx = FakeContext(fake_bot, store)
        # get_chat_member raises Forbidden when the bot is not admin.
        from telegram.error import Forbidden
        orig = fake_bot.get_chat_member

        async def failing(chat_id, user_id):
            raise Forbidden("bot is not a member of the channel")
        fake_bot.get_chat_member = failing

        sadiq = FakeUser(SADIQ_ID, "Sadiq", "SiDUpdatE_TG")
        group = FakeChat(GROUP_ID)
        giveaway = {"id": "g1", "prize": "Test", "chat_id": GROUP_ID,
                    "message_id": 5, "created_at": 1000,
                    "ends_at": 9999999999, "status": "active"}
        await store.set_active(giveaway)
        u, q = _update_cb("enter:g1", FakeUser(1, "Ada", "ada"),
                          FakeMessage("x", group, None))
        await botmod.enter_callback(u, ctx)
        text, alert = q.answers[-1]
        assert "add the bot as admin" in text
        assert alert is True
        assert await store.entry_count("g1") == 0

    _run(scenario())
