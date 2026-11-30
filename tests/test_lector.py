"""Lektor, muzyka w tle i wyciszanie telewizora, gdy ktoś mówi do telefonu."""
from __future__ import annotations

import asyncio

from aiohttp.test_utils import TestClient, TestServer

from server.app import Links, build_app
from server.games.millionaires import LADDER, money
from server.lector import Lector
from server.session import MIC_HOLD_SECONDS

from .conftest import Table
from .test_games import advance_until, seat_player


class FakeVoice:
    """Syntezator w pamięci: liczy wywołania i może udawać brak internetu."""

    def __init__(self, fail: bool = False):
        self.calls: list[str] = []
        self.fail = fail

    async def __call__(self, text: str, voice: str) -> bytes:
        self.calls.append(text)
        if self.fail:
            raise OSError("brak internetu")
        return b"ID3" + text.encode("utf-8")


# --- Lektor na serwerze ----------------------------------------------------


def test_lector_without_synthesizer_leaves_reading_to_the_browser():
    item = Lector().item("Jak   nazywa się\nstolica Polski?")
    assert item["src"] is None
    assert item["text"] == "Jak nazywa się stolica Polski?"
    assert item["id"] == Lector().item("Jak nazywa się stolica Polski?")["id"]


def test_lector_synthesizes_once_and_serves_from_cache(tmp_path):
    voice = FakeVoice()
    lector = Lector(tmp_path, voice)
    item = lector.item("Kto napisał „Pana Tadeusza”?")
    assert item["src"] == f"/media/tts/{item['id']}"

    async def run():
        first = await lector.path(item["id"])
        second = await lector.path(item["id"])
        return first, second

    first, second = asyncio.run(run())
    assert first == second and first.read_bytes().startswith(b"ID3")
    assert voice.calls == ["Kto napisał „Pana Tadeusza”?"]
    # Nagranie zostaje na dysku: nowy serwer go nie syntezuje ponownie.
    again = Lector(tmp_path, FakeVoice(fail=True))
    assert again.item("Kto napisał „Pana Tadeusza”?")["src"] == item["src"]


def test_lector_only_reads_texts_it_handed_out(tmp_path):
    voice = FakeVoice()
    lector = Lector(tmp_path, voice)
    unknown = lector.key("dowolny tekst z zewnątrz")
    assert asyncio.run(lector.path(unknown)) is None
    assert asyncio.run(lector.path("../../server/cli.py")) is None
    assert voice.calls == []


def test_failed_synthesis_falls_back_to_browser_voice_for_a_while(tmp_path):
    voice = FakeVoice(fail=True)
    lector = Lector(tmp_path, voice)
    item = lector.item("Ile nóg ma pająk?")
    assert asyncio.run(lector.path(item["id"])) is None
    assert not lector.available
    assert lector.item("Ile skrzydeł ma mucha?")["src"] is None
    assert len(voice.calls) == 1


def test_recording_is_served_over_http(tmp_path):
    lector = Lector(tmp_path, FakeVoice())
    item = lector.item("Stolica Francji?")

    async def run():
        client = TestClient(TestServer(build_app(None, None, Links(), lector)))
        await client.start_server()
        try:
            ok = await client.get(item["src"])
            body = await ok.read()
            missing = await client.get(f"/media/tts/{lector.key('inny tekst')}")
            return ok.status, ok.headers["Content-Type"], body, missing.status
        finally:
            await client.close()

    status, content_type, body, missing = asyncio.run(run())
    assert status == 200 and content_type == "audio/mpeg" and body.startswith(b"ID3")
    assert missing == 404


# --- Co czyta lektor w grach -----------------------------------------------


def test_one_of_ten_reads_the_question_but_not_the_answer():
    table = Table()
    table.add_players(2)
    table.start("one_of_ten")
    game = table.session.game
    advance_until(table, lambda: game.screen == "ask")
    table.session.flush()
    say = table.tv.state["say"]
    assert say["text"] == game.q.text and game.q.answer not in say["text"]
    first_id = say["id"]
    table.act(game.answerer, "say", game.q.answer)
    table.session.flush()
    assert table.tv.state["say"] is None
    advance_until(table, lambda: game.screen == "ask")
    table.session.flush()
    assert table.tv.state["say"]["id"] != first_id


def test_familiada_keeps_one_reading_for_the_whole_round():
    table = Table()
    table.add_players(2)
    table.start("familiada", answers="choice")
    game = table.session.game
    advance_until(table, lambda: game.screen == "duel_buzz")
    table.session.flush()
    say = table.tv.state["say"]
    assert say["text"] == game.question["q"]
    table.act(game.duelists[0], "buzz")
    table.session.flush()
    assert table.tv.state["say"]["id"] == say["id"]


