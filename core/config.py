"""Every deployment setting read from the environment, in one place.

Read once at import time. Modules import the values they need from here (e.g.
`from core.config import DISABLE_DOWNLOADS`), so tests can still patch the name on the
module that uses it. This module imports nothing from the project, so anything can import it.

Not here: the standard proxy variables (ALL_PROXY / HTTP(S)_PROXY, read by reddit/client.py
the way curl and requests read them) and GITHUB_DISPATCH_TOKEN (read per call in
gql/client.py)."""
import logging
import os

log = logging.getLogger(__name__)

_TRUTHY = ('1', 'true', 'yes', 'on')
_FALSY = ('0', 'false', 'no', 'off')


def bool_env(name, default):
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in _TRUTHY


def enum_env(name, default, allowed):
    raw = os.environ.get(name, '').strip()
    if not raw:
        return default
    if raw in allowed:
        return raw
    log.warning("Ignoring invalid %s=%r (expected one of %s)", name, raw, ', '.join(sorted(allowed)))
    return default


def int_env(name, default):
    try:
        return max(0, int(os.environ.get(name, default)))
    except ValueError:
        log.warning("Ignoring invalid %s=%r (expected a whole number)", name, os.environ.get(name))
        return default


# ── Allowed values for sorts, time windows and display settings ──────────────────
FEED_SORTS    = {'best', 'hot', 'new', 'top', 'rising', 'controversial'}
SUB_SORTS     = FEED_SORTS - {'best'}   # sorts offered as a per-visitor default
TIME_FILTERS  = {"hour", "day", "week", "month", "year", "all"}
COMMENT_SORTS = {'confidence', 'top', 'new', 'controversial', 'old', 'qa'}
SEARCH_SORTS  = {'relevance', 'hot', 'top', 'new'}
THEME_CHOICES = (  # (value, label) in menu order; static/themes.js mirrors it, static/style.css styles each
    ('system', 'System default'),
    ('dark', 'Dark'),
    ('light', 'Light'),
    ('black', 'Black'),
    ('dracula', 'Dracula'),
    ('nord', 'Nord'),
    ('gruvboxdark', 'Gruvbox Dark'),
    ('gruvboxlight', 'Gruvbox Light'),
    ('tokyonight', 'Tokyo Night'),
    ('icebergdark', 'Iceberg Dark'),
    ('doomone', 'Doom One'),
    ('laserwave', 'Laserwave'),
    ('violet', 'Violet'),
    ('gold', 'Gold'),
    ('rosebox', 'Rosebox'),
    ('custom', 'Custom'),  # the visitor's own colors (core/custom_theme.py), not a style.css class
)
THEMES        = {value for value, _ in THEME_CHOICES}
LAYOUTS       = {'card', 'compact', 'minimal'}

