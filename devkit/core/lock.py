"""One command at a time on a router: a backup must not read what a deploy is writing."""

import contextlib
import fcntl
import re

from devkit.core.config import UserError


@contextlib.contextmanager
def only_one(settings, router):
    """The lock is by address, because two names may mean the same router."""
    address = router.host.split("@")[-1]
    path = settings.workspace / "locks" / re.sub(r"[^A-Za-z0-9.-]", "_", address)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise UserError(f"another deploy or backup of {router.name} is running; wait until it ends") from None
        yield
