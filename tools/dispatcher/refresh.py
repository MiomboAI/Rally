"""Private per-provider publication, exclusive collection and joined placement checks."""
from __future__ import annotations

from contextlib import contextmanager, ExitStack
import fcntl
import json
import os
import platform
import stat
import threading
import time
import uuid

from . import mailbox, meter


def _roster(fd, name):
    stream = os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), "rb")
    info = os.fstat(stream.fileno())
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid()
            or info.st_mode & 0o077 or info.st_size > 1024 * 1024):
        stream.close()
        raise ValueError("Expected a private worker roster.")
    return stream


def saved(fd, name):
    with _roster(fd, name) as roster:
        return json.loads(roster.read(1024 * 1024 + 1))


@contextmanager
def locked(directory, *, roster=None, wait_seconds=0):
    """The watcher locks the directory. A second provider can lock the roster independently."""
    if directory.resolve() != directory:
        raise ValueError("Use a private directory without redirections.")
    with ExitStack() as stack:
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        stack.callback(os.close, fd)
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError("Collection requires an owned private roster directory (0700).")
        lock = fd if roster is None else stack.enter_context(_roster(fd, roster))
        deadline = time.monotonic() + wait_seconds if wait_seconds else None
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                remaining = deadline - time.monotonic() if deadline is not None else 0
                if remaining > 0:
                    time.sleep(min(0.1, remaining))
                    if time.monotonic() < deadline:
                        continue
                raise ValueError("Another collector is using this directory.") from None
        if wait_seconds:
            current = directory.lstat()
            if (directory.resolve() != directory or not os.path.samestat(info, current)
                    or current.st_uid != os.geteuid() or current.st_mode & 0o077):
                raise ValueError("Collector directory changed while waiting.")
        yield fd


def publish(fd, name, pool_id, data):
    """Replace only this collector's own private observation."""
    try:
        previous = mailbox.read(fd, name, mailbox.MAX_REQUEST)
    except FileNotFoundError:
        mailbox.publish(fd, name, data, mailbox.MAX_REQUEST)
    else:
        if not isinstance(previous, dict) or previous.get("source") != data["source"] or set(previous.get("pools", {})) != {pool_id}:
            raise ValueError("The collector path is occupied by another file.")
        temp = ".meter-" + uuid.uuid4().hex
        mailbox.publish(fd, temp, data, mailbox.MAX_REQUEST)
        os.replace(temp, name, src_dir_fd=fd, dst_dir_fd=fd)
        os.fsync(fd)


class DemandRefresh:
    """Join one bounded local refresh on placement for an opted-in account."""

    success_delay = 5

    def __init__(self, config, config_path, wake, *, harness, pool_key):
        self.harness, self.pool_key = harness, pool_key
        self.config, self.path, self.wake = config, config_path, wake
        self.lock, self.pending = threading.Lock(), None
        self.retry, self.delay = 0, 5

    def enabled(self):
        return self.path and self.config.get(self.pool_key) and platform.system() == "Linux"

    def collect(self):
        raise NotImplementedError

    def retryable(self, denied):
        return denied["reason"].startswith(("active login observation", "active login or quota"))

    def _attempt(self, event):
        success = False
        try:
            success = self.collect()
        except (OSError, ValueError, KeyError, AttributeError, TypeError, OverflowError, RuntimeError):
            pass  # Watcher owns the lock, opt-in changed or observation failed.
        finally:
            with self.lock:
                self.retry = time.monotonic() + (self.success_delay if success else self.delay)
                self.delay = 5 if success else min(60, self.delay * 2)
                self.pending = None
                event.set()
            self.wake.set()

    def _join(self):
        with self.lock:
            if self.pending is None and time.monotonic() >= self.retry:
                event = threading.Event()
                self.pending = event
                try:
                    threading.Thread(target=self._attempt, args=(event,), daemon=True).start()
                except RuntimeError:
                    self.pending = None
                    self.retry = time.monotonic() + 5
            return self.pending

    def refresh_after(self):
        """Receiver cooldown only. A scheduled collector can publish sooner."""
        with self.lock:
            remaining = self.retry - time.monotonic()
            if self.pending is None and remaining > 0:
                return {self.harness: time.time() + remaining}
        return {}

    def _read(self):
        pool = self.config[self.pool_key]
        try:
            row = meter.configured(self.config, pool, self.config["node"]["ttl"], include_quota=True)
            return row, None
        except meter.PoolUnavailable as exc:
            denied = dict(id=pool, declared_for=self.harness, harness=self.harness, reason=exc.reason, **exc.quota)
            for key in ("model", "provider", "until", "local_limit"):
                if getattr(exc, key):
                    denied[key] = getattr(exc, key)
            return None, denied
        except (OSError, ValueError, KeyError, AttributeError, TypeError, OverflowError, RecursionError):
            return None, dict(id=pool, declared_for=self.harness, harness=self.harness,
                              reason="unverified provider evidence")

    def snapshot(self, report, name, *, timeout=1):
        """Replace just this meter in a private copy, keeping the original host probe and its age."""
        sample = report.get("samples", {}).get(name, {})
        if not self.enabled() or "pools" not in sample or sample.get("error"):
            return report
        row, denied = self._read()
        if denied and self.retryable(denied):
            event = self._join()
            completed = event is None or event.wait(timeout)
            # A concurrent refresh can publish and enter cooldown between
            # the first read and _join, leaving no pending event to wait on.
            row, denied = self._read()
            if not completed and denied and denied["reason"].startswith("active login "):
                denied["reason"] = "active login refresh pending"
        pool = self.config[self.pool_key]
        available = {k: v for k, v in sample["pools"].items() if k != pool}
        unavailable = [p for p in sample.get("unavailable_pools", ()) if p.get("id") != pool]
        if row:
            available[pool] = row
        else:
            unavailable.append(denied)
        cooldowns = dict(sample.get("provider_refresh_after", {}))
        cooldowns.pop(self.harness, None)
        if denied:
            cooldowns.update(self.refresh_after())
        current = dict(sample, pools=available, unavailable_pools=unavailable, provider_refresh_after=cooldowns)
        current.pop("pool", None)
        if available:
            current["pool"] = next(iter(available.values()))
        return dict(report, samples={**report["samples"], name: current})
