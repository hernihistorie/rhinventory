"""Reaching file stores without hanging when one of them is down.

File stores can live on a network mount (in production, coruscant over an rclone
FUSE mount).  When the NAS is unreachable, a `stat()` on the mount doesn't fail: it
blocks in uninterruptible sleep until rclone gives up, which can take minutes.
Asset lists show many thumbnails, so a few page loads would tie up every gunicorn
thread and take the whole site down, including pages that don't need any files.

So operations on a store run in a separate thread, and the request waits at most
`FILE_STORE_TIMEOUT` seconds for them.  When one times out or fails with an error
that means the mount is broken, the store is marked unavailable for
`FILE_STORE_RETRY_AFTER` seconds, during which `FileStoreUnavailable` is raised at
once without touching the mount.  A thread stuck in the kernel can't be cancelled,
so only `MAX_PENDING` of them may run per store, so stuck threads can't pile up.
Pages full of thumbnails make many requests at once, and a slow mount isn't a dead
one, so further calls wait up to the timeout for one of those to finish; if none
does, the store counts as unavailable as well.

The state is per process (each gunicorn worker finds out on its own) and per app.
"""
import errno
import os
import threading
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable, TypeVar

from flask import Flask, current_app

if TYPE_CHECKING:
    from rhinventory.models.file import FileStore

T = TypeVar('T')

# Errors that mean the store's mount is broken, rather than that a file is missing.
UNAVAILABLE_ERRNOS = frozenset({
    errno.EIO,
    errno.ENOTCONN,  # FUSE daemon gone ("Transport endpoint is not connected")
    errno.ECONNABORTED,
    errno.EHOSTDOWN,
    errno.EHOSTUNREACH,
    errno.ETIMEDOUT,
    errno.ESTALE,
})

MAX_PENDING = 4


class FileStoreUnavailable(Exception):
    """A file store can't be reached right now."""

    def __init__(self, store: 'FileStore'):
        self.store = store
        super().__init__(f"File store {store.value!r} is unavailable right now")


@dataclass
class _StoreState:
    # Guards `pending`, and wakes calls waiting for a slot when one frees up or
    # the store is marked unavailable.  Its lock is reentrant.
    condition: threading.Condition = field(default_factory=threading.Condition)
    pending: int = 0
    unavailable_until: float = 0.0


class FileStoreHealth:
    def __init__(self, timeout: float, retry_after: float):
        self.timeout = timeout
        self.retry_after = retry_after
        self._states: dict['FileStore', _StoreState] = {}
        self._lock = threading.Lock()

    def _state(self, store: 'FileStore') -> _StoreState:
        with self._lock:
            return self._states.setdefault(store, _StoreState())

    def is_available(self, store: 'FileStore') -> bool:
        """Whether `store` isn't known to be down.  Never touches the store."""
        return time.monotonic() >= self._state(store).unavailable_until

    def unavailable_stores(self) -> list['FileStore']:
        with self._lock:
            stores = list(self._states)
        return [store for store in stores if not self.is_available(store)]

    def mark_unavailable(self, store: 'FileStore') -> None:
        state = self._state(store)
        with state.condition:
            state.unavailable_until = time.monotonic() + self.retry_after
            state.condition.notify_all()

    def _acquire_slot(self, store: 'FileStore', state: _StoreState) -> None:
        """Wait up to the timeout for fewer than `MAX_PENDING` calls to be running in `store`."""
        with state.condition:
            got_slot = state.condition.wait_for(
                lambda: not self.is_available(store) or state.pending < MAX_PENDING,
                self.timeout,
            )
            if not self.is_available(store):
                # Marked unavailable while waiting, or before
                raise FileStoreUnavailable(store)
            if not got_slot:
                # The calls running in the store are stuck
                self.mark_unavailable(store)
                raise FileStoreUnavailable(store)
            state.pending += 1

    def _release_slot(self, state: _StoreState) -> None:
        with state.condition:
            state.pending -= 1
            state.condition.notify()

    def run(self, store: 'FileStore', fn: Callable[..., T], *args) -> T:
        """Call `fn(*args)`, which touches `store`, giving up after the timeout.

        Raises `FileStoreUnavailable` if the store is known to be down, if `fn` takes
        too long, or if it fails with one of `UNAVAILABLE_ERRNOS`.  Other exceptions
        from `fn`, such as `FileNotFoundError`, are raised as they are.  When
        `MAX_PENDING` calls are already running in the store, this first waits up to
        the timeout for one of them to finish, so a call can take twice the timeout.
        """
        state = self._state(store)
        self._acquire_slot(store, state)

        done = threading.Event()
        outcome: dict[str, object] = {}

        def target() -> None:
            try:
                outcome['result'] = fn(*args)
            except BaseException as e:
                outcome['error'] = e
            finally:
                self._release_slot(state)
                done.set()

        # A daemon thread, so one stuck in the kernel doesn't keep the process from exiting
        threading.Thread(target=target, name=f'file-store-{store.value}', daemon=True).start()
        if not done.wait(self.timeout):
            self.mark_unavailable(store)
            raise FileStoreUnavailable(store)

        if 'error' in outcome:
            error = outcome['error']
            assert isinstance(error, BaseException)
            if isinstance(error, OSError) and error.errno in UNAVAILABLE_ERRNOS:
                self.mark_unavailable(store)
                raise FileStoreUnavailable(store) from error
            raise error
        return outcome['result']  # type: ignore[return-value]

    def stat(self, store: 'FileStore', path: str) -> os.stat_result:
        return self.run(store, os.stat, path)

    def exists(self, store: 'FileStore', path: str) -> bool:
        try:
            self.stat(store, path)
        except FileNotFoundError:
            return False
        return True


def init_app(app: Flask) -> None:
    app.extensions['file_store_health'] = FileStoreHealth(
        timeout=app.config.get('FILE_STORE_TIMEOUT', 3.0),
        retry_after=app.config.get('FILE_STORE_RETRY_AFTER', 30),
    )


def store_health() -> FileStoreHealth:
    return current_app.extensions['file_store_health']
