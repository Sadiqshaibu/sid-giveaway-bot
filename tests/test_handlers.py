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


def _update_member(chat, status):
    """Fake my_chat_member update: the bot joins/leaves a group."""
    u = Mock()
    m = Mock()
    m.chat = chat
    m.new_chat_member = Mock()
    m.new_chat_member.status = status
    u.my_chat_member = m
    u.effective_chat = chat
    return u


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

        # 1b. Creation never happens inside the group.
        u, msg = _update_msg("/giveaway", sadiq, group)
        assert await botmod.giveaway_start(u, ctx) == botmod.ConversationHandler.END
        assert "from my DM" in msg.replies[0].text

        # 1c. Sadiq creates from the DM — but the bot knows no group
        # yet, so the flow stops after the slots step.
        dm = FakeChat(SADIQ_ID, chat_type="private", title=None)
        u, msg = _update_msg("/giveaway", sadiq, dm)
        assert await botmod.giveaway_start(u, ctx) == botmod.PRIZE
        assert "prize" in msg.replies[0].text.lower()
        u, msg = _update_msg("5000 naira airtime", sadiq, dm)
        assert await botmod.giveaway_prize(u, ctx) == botmod.DURATION
        u, msg = _update_msg("2 minutes", sadiq, dm)
        assert await botmod.giveaway_duration(u, ctx) == botmod.SLOTS
        assert "slots" in msg.replies[0].text.lower()
        u, msg = _update_msg("unlimited", sadiq, dm)
        assert await botmod.giveaway_slots(u, ctx) == botmod.ConversationHandler.END
        assert "Add me to your group first" in msg.replies[0].text
        assert await store.get_active() is None

        # 1d. The bot is added to the group: it remembers where to post.
        u = _update_member(group, "member")
        await botmod.track_group(u, ctx)
        assert await store.list_groups() == [
            {"id": GROUP_ID, "title": "SID-UPDATE"}]

        # 2. Sadiq creates one from the DM: /giveaway -> prize ->
        # duration -> slots -> confirm (one known group, so no picker).
        u, msg = _update_msg("/giveaway", sadiq, dm)
        assert await botmod.giveaway_start(u, ctx) == botmod.PRIZE
        assert "prize" in msg.replies[0].text.lower()

        u, msg = _update_msg("5000 naira airtime", sadiq, dm)
        assert await botmod.giveaway_prize(u, ctx) == botmod.DURATION

        u, msg = _update_msg("2 minutes", sadiq, dm)
        assert await botmod.giveaway_duration(u, ctx) == botmod.SLOTS
        u, msg = _update_msg("unlimited", sadiq, dm)
        assert await botmod.giveaway_slots(u, ctx) == botmod.CONFIRM
        confirm_msg = msg.replies[0]
        assert "5000 naira airtime" in confirm_msg.text
        assert "SID-UPDATE" in confirm_msg.text
        assert "Slots: Unlimited" in confirm_msg.text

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
        dm = FakeChat(SADIQ_ID, chat_type="private", title=None)
        # The bot knows the group (added earlier).
        await botmod.track_group(_update_member(group, "member"), ctx)

        u, msg = _update_msg("/giveaway", sadiq, dm)
        await botmod.giveaway_start(u, ctx)
        u, msg = _update_msg("Data bundle", sadiq, dm)
        await botmod.giveaway_prize(u, ctx)
        # Bad duration -> asked again, stays in DURATION.
        u, msg = _update_msg("next week maybe", sadiq, dm)
        assert await botmod.giveaway_duration(u, ctx) == botmod.DURATION
        assert "did not understand" in msg.replies[0].text
        # Good duration, then a bad slot count -> stays in SLOTS.
        u, msg = _update_msg("1 day", sadiq, dm)
        assert await botmod.giveaway_duration(u, ctx) == botmod.SLOTS
        u, msg = _update_msg("a lot", sadiq, dm)
        assert await botmod.giveaway_slots(u, ctx) == botmod.SLOTS
        assert "did not understand" in msg.replies[0].text
        # Good slot count, then cancel at the confirm screen.
        u, msg = _update_msg("50", sadiq, dm)
        assert await botmod.giveaway_slots(u, ctx) == botmod.CONFIRM
        assert "Slots: 50" in msg.replies[0].text
        u, q = _update_cb("create:no", sadiq, msg.replies[0])
        assert await botmod.giveaway_confirm(u, ctx) == botmod.ConversationHandler.END
        assert await store.get_active() is None
        assert fake_bot.sent == []  # nothing posted

        # Create again, then /cancel the running giveaway from the DM.
        u, msg = _update_msg("/giveaway", sadiq, dm)
        await botmod.giveaway_start(u, ctx)
        u, msg = _update_msg("Data bundle", sadiq, dm)
        await botmod.giveaway_prize(u, ctx)
        u, msg = _update_msg("1 day", sadiq, dm)
        await botmod.giveaway_duration(u, ctx)
        u, msg = _update_msg("unlimited", sadiq, dm)
        await botmod.giveaway_slots(u, ctx)
        u, q = _update_cb("create:yes", sadiq, msg.replies[0])
        await botmod.giveaway_confirm(u, ctx)
        active = await store.get_active()
        assert active is not None
        u, msg = _update_msg("/cancel", sadiq, dm)
        await botmod.cancel_cmd(u, ctx)
        assert await store.get_active() is None
        assert "cancelled" in msg.replies[0].text.lower()
        assert await store.list_winners() == []  # no winner on cancel

    _run(scenario())


