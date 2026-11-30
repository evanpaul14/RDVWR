"""The visitor's custom theme: their own colors for the theme's CSS variables, used
when the theme setting is 'custom'. static/custom-theme.js mirrors this file.

The JS app keeps the colors in settings.customTheme (localStorage); the no-JS UI keeps
them in one cookie as hex values joined by '-', in KEYS order. Both carry them in
settings backups as {"bg": "#rrggbb", ...} under "customTheme".
"""
import re
from flask import request
from core.ns_prefs import COOKIE_MAX_AGE

COOKIE = 'ns_custom_theme'

# (key, label) for each editable color; key is the CSS variable name without '--'.
COLORS = (
    ('bg', 'Background'),
    ('bg2', 'Cards'),
    ('bg3', 'Inputs and hover'),
    ('b', 'Borders'),
    ('b2', 'Strong borders'),
    ('tx', 'Text'),
    ('tx2', 'Secondary text'),
    ('tx3', 'Muted text'),
    ('ac', 'Accent'),
    ('acd', 'Accent background'),
    ('up', 'Upvotes'),
)
KEYS = tuple(key for key, _ in COLORS)
# The dark theme's colors (style.css :root), where a custom theme starts.
DEFAULT = dict(zip(KEYS, ('#0c0c0c', '#141414', '#1c1c1c', '#242424', '#2e2e2e',
                          '#e2e2e2', '#b0b0b0', '#878787', '#4a9eff', '#1a3a66', '#ff6b35')))

_HEX = re.compile(r'#[0-9a-f]{6}')


def _hex(value):
    value = value.strip().lower() if isinstance(value, str) else ''
    return value if _HEX.fullmatch(value) else None


def normalize(value):
    """Every color of a custom theme dict, missing or invalid ones taken from DEFAULT;
    None if `value` isn't a dict with at least one valid color."""
    if not isinstance(value, dict):
        return None
    colors = {key: _hex(value.get(key)) for key in KEYS}
    if not any(colors.values()):
        return None
    return {key: colors[key] or DEFAULT[key] for key in KEYS}


def _rgb(color):
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def is_light(color):
    r, g, b = _rgb(color)
    return (0.299 * r + 0.587 * g + 0.114 * b) / 255 > 0.5


def css_vars(colors):
    """The CSS custom properties for `colors`, including the ones derived from them."""
    r, g, b = _rgb(colors['bg'])
    out = {f'--{key}': colors[key] for key in KEYS}
    out['--hdr-bg'] = f'rgba({r},{g},{b},.92)'
    out['--pvhdr-bg'] = f'rgba({r},{g},{b},.95)'
    if is_light(colors['bg']):  # light themes' softer shadows (see body.theme-light)
        out['--shadow-card'] = '0 2px 10px rgba(0,0,0,.1)'
        out['--shadow-dropdown'] = '0 6px 18px rgba(0,0,0,.14)'
    return out


def style_rule(colors):
    return 'body.theme-custom{' + ';'.join(f'{k}:{v}' for k, v in css_vars(colors).items()) + '}'


def get():
    """The current request's custom theme colors (from the cookie), or None."""
    raw = request.cookies.get(COOKIE, '')
    parts = raw.split('-')
    if len(parts) != len(KEYS):
        return None
    return normalize({key: f'#{part}' for key, part in zip(KEYS, parts)})


def set_cookie(resp, colors):
    colors = normalize(colors)
    if colors is None:
        resp.delete_cookie(COOKIE)
        return
    resp.set_cookie(COOKIE, '-'.join(colors[key][1:] for key in KEYS), max_age=COOKIE_MAX_AGE, samesite='Lax')
