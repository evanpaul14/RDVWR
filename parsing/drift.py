"""Notice when Reddit changes the shape of what it sends.

The parsers fill in a default for every missing field, so a renamed or dropped field
doesn't raise: it turns into empty titles, zero scores or dates in 1970. Each parser
calls note() with the raw item and the fields that item always has while the schema is
intact; drift_status() (shown in /healthz) reports, per source, how often each field came
back missing over the last hour, and drift_warnings() names the fields missing from most
items. A field that is legitimately empty now and then (a deleted author) stays well under
the threshold."""
import threading
import time
from collections import Counter

WINDOW_SECS = 3600
BUCKET_SECS = 600     # counts are kept in 10-minute buckets, dropped once outside the window
MIN_SEEN = 20         # don't judge a source on fewer items than this
WARN_RATIO = 0.5      # warn when a field is missing from at least this share of items

_lock = threading.Lock()
_buckets = {}         # source -> [[bucket start, seen, Counter(missing field)], ...]


def _absent(item, field):
    return not isinstance(item, dict) or item.get(field) is None


def note(source, item, fields):
    """Count one `item` from `source`, and which of `fields` it lacks (absent or None)."""
    missing = [f for f in fields if _absent(item, f)]
    now = time.monotonic()
    start = now - now % BUCKET_SECS
    with _lock:
        buckets = _buckets.setdefault(source, [])
        if not buckets or buckets[-1][0] != start:
            buckets.append([start, 0, Counter()])
            buckets[:] = [b for b in buckets if now - b[0] < WINDOW_SECS + BUCKET_SECS]
        bucket = buckets[-1]
        bucket[1] += 1
        bucket[2].update(missing)


def drift_status():
    """{source: {"seen": n, "missing": {field: n}}} over the last hour."""
    now = time.monotonic()
    out = {}
    with _lock:
        for source, buckets in _buckets.items():
            live = [b for b in buckets if now - b[0] < WINDOW_SECS + BUCKET_SECS]
            seen = sum(b[1] for b in live)
            if not seen:
                continue
            missing = Counter()
            for b in live:
                missing.update(b[2])
            out[source] = {"seen": seen, "missing": dict(sorted(missing.items()))}
    return out


def drift_warnings(status=None):
    """One line per source whose items mostly lack a field they should always have."""
    warnings = []
    for source, s in sorted((status if status is not None else drift_status()).items()):
        if s["seen"] < MIN_SEEN:
            continue
        gone = [f for f, n in s["missing"].items() if n / s["seen"] >= WARN_RATIO]
        if gone:
            warnings.append(f"{source}: {', '.join(gone)} missing from most of the last "
                            f"{s['seen']} items (did Reddit change its API?)")
    return warnings


def reset():
    """Forget all counts (tests)."""
    with _lock:
        _buckets.clear()
