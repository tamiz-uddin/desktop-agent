"""Microphone and speaker: PipeWire's own tools on Linux, sounddevice on Windows."""

import asyncio
import sys
import threading
import time
from typing import AsyncIterator

MIC_RATE = 16000
SPEAKER_RATE = 24000
CHUNK = MIC_RATE * 2 * 40 // 1000  # 40 ms of 16-bit mono
TAIL = 0.5  # playback starts a little late, and rooms echo


class AudioError(Exception):
    pass


async def _start(program: str, rate: int, **pipes) -> asyncio.subprocess.Process:
    try:
        return await asyncio.create_subprocess_exec(
            program, "--raw", "--rate", str(rate), "--channels", "1", "--format",
            "s16", "--media-role", "Communication", "-",
            stderr=asyncio.subprocess.DEVNULL, **pipes)
    except FileNotFoundError as e:
        raise AudioError(f"{program} isn't installed. It comes with PipeWire.") from e


async def pipewire_microphone() -> AsyncIterator[bytes]:
    process = await _start("pw-record", MIC_RATE, stdout=asyncio.subprocess.PIPE)
    try:
        while True:
            yield await process.stdout.readexactly(CHUNK)
    except asyncio.IncompleteReadError as e:
        raise AudioError("The microphone stopped.") from e
    finally:
        if process.returncode is None:
            process.kill()
        await process.wait()


class PipeWireSpeaker:
    """One player per reply, so that ending a reply lets it play out and
    clearing it cuts it off at once."""

    def __init__(self) -> None:
        self.current: asyncio.subprocess.Process | None = None
        self.players: set[asyncio.subprocess.Process] = set()
        self.reapers: set[asyncio.Task] = set()
        self.until = 0.0

    @property
    def busy(self) -> bool:
        return time.monotonic() < self.until + TAIL

    async def play(self, data: bytes) -> None:
        if self.current is None:
            self.current = await _start(
                "pw-play", SPEAKER_RATE, stdin=asyncio.subprocess.PIPE)
            self.players.add(self.current)
            reaper = asyncio.create_task(self._reap(self.current))
            self.reapers.add(reaper)
            reaper.add_done_callback(self.reapers.discard)
        self.current.stdin.write(data)
        length = len(data) / (SPEAKER_RATE * 2)
        self.until = max(self.until, time.monotonic()) + length

    def finish(self) -> None:
        """No more audio for this reply; let the rest play."""
        if self.current:
            self.current.stdin.close()
            self.current = None

    def clear(self) -> None:
        """Stop talking now."""
        for player in self.players:
            if player.returncode is None:
                player.kill()
        self.current = None
        self.until = 0.0

    async def _reap(self, player: asyncio.subprocess.Process) -> None:
        await player.wait()
        self.players.discard(player)


def _sound_library():
    try:
        import sounddevice
    except (ImportError, OSError) as e:
        raise AudioError(f"Voice needs the sounddevice package: {e}") from e
    return sounddevice


async def windows_microphone() -> AsyncIterator[bytes]:
    sound, loop = _sound_library(), asyncio.get_running_loop()
    chunks: asyncio.Queue[bytes] = asyncio.Queue()

    def heard(data, frames, when, status) -> None:  # on the library's own thread
        loop.call_soon_threadsafe(chunks.put_nowait, bytes(data))

    try:
        stream = sound.RawInputStream(samplerate=MIC_RATE, channels=1, dtype="int16",
                                      blocksize=CHUNK // 2, callback=heard)
        with stream:
            while True:
                try:
                    yield await asyncio.wait_for(chunks.get(), 5)
                except TimeoutError as e:
                    raise AudioError("The microphone stopped.") from e
    except sound.PortAudioError as e:
        raise AudioError(f"Couldn't use the microphone: {e}") from e


class WindowsSpeaker:
    def __init__(self) -> None:
        self.waiting = bytearray()
        self.lock = threading.Lock()
        self.stream = None
        self.until = 0.0

    @property
    def busy(self) -> bool:
        return time.monotonic() < self.until + TAIL

    async def play(self, data: bytes) -> None:
        if self.stream is None:
            sound = _sound_library()
            try:
                self.stream = sound.RawOutputStream(
                    samplerate=SPEAKER_RATE, channels=1, dtype="int16",
                    callback=self._fill)
                self.stream.start()
            except sound.PortAudioError as e:
                raise AudioError(f"Couldn't use the speaker: {e}") from e
        with self.lock:
            self.waiting += data
        length = len(data) / (SPEAKER_RATE * 2)
        self.until = max(self.until, time.monotonic()) + length

    def _fill(self, out, frames, when, status) -> None:  # on the library's own thread
        with self.lock:
            part = bytes(self.waiting[:len(out)])
            del self.waiting[:len(out)]
        out[:] = part.ljust(len(out), b"\0")

    def finish(self) -> None:
        """No more audio for this reply; what is waiting still plays."""

    def clear(self) -> None:
        with self.lock:
            self.waiting.clear()
        self.until = 0.0


if sys.platform == "win32":
    microphone, Speaker = windows_microphone, WindowsSpeaker
else:
    microphone, Speaker = pipewire_microphone, PipeWireSpeaker
