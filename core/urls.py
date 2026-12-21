"""URL safety checks: same-site redirect targets and the host an outbound fetch would hit."""
import re
from urllib.parse import urlsplit

import idna


def safe_next(raw):
    """Only ever redirect back to a same-site path."""
    if not raw or not raw.startswith('/') or raw.startswith('//') or '\\' in raw:
        return '/'
    return raw


_URL_BAD_CHARS_RE = re.compile(r'[\x00-\x20\x7f\\]')
# An authority every URL parser reads the same way: host characters only (or a bracketed
# IPv6 address) and an optional numeric port. No userinfo, percent-escapes or other delimiters.
_PLAIN_NETLOC_RE = re.compile(r'(?:[\w.-]+|\[[0-9A-Fa-f:.]+\])(?::[0-9]{1,5})?')


def _idna_host(host):
    """`host` lowercase, non-ASCII names punycoded (the same encoding urllib3 used). Raises
    ValueError for a name IDNA can't encode."""
    host = host.lower()
    if host.isascii():
        return host
    try:
        return idna.encode(host, strict=True, std3_rules=True).decode('ascii')
    except idna.IDNAError as e:
        raise ValueError(str(e)) from e


def checked_url_host(url, schemes=('http', 'https')):
    """The lowercase ASCII host an outbound fetch of `url` would actually connect to
    (punycode for an internationalized name), or None if the URL is malformed or ambiguous.
    Use this, not urlparse().hostname, before checking a host against an allowlist: URL
    parsers can disagree about the host, e.g. "http://127.0.0.1\\@i.redd.it/" is i.redd.it
    to urlparse but 127.0.0.1 to urllib3 and curl. Rejects backslashes, whitespace/control
    chars and userinfo, and requires an authority of nothing but a host and a numeric port,
    which leaves no room for parsers to differ."""
    if not isinstance(url, str) or not url or _URL_BAD_CHARS_RE.search(url):
        return None
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        _ = parsed.port   # raises ValueError on a malformed port
        host = host and _idna_host(host)
    except ValueError:
        return None
    if parsed.scheme not in schemes or not host or not _PLAIN_NETLOC_RE.fullmatch(parsed.netloc):
        return None
    return host
