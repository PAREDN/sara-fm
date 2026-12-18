"""v0.9.216 (PAREDN): one radio shared by two modems -- SARA FM and the
VerityRF that BPQ32 starts, on a PAREDN gateway. Neither hears the other
while it transmits (the radio is on transmit), so each takes this lock from
before it keys until after it releases. It is an OS file lock on a file both
name the same (VerityRF's ptt.radio_lock): Windows LockFileEx-style byte
locks (msvcrt) / flock elsewhere -- exactly what VerityRF's Rust File::lock
takes, so the two exclude each other. The OS drops it when a process ends,
so a crashed modem never leaves the radio locked."""

import os
import sys
import time

# The longest wait for the other modem before transmitting anyway, s
# (VerityRF's radio_lock::WAIT_MAX).
WAIT_MAX_S = 15.0
DEFAULT_NAME = "PAREDN-RADIO"


def lock_dir() -> str:
    if sys.platform.startswith("win"):
        return os.path.join(os.environ.get("ProgramData") or r"C:\ProgramData", "PAREDN")
    return "/tmp"


def lock_path(setting: str):
    """"" -> None; a bare name -> <lock_dir>/<name>.lock; else a path."""
    s = (setting or "").strip()
    if not s:
        return None
    if "/" in s or "\\" in s:
        return s
    return os.path.join(lock_dir(), s + ".lock")


if sys.platform.startswith("win"):
    import msvcrt

    def _try(fd) -> bool:
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False

    def _unlock(fd):
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _try(fd) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def _unlock(fd):
        fcntl.flock(fd, fcntl.LOCK_UN)


class RadioLock:
    """hold() before keying, release() after the release went out."""

    def __init__(self, setting: str = "", log=None):
        self.path = lock_path(setting)
        self.log = log
        self._fd = None
        self.waited = 0.0

    @property
    def enabled(self) -> bool:
        return self.path is not None

    @property
    def held(self) -> bool:
        return self._fd is not None

    def hold(self, wait_max: float = WAIT_MAX_S) -> bool:
        """Take it, waiting up to wait_max s. False (off, not got in time, or
        the file can't be opened): the caller transmits anyway."""
        self.waited = 0.0
        if self.path is None or self._fd is not None:
            return self._fd is not None
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o666)
        except OSError as e:
            self._note(f"radio lock: can't open {self.path} ({e}) -- transmitting without it")
            return False
        t0 = time.monotonic()
        while True:
            if _try(fd):
                self._fd = fd
                self.waited = time.monotonic() - t0
                if self.waited > 0.3:
                    self._note(f"radio lock: waited {self.waited:.1f} s for the other modem")
                return True
            if time.monotonic() - t0 >= wait_max:
                os.close(fd)
                self.waited = time.monotonic() - t0
                self._note("radio lock: the other modem kept the radio too long -- transmitting anyway")
                return False
            time.sleep(0.02)

    def release(self):
        fd, self._fd = self._fd, None
        if fd is None:
            return
        try:
            _unlock(fd)
        except OSError:
            pass
        try:
            os.close(fd)
        except OSError:
            pass

    def _note(self, text):
        if self.log:
            try:
                self.log(text)
            except Exception:
                pass
