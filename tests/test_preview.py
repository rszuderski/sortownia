import hashlib
import io
import threading
import time

from PIL import Image

from alpr_eval_sorter.preview import PreviewCache


def picture(color):
    stream = io.BytesIO()
    Image.new("RGB", (900, 600), color).save(stream, format="PNG")
    data = stream.getvalue()
    return data, hashlib.sha256(data).hexdigest()


def wait_for(predicate):
    deadline = time.monotonic() + 3
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("Preview worker timed out")
        time.sleep(.01)


def test_latest_selection_replaces_stale_prefetch_and_cache_avoids_io():
    entered, release = threading.Event(), threading.Event()
    loaded, ready = [], []
    data = picture("blue")
    def load(index):
        loaded.append(index)
        if index == 0:
            entered.set()
            release.wait(3)
        return data
    cache = PreviewCache(load, ready.append, size=(300, 200))
    try:
        cache.request([0, 1, 2, 3])
        assert entered.wait(2)
        cache.request([50, 51])
        release.set()
        wait_for(lambda: 51 in ready)
        assert loaded == [0, 50, 51]
        assert cache.get(50)[0].size == (300, 200)
        for _ in range(100):
            cache.request([50, 51])
            assert cache.get(50)[0] is not None
        time.sleep(.05)
        assert loaded == [0, 50, 51]
    finally:
        release.set()
        cache.stop()


def test_cache_has_bounded_memory_and_reports_changed_source():
    data = picture("red")
    ready = []
    cache = PreviewCache(lambda index: (data[0], "0" * 64) if index == 4 else data, ready.append,
                         max_bytes=300 * 200 * 3 * 2, max_items=2, size=(300, 200))
    try:
        cache.request([0, 1, 2, 3, 4])
        wait_for(lambda: 4 in ready)
        assert len(cache.cache) <= 2
        assert cache.bytes <= cache.max_bytes
        assert cache.get(0) is None
        image, error = cache.get(4)
        assert image is None and "zmienił" in error
    finally:
        cache.stop()
