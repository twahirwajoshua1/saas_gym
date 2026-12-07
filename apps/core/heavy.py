"""
Big files: only a few are built at the same moment.

PDF and Excel reports are built whole in memory before they are sent. Measured
on the gym report at its limit (two lists of 20,000 rows): the PDF takes about
370 MB and 40 seconds of one processor, the Excel file about 45 MB and a
second. On a server shared with another application, a handful of PDFs at once
could take gigabytes.

So the server builds at most HEAVY_FILES_AT_ONCE of them at a time. Anybody
else waits up to HEAVY_FILES_WAIT_SECONDS for a turn, which is usually enough;
past that they see a page asking them to try again in a minute, instead of the
server slowing to a crawl for everybody.

This works because the server runs one process with several threads
(waitress). Running several processes would give each its own allowance.
"""

import threading
from contextlib import contextmanager

from django.conf import settings
from django.shortcuts import render


class Busy(Exception):
    """Every slot for big files is taken and the wait ran out."""


_slots: threading.BoundedSemaphore | None = None
_slots_size: int | None = None
_guard = threading.Lock()


def _get_slots() -> threading.BoundedSemaphore:
    """The shared allowance, made on first use from the current settings."""
    global _slots, _slots_size
    size = max(1, settings.HEAVY_FILES_AT_ONCE)
    with _guard:
        if _slots is None or _slots_size != size:
            _slots = threading.BoundedSemaphore(size)
            _slots_size = size
        return _slots


@contextmanager
def big_file():
    """
    Hold one of the slots while a big file is built. The slot is given back
    when the block ends, even if building the file fails.
    """
    slots = _get_slots()
    if not slots.acquire(timeout=settings.HEAVY_FILES_WAIT_SECONDS):
        raise Busy
    try:
        yield
    finally:
        slots.release()


class BusyMiddleware:
    """Shows a polite "try again in a minute" page when the slots are full."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        if not isinstance(exception, Busy):
            return None
        response = render(request, "core/busy.html", status=503)
        response["Retry-After"] = "60"
        return response
