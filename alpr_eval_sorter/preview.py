"""Bounded image cache. The latest selection preempts queued prefetch work."""
from collections import OrderedDict
import hashlib
import io
import threading

from PIL import Image
from .presentation_profile import preview


class PreviewCache:
    def __init__(self, loader, ready, *, max_bytes=64 * 1024 * 1024, max_items=24, size=(1600, 1000), log_error=None, renderer=preview):
        self.loader = loader
        self.ready = ready
        self.log_error = log_error
        self.renderer = renderer
        self.max_bytes, self.max_items, self.size = max_bytes, max_items, size
        self.cache = OrderedDict()
        self.bytes = 0
        self.condition = threading.Condition()
        self.pending = []
        self.stopped = False
        self.thread = threading.Thread(target=self._run, daemon=True, name="sorter-preview")
        self.thread.start()

    def get(self, index):
        with self.condition:
            item = self.cache.get(index)
            if item is not None:
                self.cache.move_to_end(index)
            return item[0] if item is not None else None

    def request(self, indices):
        with self.condition:
            self.pending = list(dict.fromkeys(indices))
            self.condition.notify_all()

    def _run(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.pending or self.stopped)
                if self.stopped:
                    return
                index = self.pending.pop(0)
                if index in self.cache:
                    continue
            try:
                data, expected_sha = self.loader(index)
                if hashlib.sha256(data).hexdigest() != expected_sha:
                    raise ValueError("Obraz zmienił się od skanowania — wykonaj nowy skan")
                with Image.open(io.BytesIO(data)) as original:
                    # Always compose at fixed research geometry before any
                    # window scaling. JPEG draft dimensions must not set the fit.
                    image = self.renderer(original)
                    image.thumbnail(self.size, Image.Resampling.LANCZOS)
                item = (image, "")
                cost = image.width * image.height * 3
            except Exception as exc:
                if self.log_error and not self.stopped:
                    self.log_error("Nie udało się wczytać podglądu")
                item, cost = (None, str(exc)), 0
            with self.condition:
                if self.stopped:
                    return
                self.cache[index] = (item, cost)
                self.bytes += cost
                while len(self.cache) > 1 and (self.bytes > self.max_bytes or len(self.cache) > self.max_items):
                    _, (_, removed_cost) = self.cache.popitem(last=False)
                    self.bytes -= removed_cost
            self.ready(index)

    def stop(self):
        # In-flight decoding may finish, but it can no longer publish a result.
        with self.condition:
            self.stopped = True
            self.pending.clear()
            self.cache.clear()
            self.bytes = 0
            self.condition.notify_all()