def test_millionaires_reads_prize_question_and_options():
    table = Table()
    table.add_players(2)
    table.start("millionaires", mode="seat")
    game = table.session.game
    seat_player(table, game)
    table.session.flush()
    text = table.tv.state["say"]["text"]
    assert text.startswith(f"Pytanie za {money(LADDER[game.level])}.")
    assert game.q.text.rstrip(".?") in text
    for letter, option in zip("ABCD", game.q.options):
        assert f"{letter}: {option}" in text


def test_millionaires_for_everyone_reads_too():
    table = Table()
    table.add_players(2)
    table.start("millionaires")
    game = table.session.game
    advance_until(table, lambda: game.screen == "question")
    table.session.flush()
    assert game.q.text.rstrip(".?") in table.tv.state["say"]["text"]


def test_floor_announces_the_duel_category():
    table = Table()
    table.add_players(2)
    table.start("floor", answers="choice")
    game = table.session.game
    advance_until(table, lambda: game.screen == "duel_intro")
    table.session.flush()
    assert table.tv.state["say"]["text"] == f"Kategoria: {game.duel_category['name']}."


def test_tournament_passes_reading_from_the_current_game():
    table = Table()
    pids = table.add_players(2)
    table.start("tournament", games="quick")
    game = table.session.game
    for pid in pids:
        for target in pids:
            table.act(pid, "tip", target)
    advance_until(table, lambda: game.screen == "playing" and game.child.screen == "duel_intro")
    table.session.flush()
    assert table.tv.state["say"]["text"].startswith("Kategoria:")


def test_player_names_never_reach_the_lector():
    table = Table()
    table.join("Zbigniew")
    table.join("Halina")
    table.start("one_of_ten")
    game = table.session.game
    for _ in range(40):
        table.session.flush()
        say = table.tv.state["say"]
        assert not say or ("Zbigniew" not in say["text"] and "Halina" not in say["text"])
        if not table.clock.run_next():
            break


# --- Ustawienia i wyciszanie ------------------------------------------------


def test_host_switches_lector_and_music():
    table = Table()
    host, other = table.add_players(2)
    table.session.flush()
    assert table.tv.state["settings"] == {"lector": True, "music": True}
    table.session.handle(table.conns[other], {"t": "action", "a": "set_setting", "key": "music", "v": False})
    assert table.session.settings["music"] is True
    table.session.handle(table.conns[host], {"t": "action", "a": "set_setting", "key": "music", "v": False})
    table.session.handle(table.conns[host], {"t": "action", "a": "set_setting", "key": "music", "v": "nie"})
    table.session.handle(table.conns[host], {"t": "action", "a": "set_setting", "key": "volume", "v": True})
    assert table.session.settings == {"lector": True, "music": False}
    table.session.flush()
    assert table.conns[host].state["settings"]["music"] is False


def test_lector_switched_off_sends_nothing_to_read():
    table = Table()
    host, _ = table.add_players(2)
    table.session.handle(table.conns[host], {"t": "action", "a": "set_setting", "key": "lector", "v": False})
    table.start("one_of_ten")
    game = table.session.game
    advance_until(table, lambda: game.screen == "ask")
    table.session.flush()
    assert table.tv.state["say"] is None


def test_microphone_quiets_the_tv_until_it_stops():
    table = Table()
    a, b = table.add_players(2)
    table.session.flush()
    assert table.tv.state["hush"] is False
    table.act(a, "mic", True)
    table.act(b, "mic", True)
    table.session.flush()
    assert table.tv.state["hush"] is True
    table.act(a, "mic", False)
    table.session.flush()
    assert table.tv.state["hush"] is True
    table.act(b, "mic", False)
    table.session.flush()
    assert table.tv.state["hush"] is False


def test_microphone_quiet_ends_when_phone_goes_silent_or_away():
    table = Table()
    a, b = table.add_players(2)
    table.act(a, "mic", True)
    table.clock.advance(MIC_HOLD_SECONDS - 5)
    # Kolejne zgłoszenie przedłuża ciszę.
    table.act(a, "mic", True)
    table.clock.advance(10)
    table.session.flush()
    assert table.tv.state["hush"] is True
    table.clock.advance(MIC_HOLD_SECONDS)
    table.session.flush()
    assert table.tv.state["hush"] is False
    table.act(b, "mic", True)
    table.session.disconnected(table.conns[b])
    table.session.flush()
    assert table.tv.state["hush"] is False
