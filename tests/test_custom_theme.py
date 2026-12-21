"""Custom theme colors (core/custom_theme.py): the no-JS form, the page's style rule,
backups, and parity with static/custom-theme.js."""
import re
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

from app import app
from core import backup, custom_theme
from tests.test_noscript import _noscript

STATIC = Path(__file__).resolve().parent.parent / 'static'
COLORS = {**custom_theme.DEFAULT, 'bg': '#fafafa', 'ac': '#aa00ff'}


@pytest.fixture
def client():
    app.config['TESTING'] = True
    with app.test_client() as c:
        c.environ_base = {'HTTP_SEC_FETCH_SITE': 'same-origin'}
        yield c


def _form(colors, theme='custom'):
    return {'theme': theme, **{f'ct_{k}': v for k, v in colors.items()}}


class TestNormalize:
    def test_fills_missing_and_invalid_colors_from_the_default(self):
        out = custom_theme.normalize({'bg': '#FFFFFF', 'tx': 'red', 'ac': '#12345'})
        assert out == {**custom_theme.DEFAULT, 'bg': '#ffffff'}

    @pytest.mark.parametrize('bad', [None, 'x', [], {}, {'bg': 'nope'}])
    def test_rejects_values_without_a_valid_color(self, bad):
        assert custom_theme.normalize(bad) is None

    def test_light_background_gets_light_shadows(self):
        assert '--shadow-card' in custom_theme.css_vars(COLORS)
        assert '--shadow-card' not in custom_theme.css_vars(custom_theme.DEFAULT)
        assert custom_theme.css_vars(COLORS)['--hdr-bg'] == 'rgba(250,250,250,.92)'


def test_noscript_form_saves_colors_and_page_applies_them(client):
    resp = client.post('/settings', data=_form(COLORS))
    assert any(c.startswith('ns_custom_theme=fafafa-') for c in resp.headers.getlist('Set-Cookie'))
    html = client.get('/settings').get_data(as_text=True)
    assert '<body class="theme-custom' in html
    assert 'body.theme-custom{--bg:#fafafa;' in html and '--ac:#aa00ff' in html
    page = BeautifulSoup(_noscript(client.get('/settings')), 'html.parser')
    assert page.find('input', attrs={'name': 'ct_ac'})['value'] == '#aa00ff'
    assert page.find('details', class_='ns-custom-theme').has_attr('open')


def test_colors_are_kept_but_unused_with_another_theme(client):
    client.post('/settings', data=_form(COLORS))
    resp = client.post('/settings', data=_form(custom_theme.DEFAULT, theme='light'))
    assert not any('ns_custom_theme' in c for c in resp.headers.getlist('Set-Cookie'))
    html = client.get('/settings').get_data(as_text=True)
    assert 'body.theme-custom{' not in html
    assert BeautifulSoup(_noscript(client.get('/settings')), 'html.parser').find('input', attrs={'name': 'ct_bg'})['value'] == '#fafafa'


def test_reset_clears_colors(client):
    client.post('/settings', data=_form(COLORS))
    resp = client.post('/settings', data={'reset': '1'})
    assert any(c.startswith('ns_custom_theme=;') for c in resp.headers.getlist('Set-Cookie'))


def test_tampered_cookie_falls_back_to_default(client):
    client.set_cookie('ns_theme', 'custom')
    client.set_cookie('ns_custom_theme', 'zz;}body{display:none')
    html = client.get('/settings').get_data(as_text=True)
    assert 'body.theme-custom{--bg:#0c0c0c;' in html and 'body{display' not in html


def test_backup_round_trips_custom_colors(client):
    client.post('/settings', data=_form(COLORS))
    link = BeautifulSoup(_noscript(client.get('/settings')), 'html.parser').find('input', attrs={'readonly': True})['value']
    assert backup.decode(link)['settings']['customTheme'] == COLORS
    with app.test_client() as other:
        other.environ_base = {'HTTP_SEC_FETCH_SITE': 'same-origin'}
        other.post('/settings/restore', data={'data': link})
        assert 'body.theme-custom{--bg:#fafafa;' in other.get('/').get_data(as_text=True)


def test_backup_without_custom_colors_leaves_them_alone(client):
    code = backup.encode({'v': 1, 'settings': {'theme': 'light', 'customTheme': 'nope'}})
    resp = client.post('/settings/restore', data={'data': code})
    assert not any('ns_custom_theme' in c for c in resp.headers.getlist('Set-Cookie'))
    link = BeautifulSoup(_noscript(client.get('/settings')), 'html.parser').find('input', attrs={'readonly': True})['value']
    assert 'customTheme' not in backup.decode(link)['settings']


def test_js_mirrors_colors_and_defaults():
    js = (STATIC / 'custom-theme.js').read_text()
    assert re.findall(r"\['(\w+)', '([^']+)'\]", js) == list(custom_theme.COLORS)
    assert re.findall(r"'(#[0-9a-f]{6})'", js) == list(custom_theme.DEFAULT.values())
    root = re.search(r':root \{(.*?)\}', (STATIC / 'css' / 'base.css').read_text(), re.S).group(1)
    for key, color in custom_theme.DEFAULT.items():
        assert re.search(rf'--{key}:\s*{color}\b', root), key
