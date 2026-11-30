"""Small cross-process, OS-backed exclusive lock."""

import contextlib
import os
import time


class FileLock:
    """A non-blocking lock released automatically when its process exits.

    The file remains on disk after release; its contents are diagnostic only.
    Lock ownership is determined by the OS, never by a stale PID value.
    """

    def __init__(self, path):
        self.path = str(path)
        self._file = None

    def acquire(self, *, write_pid=True) -> bool:
        if self._file is not None:
            return True
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        handle = open(self.path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0, os.SEEK_END)
                if handle.tell() == 0:
                    # Two processes can observe an empty lock file together. If
                    # the other process already locked it, skip initialization
                    # and let the nonblocking lock attempt decide ownership.
                    try:
                        handle.write(b"\0")
                        handle.flush()
                    except OSError:
                        # Another handle owns the byte range or file.
                        pass
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            if write_pid:
                handle.seek(0)
                handle.truncate()
                handle.write(str(os.getpid()).encode("ascii"))
                handle.flush()
            self._file = handle
            return True
        except (OSError, ValueError):
            with contextlib.suppress(OSError):
                handle.close()
            return False

    def release(self) -> None:
        handle, self._file = self._file, None
        if handle is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()

    @classmethod
    def is_held(cls, path) -> bool:
        probe = cls(path)
        if probe.acquire(write_pid=False):
            probe.release()
            return False
        return True


@contextlib.contextmanager
def exclusive_lock(path, *, write_pid=True, timeout=0.0):
    lock = FileLock(path)
    deadline = time.monotonic() + max(0.0, timeout)
    while not lock.acquire(write_pid=write_pid):
        if time.monotonic() >= deadline:
            raise BlockingIOError(f"lock is held: {path}")
        time.sleep(0.05)
    try:
        yield lock
    finally:
        lock.release()