def test_start_help_menu():
    """ /start and /help carry the button menu — with the Create
    Giveaway row only for Sadiq in a DM, never for anyone else. """
    async def scenario():
        store = MemoryStore()
        fake_bot = FakeBot()
        ctx = FakeContext(fake_bot, store)
        ada = FakeUser(1, "Ada", "ada")
        sadiq = FakeUser(SADIQ_ID, "Sadiq", "SiDUpdatE_TG")
        dm = FakeChat(1, chat_type="private", title=None)
        sadiq_dm = FakeChat(SADIQ_ID, chat_type="private", title=None)
        group = FakeChat(GROUP_ID)

        def rows_of(kb):
            return [[b.text for b in row] for row in kb.inline_keyboard]

        # Sadiq in a DM sees the Create Giveaway row on top.
        u, msg = _update_msg("/start", sadiq, sadiq_dm)
        await botmod.start(u, ctx)
        assert rows_of(msg.replies[0].reply_markup) == [
            ["Create Giveaway"],
            ["Redeem code", "Giveaway"],
            ["Winners", "How it works", "Join Channel"]]

        # Anyone else in a DM does not.
        u, msg = _update_msg("/start", ada, dm)
        await botmod.start(u, ctx)
        kb = msg.replies[0].reply_markup
        rows = rows_of(kb)
        assert rows == [["Redeem code", "Giveaway"],
                        ["Winners", "How it works", "Join Channel"]]
        # No emojis on any button (Sadiq's rule for this bot).
        assert all(ord(c) < 128 for row in rows for t in row for c in t)
        # URL button goes to the channel; the rest are callbacks.
        flat = [b for row in kb.inline_keyboard for b in row]
        assert flat[0].callback_data == "menu:redeem"
        assert flat[1].callback_data == "menu:giveaway"
        assert flat[2].callback_data == "menu:winners"
        assert flat[3].callback_data == "menu:how"
        assert flat[4].url == "https://t.me/SiDUpdatE"

        # Sadiq in the group does not see it either.
        u, msg = _update_msg("/start", sadiq, group)
        await botmod.start(u, ctx)
        assert rows_of(msg.replies[0].reply_markup) == [
            ["Redeem code", "Giveaway"],
            ["Winners", "How it works", "Join Channel"]]

        # /help shows the same menu (with Create for Sadiq's DM).
        u, msg = _update_msg("/help", sadiq, sadiq_dm)
        await botmod.help_cmd(u, ctx)
        assert rows_of(msg.replies[0].reply_markup)[0] == [
            "Create Giveaway"]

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

        # "Create Giveaway" as a stranger: alert, nothing starts.
        sadiq_dm = FakeChat(SADIQ_ID, chat_type="private", title=None)
        u, q = _update_cb("menu:create", ada,
                          FakeMessage("x", sadiq_dm, None))
        assert await botmod.giveaway_start_cb(u, ctx) == \
            botmod.ConversationHandler.END
        assert q.answers[-1] == ("Only Sadiq can create a giveaway.", True)

        # "Create Giveaway" as Sadiq in the group: told to use the DM.
        u, q = _update_cb("menu:create", sadiq,
                          FakeMessage("x", group, None))
        assert await botmod.giveaway_start_cb(u, ctx) == \
            botmod.ConversationHandler.END
        assert q.answers[-1] == ("Create giveaways from my DM.", True)

    _run(scenario())


