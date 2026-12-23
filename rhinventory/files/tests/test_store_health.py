import errno
import threading
import time

import pytest

from rhinventory.files.store_health import MAX_PENDING, FileStoreHealth, FileStoreUnavailable
from rhinventory.models.file import FileStore


@pytest.fixture()
def health():
    return FileStoreHealth(timeout=0.1, retry_after=30)


@pytest.fixture()
def hang():
    """A function that blocks until the test ends, like a stat() on a dead mount."""
    release = threading.Event()
    yield release.wait
    release.set()


def eio():
    raise OSError(errno.EIO, "Input/output error")


def test_returns_result(health):
    assert health.run(FileStore.local, lambda: 42) == 42
    assert health.is_available(FileStore.local)


def test_missing_file_doesnt_make_store_unavailable(health, tmp_path):
    with pytest.raises(FileNotFoundError):
        health.stat(FileStore.local, str(tmp_path / "missing"))
    assert not health.exists(FileStore.local, str(tmp_path / "missing"))
    assert health.is_available(FileStore.local)


@pytest.mark.parametrize("err", [errno.EIO, errno.ENOTCONN])
def test_mount_error_makes_store_unavailable(health, err):
    def fail():
        raise OSError(err, "broken mount")

    with pytest.raises(FileStoreUnavailable) as exc_info:
        health.run(FileStore.coruscant, fail)

    assert exc_info.value.store == FileStore.coruscant
    assert not health.is_available(FileStore.coruscant)
    assert health.unavailable_stores() == [FileStore.coruscant]
    assert health.is_available(FileStore.local)


def test_hang_times_out_and_makes_store_unavailable(health, hang):
    started = time.monotonic()
    with pytest.raises(FileStoreUnavailable):
        health.run(FileStore.coruscant, hang)

    assert time.monotonic() - started < 1
    assert not health.is_available(FileStore.coruscant)


def test_unavailable_store_isnt_touched(health):
    health.mark_unavailable(FileStore.coruscant)
    called = []

    with pytest.raises(FileStoreUnavailable):
        health.run(FileStore.coruscant, lambda: called.append(True))

    assert called == []


def test_store_is_tried_again_after_retry_after(hang):
    health = FileStoreHealth(timeout=0.1, retry_after=0.1)
    with pytest.raises(FileStoreUnavailable):
        health.run(FileStore.coruscant, eio)

    time.sleep(0.2)

    assert health.is_available(FileStore.coruscant)
    assert health.run(FileStore.coruscant, lambda: 42) == 42


def occupy_all_slots(health, store):
    """Start `MAX_PENDING` calls that run in `store` until the returned event is set."""
    entered = threading.Semaphore(0)
    release = threading.Event()

    def busy():
        entered.release()
        release.wait()

    for _ in range(MAX_PENDING):
        threading.Thread(target=health.run, args=(store, busy), daemon=True).start()
    for _ in range(MAX_PENDING):
        assert entered.acquire(timeout=1)
    return release


def run_in_thread(health, store, fn):
    """Start `health.run(store, fn)`; the returned dict gets its 'result' or 'error'."""
    outcome = {}

    def target():
        try:
            outcome['result'] = health.run(store, fn)
        except Exception as e:
            outcome['error'] = e

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    return thread, outcome


def test_busy_store_waits_for_a_slot():
    """Many thumbnails at once on a slow mount don't make the store unavailable."""
    health = FileStoreHealth(timeout=5, retry_after=30)
    release = occupy_all_slots(health, FileStore.coruscant)
    thread, outcome = run_in_thread(health, FileStore.coruscant, lambda: 42)

    time.sleep(0.1)
    assert thread.is_alive()
    release.set()
    thread.join(timeout=1)

    assert outcome == {'result': 42}
    assert health.is_available(FileStore.coruscant)


def test_waiting_for_a_slot_stops_when_store_is_marked_unavailable():
    health = FileStoreHealth(timeout=5, retry_after=30)
    release = occupy_all_slots(health, FileStore.coruscant)
    called = []
    thread, outcome = run_in_thread(health, FileStore.coruscant, lambda: called.append(True))

    time.sleep(0.1)
    health.mark_unavailable(FileStore.coruscant)
    thread.join(timeout=1)
    release.set()

    assert not thread.is_alive()
    assert isinstance(outcome.get('error'), FileStoreUnavailable)
    assert called == []


def test_stuck_threads_dont_pile_up(hang):
    health = FileStoreHealth(timeout=0.01, retry_after=0)
    for _ in range(MAX_PENDING):
        with pytest.raises(FileStoreUnavailable):
            health.run(FileStore.coruscant, hang)
    threads = threading.active_count()
    called = []

    with pytest.raises(FileStoreUnavailable):
        health.run(FileStore.coruscant, lambda: called.append(True))

    assert called == []
    assert threading.active_count() == threads
