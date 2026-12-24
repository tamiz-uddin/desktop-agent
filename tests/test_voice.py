import asyncio
import threading
import time

import pytest
from google.genai import types

from desktop_agent import audio, voice
from desktop_agent.config import ConfigError, load_voice_model
from desktop_agent.safety import StopSwitch
from desktop_agent.voice import Conversation, Worker

@pytest.fixture(autouse=True)
def short_wait(monkeypatch):
    monkeypatch.setattr(voice, "REPLY_WAIT", 0.3)
    monkeypatch.setattr(voice, "REPLY_GAP", 0.05)


LOUD = b"\x01\x02" * 640


def message(**fields):
    return types.LiveServerMessage.model_validate(fields)


def content(**fields):
    return message(server_content=fields)


def call(name, args=None, id="c1"):
    return message(tool_call={"function_calls": [{"id": id, "name": name, "args": args}]})


class FakeSession:
    """Plays a script. A function in the script is a condition to wait for."""

    def __init__(self, script):
        self.script, self.audio, self.texts, self.responses = script, [], [], []

    async def receive(self):
        while self.script:
            step = self.script.pop(0)
            if callable(step):
                while not step():
                    await asyncio.sleep(0.01)
                continue
            yield step
            if step.server_content and step.server_content.turn_complete:
                return

    async def send_realtime_input(self, audio=None, text=None):
        self.audio.append(audio.data) if audio else self.texts.append(text)

    async def send_tool_response(self, function_responses):
        self.responses += [(r.name, r.response["result"]) for r in function_responses]


class FakeSpeaker:
    def __init__(self):
        self.busy, self.events = False, []

    async def play(self, data):
        self.events.append("play")

    def finish(self):
        self.events.append("finish")

    def clear(self):
        self.events.append("clear")


async def mic():
    while True:
        yield LOUD
        await asyncio.sleep(0.01)


def talk(script, do_task=lambda task: "Done.", headphones=False, speaker=None):
    shown = []
    session = FakeSession(script)
    speaker = speaker or FakeSpeaker()
    conversation = Conversation(session, Worker(lambda: do_task), StopSwitch(),
                                speaker, mic(), headphones, shown.append)
    asyncio.run(asyncio.wait_for(conversation.run(), 5))
    return session, speaker, shown


def test_spoken_task_runs_and_its_result_goes_back():
    tasks, session_box = [], []
    script = [
        content(input_transcription={"text": "open the "}),
        content(input_transcription={"text": "calculator"}),
        call("do_task", {"task": "Open the calculator"}),
        content(output_transcription={"text": "Started."}, turn_complete=True),
        lambda: session_box[0].responses,
    ]
    session = FakeSession(script)
    session_box.append(session)
    shown = []

    def do_task(task):
        tasks.append(task)
        return "Opened it."

    conversation = Conversation(session, Worker(lambda: do_task), StopSwitch(),
                                FakeSpeaker(), mic(), show=shown.append)
    asyncio.run(asyncio.wait_for(conversation.run(), 5))
    assert tasks == ["Open the calculator"]
    assert session.responses == [("do_task", "Opened it.")]
    assert shown[:2] == ["You: open the calculator", "Task: Open the calculator"]
    assert sorted(shown[2:]) == ["Agent: Started.", "Result: Opened it."]


def test_result_waits_until_the_agent_stops_talking(monkeypatch):
    monkeypatch.setattr(voice, "REPLY_WAIT", 5)
    finished, speaker, box, early = threading.Event(), FakeSpeaker(), [], []
    speaker.busy = True

    def after_result():
        if finished.is_set():
            time.sleep(0.1)
            early.extend(box[0].responses)
            speaker.busy = False
        return finished.is_set()

    session = FakeSession([call("do_task", {"task": "a"}), after_result,
                           lambda: box[0].responses])
    box.append(session)
    conversation = Conversation(session, Worker(lambda: lambda t: finished.set() or "ok"),
                                StopSwitch(), speaker, mic(), show=lambda line: None)
    asyncio.run(asyncio.wait_for(conversation.run(), 5))
    assert early == [] and session.responses == [("do_task", "ok")]


def test_stop_while_running_and_only_one_task_at_a_time():
    started = threading.Event()
    responses = []

    def do_task(task):
        started.set()
        while not StopSwitch().path.exists():
            time.sleep(0.01)
        return "Stopped early."

    script = [
        call("do_task", {"task": "a"}), started.is_set,
        call("do_task", {"task": "b"}, "c2"), call("stop_task", id="c3"),
        lambda: len(responses[0].responses) == 3,
    ]
    session = FakeSession(script)
    responses.append(session)
    conversation = Conversation(session, Worker(lambda: do_task), StopSwitch(),
                                FakeSpeaker(), mic(), show=lambda line: None)
    asyncio.run(asyncio.wait_for(conversation.run(), 5))
    assert "already running" in session.responses[0][1]
    assert session.responses[1][0] == "stop_task"
    assert session.responses[2] == ("do_task", "Stopped early.")


