"""JSON parsing and writing with jiter, falling back to the stdlib for the rare input jiter
rejects: nesting past 200 levels (a very deep comment thread) and lone surrogates.

Importing this also points curl_cffi's `resp.json()` at `loads`, so upstream responses are
parsed the same way."""
import json

import jiter
from curl_cffi.requests import models as curl_models


def loads(data):
    """Parse str or bytes. Raises a ValueError on invalid JSON."""
    try:
        return jiter.from_json(data.encode() if isinstance(data, str) else data)
    except ValueError:
        return json.loads(data)


def dumps(obj, default=None):
    """`obj` as compact JSON bytes. NaN and infinity raise: browsers can't parse them."""
    try:
        return jiter.to_json(obj, fallback=default, allow_inf_nan=False)
    except (UnicodeEncodeError, RecursionError):
        return json.dumps(obj, default=default, separators=(',', ':'), allow_nan=False).encode()


curl_models.loads = loads