def test_dm_creation_group_picker():
    """DM creation with two known groups asks Sadiq to pick one;
    leaving a group forgets it."""
    async def scenario():
        store = MemoryStore()
        fake_bot = FakeBot()
        ctx = FakeContext(fake_bot, store)
        sadiq = FakeUser(SADIQ_ID, "Sadiq", "SiDUpdatE_TG")
        dm = FakeChat(SADIQ_ID, chat_type="private", title=None)
        group = FakeChat(GROUP_ID)
        other = FakeChat(-100987654321, "supergroup", "Test Group")

        # Bot joins two groups; both are remembered.
        await botmod.track_group(_update_member(group, "member"), ctx)
        await botmod.track_group(_update_member(other, "member"), ctx)
        assert [g["title"] for g in await store.list_groups()] == [
            "SID-UPDATE", "Test Group"]

        # DM creation: prize -> duration -> slots -> group picker.
        u, msg = _update_msg("/giveaway", sadiq, dm)
        assert await botmod.giveaway_start(u, ctx) == botmod.PRIZE
        u, msg = _update_msg("Test prize", sadiq, dm)
        assert await botmod.giveaway_prize(u, ctx) == botmod.DURATION
        u, msg = _update_msg("1 day", sadiq, dm)
        assert await botmod.giveaway_duration(u, ctx) == botmod.SLOTS
        u, msg = _update_msg("10", sadiq, dm)
        assert await botmod.giveaway_slots(u, ctx) == botmod.GROUP
        picker_msg = msg.replies[0]
        assert "Which group" in picker_msg.text
        pick_kb = picker_msg.reply_markup
        assert [[b.text for b in row] for row in pick_kb.inline_keyboard] == [
            ["SID-UPDATE"], ["Test Group"]]

        # Pick the Test Group: confirm screen names it and the slots.
        u, q = _update_cb(f"pickgroup:{other.id}", sadiq, picker_msg)
        assert await botmod.giveaway_group_pick(u, ctx) == botmod.CONFIRM
        assert "Test Group" in q.message.text
        assert "Test prize" in q.message.text
        assert "Slots: 10" in q.message.text

        # Confirm: the giveaway is posted in the picked group.
        u, q = _update_cb("create:yes", sadiq, q.message)
        assert await botmod.giveaway_confirm(u, ctx) == \
            botmod.ConversationHandler.END
        assert len(fake_bot.sent) == 1
        assert fake_bot.sent[0][0] == other.id
        active = await store.get_active()
        assert active["chat_title"] == "Test Group"

        # Bot leaves the Test Group: it is forgotten.
        await botmod.track_group(_update_member(other, "left"), ctx)
        assert [g["title"] for g in await store.list_groups()] == [
            "SID-UPDATE"]

    _run(scenario())


