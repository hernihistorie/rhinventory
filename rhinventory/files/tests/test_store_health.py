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