# r/popular regions Reddit applies (its `geo_filter`; it answers any other code with the US
# feed), in menu order; static/regions.js mirrors it. '' sends none, so Reddit picks the
# region from the server's IP.
_US_STATES = (
    ('AL', 'Alabama'), ('AK', 'Alaska'), ('AZ', 'Arizona'), ('AR', 'Arkansas'), ('CA', 'California'),
    ('CO', 'Colorado'), ('CT', 'Connecticut'), ('DE', 'Delaware'), ('DC', 'District of Columbia'),
    ('FL', 'Florida'), ('GA', 'Georgia'), ('HI', 'Hawaii'), ('ID', 'Idaho'), ('IL', 'Illinois'),
    ('IN', 'Indiana'), ('IA', 'Iowa'), ('KS', 'Kansas'), ('KY', 'Kentucky'), ('LA', 'Louisiana'),
    ('ME', 'Maine'), ('MD', 'Maryland'), ('MA', 'Massachusetts'), ('MI', 'Michigan'), ('MN', 'Minnesota'),
    ('MS', 'Mississippi'), ('MO', 'Missouri'), ('MT', 'Montana'), ('NE', 'Nebraska'), ('NV', 'Nevada'),
    ('NH', 'New Hampshire'), ('NJ', 'New Jersey'), ('NM', 'New Mexico'), ('NY', 'New York'),
    ('NC', 'North Carolina'), ('ND', 'North Dakota'), ('OH', 'Ohio'), ('OK', 'Oklahoma'), ('OR', 'Oregon'),
    ('PA', 'Pennsylvania'), ('RI', 'Rhode Island'), ('SC', 'South Carolina'), ('SD', 'South Dakota'),
    ('TN', 'Tennessee'), ('TX', 'Texas'), ('UT', 'Utah'), ('VT', 'Vermont'), ('VA', 'Virginia'),
    ('WA', 'Washington'), ('WV', 'West Virginia'), ('WI', 'Wisconsin'), ('WY', 'Wyoming'),
)
POPULAR_REGION_CHOICES = (
    ('', 'Automatic (server location)'),
    ('GLOBAL', 'Everywhere'),
    ('AR', 'Argentina'), ('AU', 'Australia'), ('BG', 'Bulgaria'), ('CA', 'Canada'), ('CL', 'Chile'),
    ('CO', 'Colombia'), ('HR', 'Croatia'), ('CZ', 'Czech Republic'), ('FI', 'Finland'), ('FR', 'France'),
    ('DE', 'Germany'), ('GR', 'Greece'), ('HU', 'Hungary'), ('IS', 'Iceland'), ('IN', 'India'),
    ('IE', 'Ireland'), ('IT', 'Italy'), ('JP', 'Japan'), ('MY', 'Malaysia'), ('MX', 'Mexico'),
    ('NZ', 'New Zealand'), ('PH', 'Philippines'), ('PL', 'Poland'), ('PT', 'Portugal'),
    ('PR', 'Puerto Rico'), ('RO', 'Romania'), ('RS', 'Serbia'), ('SG', 'Singapore'), ('ES', 'Spain'),
    ('SE', 'Sweden'), ('TW', 'Taiwan'), ('TH', 'Thailand'), ('TR', 'Turkey'), ('GB', 'United Kingdom'),
    ('US', 'United States'),
    *((f'US_{code}', f'United States: {name}') for code, name in _US_STATES),
)
POPULAR_REGIONS = {value for value, _ in POPULAR_REGION_CHOICES}


# ── Serving ──────────────────────────────────────────────────────────────────────
# Serve under a URL prefix (e.g. /rdvwr) behind a proxy that strips it; see core/base_path.py.
BASE_PATH = os.environ.get('BASE_PATH', '').strip().strip('/')
# Route Reddit/Imgur media through /api/m/ instead of letting the browser hit the CDNs.
PROXY_MEDIA = os.environ.get('PROXY_MEDIA', '0') == '1'
# Let browsers fetch Reddit video segments from v.redd.it itself instead of through this server:
# faster when the link to the server is the slow part (a VPN, Tailscale, a home upload), at the
# cost of the CDN seeing the visitor's IP. PROXY_MEDIA promises the opposite, so it wins.
DIRECT_VIDEO = bool_env('DIRECT_VIDEO', False) and not PROXY_MEDIA
# Share cache and rate-limit state across processes through Redis; unset keeps it in-process.
REDIS_URL = os.environ.get('REDIS_URL', '').strip()

# What the running build is, for /healthz. The Docker image has no .git, so the build passes
# `git describe` and the short commit in (see the Dockerfile ARGs); both stay empty otherwise.
APP_BUILD = os.environ.get('APP_BUILD', '').strip()
APP_COMMIT = os.environ.get('APP_COMMIT', '').strip()
# Requests per client IP per minute (0 turns the bucket off); see core/ratelimit.py.
RATE_LIMIT = int_env('RATE_LIMIT', 600)
RATE_LIMIT_DOWNLOADS = int_env('RATE_LIMIT_DOWNLOADS', 20)
# ffmpeg merges /api/download/reddit-video runs at once per process; more get a 503.
FFMPEG_MAX_JOBS = max(1, int_env('FFMPEG_MAX_JOBS', 2))


# ── Features ─────────────────────────────────────────────────────────────────────
DISABLE_DOWNLOADS = bool_env('DISABLE_DOWNLOADS', False)
DISABLE_NSFW = bool_env('DISABLE_NSFW', False)
# Personalized (cookie-backed) home feed is on by default; set to disable it entirely —
# the frontend hides the Reddit-cookies settings UI and /api/home ignores any cookie sent.
DISABLE_PERSONALIZED_HOME = bool_env('RDVWR_DISABLE_PERSONALIZED_HOME', False)
# Deployer opt-in for the search "only NSFW" checkbox: off by default, and while it's off the
# settings panel doesn't offer the toggle either. When on, the toggle appears and defaults on.
NSFW_ONLY_SEARCH = bool_env('RDVWR_ENABLE_NSFW_ONLY_SEARCH', False)
IMGUR_CLIENT_ID = os.environ.get('IMGUR_CLIENT_ID', '')


