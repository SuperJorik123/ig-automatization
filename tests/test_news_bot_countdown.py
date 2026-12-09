"""Offline tests for the publish countdown.

The 🚀 tap turns the picker into a `_PUBLISH_GRACE_S` countdown whose only
button is ✕ Cancel; nothing publishes until it runs out. Nothing here touches
Telegram — `_do_publish` is stubbed and the delays shrunk to milliseconds.
"""

import asyncio

import pytest

from shared import config


# Same import dance as test_news_bot_caption.py: news_bot exits at import
# without these, and no other test may see the stand-ins.
_STUBS = {
    "NEWS_BOT_TOKEN": "test:token",
    "TELEGRAM_CHAT_ID": "-100123",
    "TG_DESTINATIONS": [{"chat_id": "@somewhere", "lang": ""}],
}
_saved = {k: getattr(config, k) for k in _STUBS}
for _k, _v in _STUBS.items():
    if not getattr(config, _k):
        setattr(config, _k, _v)
from modules.telegram import news_bot  # noqa: E402
for _k, _v in _saved.items():
    setattr(config, _k, _v)


class _Msg:
    message_id = 4242

    def __init__(self):
        self.edits = []

    async def edit_text(self, text, reply_markup=None):
        self.edits.append(text)


@pytest.fixture
def published(monkeypatch):
    calls = []

    async def fake_publish(message, bot, state):
        calls.append(state)
        news_bot._pending.pop(message.message_id, None)

    monkeypatch.setattr(news_bot, "_do_publish", fake_publish)
    monkeypatch.setattr(news_bot, "_PUBLISH_GRACE_S", 0.04)
    monkeypatch.setattr(news_bot, "_COUNTDOWN_TICK_S", 0.02)
    yield calls
    news_bot._pending.pop(_Msg.message_id, None)


def _state(sel=frozenset({0})):
    state = {"mode": "publish", "sel_platforms": set(sel), "files": [],
             "platforms": [{"label": "TG"}, {"label": "X"}]}
    news_bot._pending[_Msg.message_id] = state
    return state


def test_publish_waits_out_the_countdown_then_ships(published):
    msg = _Msg()

    async def go():
        state = _state(sel={0, 1})
        news_bot._start_countdown(None, state, msg)  # the 🚀 tap
        await asyncio.sleep(0.01)
        assert published == [] and state["mode"] == "countdown"
        await asyncio.sleep(0.1)
    asyncio.run(go())
    assert len(published) == 1
    assert "TG · X" in msg.edits[0] and "Cancel" in msg.edits[0]
    assert len(msg.edits) >= 2  # the timer was redrawn


def test_cancel_during_the_countdown_publishes_nothing(published):
    async def go():
        state = _state()
        news_bot._start_countdown(None, state, _Msg())
        await asyncio.sleep(0.01)
        news_bot._pending.pop(_Msg.message_id)
        news_bot._cleanup(state)  # the ✕ Cancel path
        await asyncio.sleep(0.1)
    asyncio.run(go())
    assert published == []


def test_the_countdown_has_only_a_cancel_button():
    from modules.telegram import branded
    rows = branded.countdown_keyboard().inline_keyboard
    assert [[b.callback_data for b in r] for r in rows] == [["b:cancel"]]


# --- the idle auto-publish (brought back 2026-12-08) ------------------------ #


@pytest.fixture
def idle(published, monkeypatch):
    monkeypatch.setattr(news_bot, "_AUTO_PUBLISH_S", 0.05)
    return published


def _open_picker(sel=frozenset({0})):
    state = _state(sel)
    news_bot._arm_auto_publish(None, state, _Msg())
    return state


def test_an_untouched_picker_publishes_itself(idle):
    async def go():
        state = _open_picker()
        for _ in range(400):          # up to 20 s — a loaded machine is slow
            if idle:
                break
            await asyncio.sleep(0.05)
        return state
    state = asyncio.run(go())
    assert idle == [state] and state["auto_published"]
    assert state["publisher"]["name"] == "auto-publish"


def test_a_tap_restarts_the_clock(idle):
    async def go():
        state = _open_picker()
        await asyncio.sleep(0.03)
        news_bot._arm_auto_publish(None, state, _Msg())  # what a tap does
        await asyncio.sleep(0.03)
        assert state["mode"] == "publish"  # 0.06 s since open, 0.03 since the tap
        await asyncio.sleep(0.3)
    asyncio.run(go())
    assert len(idle) == 1


def test_cancel_stops_the_clock(idle):
    async def go():
        state = _open_picker()
        news_bot._pending.pop(_Msg.message_id)
        news_bot._cleanup(state)  # the ✕ Cancel path
        await asyncio.sleep(0.2)
    asyncio.run(go())
    assert idle == []


def test_nothing_ticked_publishes_nothing(idle):
    async def go():
        _open_picker(sel=frozenset())
        await asyncio.sleep(0.2)
    asyncio.run(go())
    assert idle == []


def test_a_picker_that_moved_on_is_left_alone(idle):
    async def go():
        state = _open_picker()
        state["mode"] = "schedule"   # the time picker is open
        await asyncio.sleep(0.2)
    asyncio.run(go())
    assert idle == []


def test_zero_turns_the_idle_clock_off(published, monkeypatch):
    monkeypatch.setattr(news_bot, "_AUTO_PUBLISH_S", 0)

    async def go():
        _open_picker()
        await asyncio.sleep(0.15)
    asyncio.run(go())
    assert published == []
    assert "⏱" not in news_bot._publish_prompt_text({"platforms": []})


def test_the_picker_says_it_will_publish_by_itself(monkeypatch):
    monkeypatch.setattr(news_bot, "_AUTO_PUBLISH_S", 300)
    assert "5 min" in news_bot._publish_prompt_text({"platforms": []})
