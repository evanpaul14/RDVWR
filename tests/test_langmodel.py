"""The memory-mapped language model cache classifies exactly like stock py3langid."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest

pytest.importorskip('py3langid')
from py3langid.langid import LanguageIdentifier, MODEL_FILE
from core import langmodel

TEXTS = [
    "Bonjour tout le monde, comment ça va aujourd'hui mes amis ?",
    'Das ist ein ziemlich langer Kommentar über Brot und andere Dinge',
    'Это довольно длинный комментарий о хлебе и других вещах, которые мне нравятся',
    'これは私が好きなパンや他のものについてのかなり長いコメントです',
    'Det här är en ganska lång kommentar om bröd och andra saker som jag gillar',
    'Ini adalah komentar yang cukup panjang tentang roti dan hal-hal lain',
    'idk man seems sketchy af tbh lmao ngl',
    'ESTO ES UN COMENTARIO EN MAYÚSCULAS SOBRE EL PAN',
    'Ovo je srpski tekst napisan latinicom o hlebu i drugim stvarima',
    '!!! ??? 123',
]


def test_cache_matches_stock_model(tmp_path):
    path = str(tmp_path / 'model.bin')
    langmodel.build(path)
    cached = langmodel.open_cache(path)
    stock = LanguageIdentifier.from_model_file(MODEL_FILE, norm_probs=True)
    for text in TEXTS:
        assert cached.classify(text) == stock.classify(text), text
        assert cached.rank(text)[:5] == stock.rank(text)[:5], text


def test_rejects_foreign_file(tmp_path):
    path = tmp_path / 'junk.bin'
    path.write_bytes(b'not a model' * 10)
    with pytest.raises(ValueError):
        langmodel.open_cache(str(path))


def test_load_falls_back_when_cache_unwritable(monkeypatch, tmp_path):
    blocker = tmp_path / 'file'
    blocker.write_text('')
    monkeypatch.setattr(langmodel, 'LANG_MODEL_CACHE_DIR', str(blocker / 'sub'))
    ident = langmodel.load()
    assert ident.classify(TEXTS[0])[0] == 'fr'
