"""Observe the running asyncio loop without relying on it to report stalls."""

import asyncio
import sys
import threading
import time
from contextlib import contextmanager


def _stack(thread_id):
    # Only code locations. Do not fetch source lines, arguments or locals.
    frame = sys._current_frames()[thread_id]
    lines = []
    while frame is not None and len(lines) < 64:
        code = frame.f_code
        lines.append(f"  {code.co_filename}:{frame.f_lineno} in {code.co_name}")
        frame = frame.f_back
    return "\n".join(reversed(lines))


@contextmanager
def monitor_event_loop(logger, *, interval=1.0, warn=0.5, stall=3.0, repeat=10.0):
    """Sample a stalled loop from a separate thread until its next heartbeat."""
    loop = asyncio.get_running_loop()
    thread_id = threading.get_ident()
    stopped = threading.Event()
    lock = threading.Lock()
    last = time.monotonic()
    next_sample = last + stall

    def heartbeat():
        nonlocal last, next_sample, timer
        with lock:
            now = time.monotonic()
            gap = now - last
            last = now
            next_sample = now + stall
        timer = loop.call_later(interval, heartbeat)
        lag = gap - interval
        if lag >= warn:
            logger.warning(
                "event_loop_recovered lag_ms=%.1f heartbeat_gap_ms=%.1f",
                lag * 1000, gap * 1000,
            )

    def watch():
        nonlocal next_sample
        while not stopped.wait(max(0, next_sample - time.monotonic())):
            with lock:
                now = time.monotonic()
                if now < next_sample:
                    continue
                gap = now - last
                next_sample = now + repeat
                stack = _stack(thread_id)
            logger.warning("event_loop_stalled heartbeat_gap_ms=%.1f\n%s", gap * 1000, stack)

    worker = threading.Thread(target=watch, name="vibeone-loop-watchdog", daemon=True)
    worker.start()
    # A startup record also confirms the deployed process loaded the monitor.
    try:
        timer = loop.call_later(interval, heartbeat)
        try:
            logger.info("event_loop_monitor started interval=%s warn=%s stall=%s repeat=%s",
                        interval, warn, stall, repeat)
            yield
        finally:
            timer.cancel()
    finally:
        stopped.set()
        worker.join(timeout=0.5)
