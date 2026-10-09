"""Coalesced atomic draft writes, outside the Tk/navigation thread."""
import threading
import time


class DraftWriter:
    def __init__(self, snapshot, write, log_error, saved_revision=0, delay=0.15):
        self.snapshot = snapshot
        self.write = write
        self.log_error = log_error
        self.delay = delay
        self.condition = threading.Condition()
        self.requested = self.saved = saved_revision
        self.error = None
        self.pending = False
        self.urgent = False
        self.stopping = False
        self.thread = threading.Thread(target=self._run, daemon=True, name="sorter-draft")
        self.thread.start()

    def request(self, revision):
        with self.condition:
            self.requested = max(self.requested, revision)
            self.pending = True
            self.condition.notify_all()

    @property
    def status(self):
        with self.condition:
            return "error" if self.error else ("saved" if self.saved >= self.requested else "saving")

    def _run(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.pending or self.stopping)
                if self.stopping:
                    return
                # A fixed deadline coalesces bursts without starving continuous edits.
                deadline = time.monotonic() + self.delay
                while not self.stopping and not self.urgent and time.monotonic() < deadline:
                    self.condition.wait(deadline - time.monotonic())
                if self.stopping:
                    return
                self.pending = False
                self.urgent = False
            try:
                payload = self.snapshot()
                self.write(payload)
            except Exception as exc:
                self.log_error("Nie udało się zapisać szkicu")
                with self.condition:
                    self.error = exc
                    self.condition.notify_all()
            else:
                with self.condition:
                    self.saved = payload["revision"]
                    self.error = None
                    self.condition.notify_all()

    def flush(self, revision, timeout=30):
        with self.condition:
            if self.saved >= revision:
                return
            self.error = None
            self.requested = max(self.requested, revision)
            self.pending = True
            self.urgent = True
            self.condition.notify_all()
            deadline = time.monotonic() + timeout
            while self.saved < revision:
                if self.error:
                    raise OSError(f"Nie zapisano szkicu: {self.error}") from self.error
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Zapis szkicu trwa zbyt długo; praca pozostaje w pamięci")
                self.condition.wait(remaining)

    def stop(self):
        with self.condition:
            self.stopping = True
            self.condition.notify_all()
        self.thread.join()
