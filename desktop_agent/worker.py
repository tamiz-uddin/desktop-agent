"""Runs tasks away from the window and the conversation."""

import asyncio
import queue
import threading
from typing import Callable


class Worker:
    """Runs tasks one at a time on a thread of its own, since the desktop
    library must always be used from the same thread."""

    def __init__(self, make: Callable[[], Callable[[str], str]]):
        """make() runs on the thread and returns the function that does a task."""
        self.busy = False
        self.app_names: list[str] = []
        self._jobs: queue.Queue = queue.Queue()
        ready: queue.Queue = queue.Queue()
        threading.Thread(target=self._loop, args=(make, ready), daemon=True).start()
        if error := ready.get():
            raise error

    def _loop(self, make, ready) -> None:
        try:
            do_task = make()
        except Exception as e:
            ready.put(e)
            return
        ready.put(None)
        while True:
            task, done = self._jobs.get()
            self.busy = True
            try:
                result = do_task(task)
            except Exception as e:  # one failed task mustn't end the conversation
                result = f"The task failed: {type(e).__name__}."
            self.busy = False
            done(result)

    def submit(self, task: str, done: Callable[[str], None]) -> None:
        """Queue a task. done(result) is called on the worker's thread."""
        self._jobs.put((task, done))

    async def run(self, task: str) -> str:
        loop = asyncio.get_running_loop()
        future = loop.create_future()

        def done(result: str) -> None:
            try:
                loop.call_soon_threadsafe(
                    lambda: future.done() or future.set_result(result))
            except RuntimeError:
                pass  # the conversation has already ended

        self.submit(task, done)
        return await future