def test_cancelled_call_still_reports_its_result():
    release = threading.Event()
    box = []

    def do_task(task):
        release.wait(3)
        return "Finished anyway."

    def let_go():
        release.set()
        return box[0].texts

    script = [call("do_task", {"task": "a"}),
              message(tool_call_cancellation={"ids": ["c1"]}), let_go]
    session = FakeSession(script)
    box.append(session)
    conversation = Conversation(session, Worker(lambda: do_task), StopSwitch(),
                                FakeSpeaker(), mic(), show=lambda line: None)
    asyncio.run(asyncio.wait_for(conversation.run(), 5))
    assert "Finished anyway." in session.texts[0] and "not the user" in session.texts[0]
    assert session.responses == []


@pytest.mark.parametrize("name,args", [
    ("do_task", {}), ("do_task", None), ("do_task", {"task": 3}),
    ("do_task", {"task": " "}), ("do_task", {"task": "x" * 5000}), ("other", {}),
])
def test_bad_calls_run_nothing(name, args):
    ran = []
    session, *_ = talk([call(name, args)], do_task=ran.append)
    assert "Error" in session.responses[0][1] and ran == []


def test_stop_with_nothing_running():
    session, *_ = talk([call("stop_task")])
    assert session.responses == [("stop_task", "Nothing is running.")]
    assert not StopSwitch().path.exists()


@pytest.mark.parametrize("headphones", [False, True])
def test_microphone_is_muted_while_the_agent_talks(headphones):
    speaker = FakeSpeaker()
    speaker.busy = True
    box = []
    session = FakeSession([lambda: len(box[0].audio) > 3])
    box.append(session)
    conversation = Conversation(session, Worker(lambda: str), StopSwitch(), speaker,
                                mic(), headphones, lambda line: None)
    asyncio.run(asyncio.wait_for(conversation.run(), 5))
    assert set(session.audio) == {LOUD if headphones else bytes(len(LOUD))}


def test_interruption_cuts_playback():
    audio_part = {"parts": [{"inline_data": {"data": b"ab", "mime_type": "audio/pcm"}}]}
    _, speaker, _ = talk([content(model_turn=audio_part), content(interrupted=True),
                          content(turn_complete=True)])
    assert speaker.events[:2] == ["play", "clear"]


def test_ending_the_conversation_stops_a_running_task():
    started = threading.Event()
    talk([call("do_task", {"task": "a"}), started.is_set],
         do_task=lambda task: started.set() or time.sleep(1) or "x")
    assert StopSwitch().path.exists()


def test_quiet_ends_the_session(monkeypatch):
    monkeypatch.setattr(voice, "IDLE_LIMIT", 0.5)
    _, _, shown = talk([lambda: False])
    assert "stopped listening" in shown[-1]


def test_failures_are_reported():
    session, *_ = talk_until_response(lambda task: 1 / 0)
    assert "ZeroDivisionError" in session.responses[0][1]
    with pytest.raises(ValueError):
        Worker(lambda: int("x"))


def talk_until_response(do_task):
    box = []
    session = FakeSession([call("do_task", {"task": "a"}), lambda: box[0].responses])
    box.append(session)
    conversation = Conversation(session, Worker(lambda: do_task), StopSwitch(),
                                FakeSpeaker(), mic(), show=lambda line: None)
    asyncio.run(asyncio.wait_for(conversation.run(), 5))
    return session,


def test_speaker_timing_and_clear(monkeypatch, tmp_path):
    """A stand-in player, so nothing is heard."""
    player = tmp_path / "pw-play"
    player.write_text("#!/bin/sh\ncat > /dev/null\nsleep 30\n")
    player.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=":")

    async def check():
        speaker = audio.Speaker()
        assert not speaker.busy
        await speaker.play(bytes(48000))
        assert speaker.busy and 0.9 < speaker.until - time.monotonic() <= 1
        speaker.finish()
        speaker.clear()
        for _ in range(100):
            if not speaker.players:
                break
            await asyncio.sleep(0.02)
        assert not speaker.players and speaker.current is None

    asyncio.run(check())


def test_missing_or_stopped_microphone(monkeypatch, tmp_path):
    async def first():
        async for _ in audio.microphone():
            pass

    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(audio.AudioError, match="isn't installed"):
        asyncio.run(first())
    recorder = tmp_path / "pw-record"
    recorder.write_text("#!/bin/sh\nexit 1\n")
    recorder.chmod(0o755)
    with pytest.raises(audio.AudioError, match="stopped"):
        asyncio.run(first())


def test_voice_settings(tmp_path):
    path = tmp_path / "config.toml"
    assert load_voice_model(path).model == "gemini-4-live"
    path.write_text('[voice]\nlanguage = "bn"\n')
    assert load_voice_model(path).language == "bn"
    for bad in ('[voice]\nx = 1', '[voice]\napi_key = "a"'):
        path.write_text(bad)
        with pytest.raises(ConfigError):
            load_voice_model(path)