def test_slots_full_draws_immediately():
    """A slot-limited giveaway ends the moment the last slot is
    taken: the winner is picked and announced at once, instead of
    waiting for the timer. A full giveaway refuses new entries,
    and /time and the Giveaway button show the full message."""
    async def scenario():
        store = MemoryStore()
        fake_bot = FakeBot()
        ctx = FakeContext(fake_bot, store)
        sadiq = FakeUser(SADIQ_ID, "Sadiq", "SiDUpdatE_TG")
        group = FakeChat(GROUP_ID)
        dm = FakeChat(SADIQ_ID, chat_type="private", title=None)
        await botmod.track_group(_update_member(group, "member"), ctx)

        # Create a 2-slot giveaway.
        u, msg = _update_msg("/giveaway", sadiq, dm)
        await botmod.giveaway_start(u, ctx)
        u, msg = _update_msg("Test prize", sadiq, dm)
        await botmod.giveaway_prize(u, ctx)
        u, msg = _update_msg("1 day", sadiq, dm)
        await botmod.giveaway_duration(u, ctx)
        u, msg = _update_msg("2", sadiq, dm)
        assert await botmod.giveaway_slots(u, ctx) == botmod.CONFIRM
        assert "Slots: 2" in msg.replies[0].text
        u, q = _update_cb("create:yes", sadiq, msg.replies[0])
        await botmod.giveaway_confirm(u, ctx)
        active = await store.get_active()
        assert active is not None and active["max_slots"] == 2
        assert "Slots: 0/2" in fake_bot.sent[0][1]

        ada = FakeUser(1, "Ada", "ada")
        chidi = FakeUser(2, "Chidi", None)
        didi = FakeUser(4, "Didi", "didi")
        for uid in (1, 2, 4):
            fake_bot.members[(CHANNEL, uid)] = "member"

        async def tap(user):
            u2, q2 = _update_cb(f"enter:{active['id']}", user,
                                FakeMessage("x", group, None))
            await botmod.enter_callback(u2, ctx)
            return q2.answers[-1]

        # First entry: in, giveaway still running.
        assert (await tap(ada)) == ("You are in. Good luck.", False)
        assert await store.get_active() is not None
        assert await store.entry_count(active["id"]) == 1

        # Second entry fills the last slot: instant draw.
        assert (await tap(chidi)) == ("You are in. Good luck.", False)
        assert await store.get_active() is None
        assert len(fake_bot.sent) == 2  # giveaway post + announcement
        announcement = fake_bot.sent[1][1]
        assert "WINNER" in announcement
        names = [n for n in ("Ada", "Chidi") if n in announcement]
        assert len(names) == 1
        winners = await store.list_winners()
        assert len(winners) == 1
        assert winners[0]["winner_name"] == names[0]
        assert winners[0]["prize"] == "Test prize"
        # The post was edited to ENDED with no Enter button.
        end_edits = [e for e in fake_bot.edits
                     if e[1] == active["message_id"]]
        assert end_edits and "GIVEAWAY ENDED" in end_edits[-1][2]

        # Entering after the draw is refused.
        assert (await tap(didi))[0] == "This giveaway has ended."

        # Full-refusal branch: a giveaway that is already full (set
        # up by hand, so no draw has run) refuses new entries.
        full_giveaway = {"id": "g9", "prize": "Full prize",
                         "chat_id": GROUP_ID, "message_id": 5,
                         "created_at": 1000, "ends_at": 9999999999,
                         "max_slots": 1, "status": "active"}
        await store.set_active(full_giveaway)
        await store.add_entry("g9", {"user_id": 1, "first_name": "Ada",
                                     "username": "ada", "entered_at": 1})
        u2, q2 = _update_cb("enter:g9", chidi,
                            FakeMessage("x", group, None))
        await botmod.enter_callback(u2, ctx)
        text, alert = q2.answers[-1]
        assert text.startswith("Giveaway full")
        assert "All slots are gone" in text
        assert alert is True
        assert await store.entry_count("g9") == 1

        # The Giveaway button and /time show the full message.
        u, msg = _update_msg("/start", ada,
                             FakeChat(1, chat_type="private", title=None))
        await botmod.start(u, ctx)
        start_msg = msg.replies[0]
        u, q = _update_cb("menu:giveaway", ada, start_msg)
        await botmod.menu_callback(u, ctx)
        assert "GIVEAWAY FULL" in start_msg.text
        assert "All slots are gone" in start_msg.text
        u, msg = _update_msg("/time", ada, group)
        await botmod.time_cmd(u, ctx)
        assert "GIVEAWAY FULL" in msg.replies[0].text

    _run(scenario())


