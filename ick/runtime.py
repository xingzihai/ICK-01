"""Host emulator of two weight slots. No persistent storage is implied."""
from contextlib import contextmanager
from threading import Lock
from .image import load_image


class Slots:
    def __init__(self, capacity_bytes):
        self.capacity = capacity_bytes
        self._active = self._other = None
        self._inflight = 0
        self._epoch = 0
        self._lock = Lock()

    def stage(self, data):
        if len(data) > self.capacity:
            raise ValueError('slot capacity exceeded')
        image = load_image(data)
        with self._lock:
            if self._active is not None and self._active.image_id == image.image_id:
                raise ValueError("choose a new model ID")
            self._other = image
        return image.image_id

    def switch(self, expected_id):
        """Compare and switch only when drained. Prior active slot becomes rollback."""
        with self._lock:
            if self._inflight:
                raise RuntimeError("busy, retry after drain")
            if self._other is None or self._other.image_id != expected_id:
                raise ValueError("staged ID mismatch")
            self._active, self._other = self._other, self._active
            self._epoch += 1
            return self._epoch

    @contextmanager
    def pin(self, kv_epoch=None):
        with self._lock:
            if self._active is None:
                raise RuntimeError("no active image")
            if kv_epoch is not None and kv_epoch != self._epoch:
                raise ValueError("stale KV epoch")
            self._inflight += 1
            current = self._active, self._epoch
        try:
            yield current
        finally:
            with self._lock:
                self._inflight -= 1