# ── Reddit access ────────────────────────────────────────────────────────────────
# Android device-token OAuth; on unless explicitly turned off.
REDDIT_OAUTH = os.environ.get('REDDIT_OAUTH', '1').strip().lower() not in _FALSY
# Optional local account login (reddit/login.py) and where its cookies are stored.
REDDIT_LOGIN = bool_env('REDDIT_LOGIN', False)
REDDIT_LOGIN_FILE = os.environ.get('REDDIT_LOGIN_FILE') or os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), '.reddit_login.json')
# Where the language detector's unpacked model is cached (core/langmodel.py): ~70 MB,
# written once per py3langid version and memory-mapped from then on.
LANG_MODEL_CACHE_DIR = os.environ.get('LANG_MODEL_CACHE_DIR') or os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), '.cache')
# Passphrase that lets the owner use the logged-in account from any device (reddit/owner.py).
REDDIT_LOGIN_OWNER_KEY = os.environ.get('REDDIT_LOGIN_OWNER_KEY', '').strip()


# ── Default visitor settings ─────────────────────────────────────────────────────
# Deployer-configurable defaults for the client-side settings a visitor would otherwise
# only get from settings.js's own DEFAULTS. Each maps to the matching key in that file's
# DEFAULTS object; anything a visitor changes in the settings panel is saved to their own
# localStorage and always wins over these (see settings.js _load()). `redditCookies` isn't
# here since it's a per-visitor credential, not a deployment-wide default.
DEFAULT_SETTINGS = {
    'theme':             enum_env('RDVWR_DEFAULT_THEME', 'dark', THEMES),
    'layout':            enum_env('RDVWR_DEFAULT_LAYOUT', 'card', LAYOUTS),
    'subSort':           enum_env('RDVWR_DEFAULT_SUB_SORT', 'hot', SUB_SORTS),
    'subTime':           enum_env('RDVWR_DEFAULT_SUB_TIME', 'day', TIME_FILTERS),
    'commentSort':       enum_env('RDVWR_DEFAULT_COMMENT_SORT', 'confidence', COMMENT_SORTS),
    'homeFeed':          enum_env('RDVWR_DEFAULT_HOME_FEED', 'personalized', {'personalized', 'subscribed', 'popular'}),
    'popularRegion':     enum_env('RDVWR_DEFAULT_POPULAR_REGION', '', POPULAR_REGIONS),
    'personalizedHome':  bool_env('RDVWR_DEFAULT_PERSONALIZED_HOME', True),
    'pagination':        bool_env('RDVWR_DEFAULT_PAGINATION', False),
    'showAvatars':       bool_env('RDVWR_DEFAULT_SHOW_AVATARS', False),
    'showAwards':        bool_env('RDVWR_DEFAULT_SHOW_AWARDS', True),
    'showCommentReddit': bool_env('RDVWR_DEFAULT_SHOW_COMMENT_REDDIT', False),
    'showBanners':       bool_env('RDVWR_DEFAULT_SHOW_BANNERS', False),
    'linkExternalMedia': bool_env('RDVWR_DEFAULT_LINK_EXTERNAL_MEDIA', False),
    'translateButton':   enum_env('RDVWR_DEFAULT_TRANSLATE_BUTTON', 'auto', {'auto', 'always', 'never'}),
    'nsfwBlur':          bool_env('RDVWR_DEFAULT_NSFW_BLUR', False),
    'nsfwHide':          bool_env('RDVWR_DEFAULT_NSFW_HIDE', False),
    'nsfwSearchHide':    bool_env('RDVWR_DEFAULT_NSFW_SEARCH_HIDE', False),
    'nsfwOnlySearch':    NSFW_ONLY_SEARCH,
    'markRead':          bool_env('RDVWR_DEFAULT_MARK_READ', True),
    'hideReadHome':      bool_env('RDVWR_DEFAULT_HIDE_READ_HOME', False),
    'hideReadSub':       bool_env('RDVWR_DEFAULT_HIDE_READ_SUB', False),
}