def test_redeem_flow():
    """Redeem codes: /code guards, the Redeem code button, valid /
    invalid / used / non-member / already-entered / not-running
    codes, and Cancel."""
    import re

    async def scenario():
        store = MemoryStore()
        fake_bot = FakeBot()
        ctx = FakeContext(fake_bot, store)
        sadiq = FakeUser(SADIQ_ID, "Sadiq", "SiDUpdatE_TG")
        stranger = FakeUser(999, "Stranger")
        group = FakeChat(GROUP_ID)
        dm = FakeChat(SADIQ_ID, chat_type="private", title=None)
        ada_dm = FakeChat(1, chat_type="private", title=None)
        await botmod.track_group(_update_member(group, "member"), ctx)

        # /code guards: stranger, group chat, no active giveaway.
        u, msg = _update_msg("/code", stranger, dm)
        await botmod.code_cmd(u, ctx)
        assert "Only Sadiq" in msg.replies[0].text
        u, msg = _update_msg("/code", sadiq, group)
        await botmod.code_cmd(u, ctx)
        assert "from my DM" in msg.replies[0].text
        u, msg = _update_msg("/code", sadiq, dm)
        await botmod.code_cmd(u, ctx)
        assert "No active giveaway" in msg.replies[0].text

        # Create an unlimited giveaway.
        u, msg = _update_msg("/giveaway", sadiq, dm)
        await botmod.giveaway_start(u, ctx)
        u, msg = _update_msg("Test prize", sadiq, dm)
        await botmod.giveaway_prize(u, ctx)
        u, msg = _update_msg("1 day", sadiq, dm)
        await botmod.giveaway_duration(u, ctx)
        u, msg = _update_msg("unlimited", sadiq, dm)
        await botmod.giveaway_slots(u, ctx)
        u, q = _update_cb("create:yes", sadiq, msg.replies[0])
        await botmod.giveaway_confirm(u, ctx)
        active = await store.get_active()
        assert active is not None

        # Sadiq makes a code: SID-XXXX-XXXX, one use only.
        u, msg = _update_msg("/code", sadiq, dm)
        await botmod.code_cmd(u, ctx)
        reply = msg.replies[0].text
        assert "Test prize" in reply
        assert "one use only" in reply
        code = re.search(r"SID-[A-Z0-9]{4}-[A-Z0-9]{4}", reply).group(0)

        ada = FakeUser(1, "Ada", "ada")
        fake_bot.members[(CHANNEL, 1)] = "member"

        # Ada taps Redeem code: asked for the code, Cancel shown.
        u, msg = _update_msg("/start", ada, ada_dm)
        await botmod.start(u, ctx)
        start_msg = msg.replies[0]
        u, q = _update_cb("menu:redeem", ada, start_msg)
        assert await botmod.redeem_start(u, ctx) == botmod.REDEEM_CODE
        assert "Send your code below" in start_msg.text
        cancel_btn = start_msg.reply_markup.inline_keyboard[0][0]
        assert cancel_btn.text == "Cancel"
        assert cancel_btn.callback_data == "redeem:cancel"

        # Invalid code: refused, stays in the redeem state.
        u, msg = _update_msg("BOGUS", ada, ada_dm)
        assert await botmod.redeem_code_msg(u, ctx) == botmod.REDEEM_CODE
        assert "not valid" in msg.replies[0].text
        assert await store.entry_count(active["id"]) == 0

        # Valid code: in, code spent, entry recorded.
        u, msg = _update_msg(code, ada, ada_dm)
        assert await botmod.redeem_code_msg(u, ctx) == \
            botmod.ConversationHandler.END
        assert "Code accepted" in msg.replies[0].text
        assert await store.entry_count(active["id"]) == 1

        # Same code again: already used.
        u, msg = _update_msg(code, ada, ada_dm)
        await botmod.redeem_code_msg(u, ctx)
        assert "already been used" in msg.replies[0].text
        assert await store.entry_count(active["id"]) == 1

        # Non-member: refused, code NOT spent; after joining, the
        # same code works.
        u, msg = _update_msg("/code", sadiq, dm)
        await botmod.code_cmd(u, ctx)
        code2 = re.search(r"SID-[A-Z0-9]{4}-[A-Z0-9]{4}",
                          msg.replies[0].text).group(0)
        chidi = FakeUser(2, "Chidi", None)
        chidi_dm = FakeChat(2, chat_type="private", title=None)
        u, msg = _update_msg(code2, chidi, chidi_dm)
        assert await botmod.redeem_code_msg(u, ctx) == botmod.REDEEM_CODE
        assert "Join @SiDUpdatE first" in msg.replies[0].text
        assert await store.entry_count(active["id"]) == 1
        fake_bot.members[(CHANNEL, 2)] = "member"
        u, msg = _update_msg(code2, chidi, chidi_dm)
        await botmod.redeem_code_msg(u, ctx)
        assert "Code accepted" in msg.replies[0].text
        assert await store.entry_count(active["id"]) == 2

        # Already entered: refused, code NOT spent — Bob can use it.
        u, msg = _update_msg("/code", sadiq, dm)
        await botmod.code_cmd(u, ctx)
        code3 = re.search(r"SID-[A-Z0-9]{4}-[A-Z0-9]{4}",
                          msg.replies[0].text).group(0)
        u, msg = _update_msg(code3, ada, ada_dm)
        await botmod.redeem_code_msg(u, ctx)
        assert "already entered" in msg.replies[0].text
        assert await store.entry_count(active["id"]) == 2
        bob = FakeUser(5, "Bob", "bob")
        fake_bot.members[(CHANNEL, 5)] = "member"
        u, msg = _update_msg(code3, bob,
                             FakeChat(5, chat_type="private", title=None))
        await botmod.redeem_code_msg(u, ctx)
        assert "Code accepted" in msg.replies[0].text
        assert await store.entry_count(active["id"]) == 3

        # Code for a giveaway that is not running.
        await store.create_code("SID-ZZZZ-9999", "g-other")
        u, msg = _update_msg("SID-ZZZZ-9999", bob,
                             FakeChat(5, chat_type="private", title=None))
        await botmod.redeem_code_msg(u, ctx)
        assert "not running" in msg.replies[0].text

        # Cancel button: back to the menu. /cancel: same, by text.
        u, q = _update_cb("menu:redeem", ada, start_msg)
        await botmod.redeem_start(u, ctx)
        u, q = _update_cb("redeem:cancel", ada, start_msg)
        assert await botmod.redeem_cancel(u, ctx) == \
            botmod.ConversationHandler.END
        assert "Redeem a code or grab a slot" in start_msg.text
        u, q = _update_cb("menu:redeem", ada, start_msg)
        await botmod.redeem_start(u, ctx)
        u, msg = _update_msg("/cancel", ada, ada_dm)
        assert await botmod.redeem_cancel_text(u, ctx) == \
            botmod.ConversationHandler.END
        assert "cancelled" in msg.replies[0].text.lower()

    _run(scenario())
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
