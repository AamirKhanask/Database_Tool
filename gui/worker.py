"""Runs a job in a thread and hands progress back to the Tk thread through a queue."""
import queue
import threading
from typing import Callable


class BackgroundJob:
    def __init__(self, fn: Callable, on_progress: Callable[[float, str], None], on_done: Callable, root, poll_ms=80):
        self.q: "queue.Queue" = queue.Queue()
        self.cancel_event = threading.Event()
        self._fn, self._on_progress, self._on_done, self._root, self._poll = fn, on_progress, on_done, root, poll_ms
        self._finished = False

    def start(self):
        threading.Thread(target=self._work, daemon=True).start()
        self._root.after(self._poll, self._drain)

    def cancel(self):
        self.cancel_event.set()

    def _work(self):
        try:
            result = self._fn(lambda pct, msg: self.q.put(("p", pct, msg)), self.cancel_event.is_set)
            self.q.put(("done", result, None))
        except Exception as e:                       # surfaced in the GUI, never lost
            import traceback
            self.q.put(("err", e, traceback.format_exc()))

    def _drain(self):
        last = None
        try:
            while True:
                item = self.q.get_nowait()
                if item[0] == "p":
                    self._on_progress(item[1], item[2])
                else:
                    self._finished = True
                    self._on_done(item[1] if item[0] == "done" else None, item[1] if item[0] == "err" else None,
                                  item[2])
                    return
        except queue.Empty:
            pass
        self._root.after(self._poll, self._drain)
