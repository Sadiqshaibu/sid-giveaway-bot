"""Unit tests for the pure giveaway logic (giveaway.py)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import giveaway as gw


def test_parse_duration():
    assert gw.parse_duration("30m") == 1800
    assert gw.parse_duration("30 minutes") == 1800
    assert gw.parse_duration("30 min") == 1800
    assert gw.parse_duration("2h") == 7200
    assert gw.parse_duration("2 hours") == 7200
    assert gw.parse_duration("3d") == 3 * 86400
    assert gw.parse_duration("3 days") == 3 * 86400
    assert gw.parse_duration("1w") == 604800
    assert gw.parse_duration("1 week") == 604800
    assert gw.parse_duration("90") == 90 * 60  # bare number = minutes
    assert gw.parse_duration("2.5h") == 9000
    assert gw.parse_duration("tomorrow") is None
    assert gw.parse_duration("0 minutes") is None  # below minimum
    assert gw.parse_duration("31 days") is None    # above maximum
    assert gw.parse_duration("5 lightyears") is None
    assert gw.parse_duration("") is None


def test_format_remaining():
    assert gw.format_remaining(0) == "less than a minute"
    assert gw.format_remaining(30) == "less than a minute"
    assert gw.format_remaining(60) == "1 minute"
    assert gw.format_remaining(45 * 60) == "45 minutes"
    assert gw.format_remaining(90 * 60) == "1 hour 30 minutes"
    assert gw.format_remaining(2 * 86400 + 3 * 3600) == "2 days 3 hours"
    assert gw.format_remaining(86400) == "1 day"


def test_format_end_time():
    # 2026-12-22 20:00 WAT = 19:00 UTC.
    import datetime
    epoch = int(datetime.datetime(2026, 12, 22, 19, 0,
                                  tzinfo=datetime.timezone.utc).timestamp())
    assert gw.format_end_time(epoch) == "22 Dec 2026, 20:00 WAT"


def test_pick_winner():
    assert gw.pick_winner([]) is None
    one = [{"user_id": 1, "first_name": "A"}]
    assert gw.pick_winner(one) == one[0]
    many = [{"user_id": i, "first_name": f"U{i}"} for i in range(10)]
    seen = {gw.pick_winner(many)["user_id"] for _ in range(200)}
    assert len(seen) > 1  # random, not always the same person


def test_messages_have_no_emoji():
    """Sadiq's rule: no emojis anywhere in the bot's messages."""
    import re
    emoji_re = re.compile(
        "[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF"
        "\uFE0F\u200D\u2190-\u21FF\u2300-\u23FF]")
    g = {"prize": "5000 naira airtime", "ends_at": 1796000000}
    winner = {"user_id": 1, "first_name": "Ada", "username": "ada"}
    texts = [
        gw.giveaway_text(g, 3, 7200),
        gw.ended_text(g, winner, 3),
        gw.ended_text(g, None, 0),
        gw.announcement_text(g, winner, 3),
        gw.announcement_text(g, None, 0),
        gw.cancelled_text(g, 3),
        gw.winners_text([{"prize": "5000 naira airtime",
                          "winner_name": "Ada", "winner_username": "ada",
                          "ended_at": 1796000000}]),
        gw.winners_text([]),
    ]
    for t in texts:
        assert not emoji_re.search(t), f"emoji found in: {t!r}"


def test_message_content():
    g = {"prize": "5000 naira airtime", "ends_at": 1796000000}
    text = gw.giveaway_text(g, 3, 7200)
    assert "5000 naira airtime" in text
    assert "Entries: 3" in text
    assert "@SiDUpdatE" in text
    assert "2 hours" in text
    # HTML escaping: a prize with markup cannot break the announcement.
    tricky = {"prize": "5k <airtime> & data", "ends_at": 1796000000}
    ann = gw.announcement_text(
        tricky, {"user_id": 1, "first_name": "Ada <boss>",
                 "username": "ada"}, 1)
    assert "<airtime>" not in ann
    assert "&lt;airtime&gt;" in ann
    assert "Ada &lt;boss&gt;" in ann


def test_source_files_have_no_emoji():
    """No emoji characters in bot.py or giveaway.py source either."""
    import re
    emoji_re = re.compile(
        "[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF"
        "\uFE0F\u200D\u2190-\u21FF\u2300-\u23FF]")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for name in ("bot.py", "giveaway.py", "store.py"):
        src = open(os.path.join(root, name), encoding="utf-8").read()
        assert not emoji_re.search(src), f"emoji found in {name}"
