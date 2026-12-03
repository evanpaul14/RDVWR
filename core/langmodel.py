"""py3langid's model as a memory-mapped cache file (see core/lang.py for why).

The file is written once per py3langid version, by a child process so the server never
holds the decompressed model in its own heap, and read back with mmap: the tables are
memoryviews/numpy arrays over the mapping, handed to py3langid's own LanguageIdentifier.

Layout: MAGIC, a little-endian uint32 header length, a JSON header (classes and where each
table sits), then the tables, each 64-byte aligned, in native byte order (part of the
file name, so a cache copied to another architecture is never misread).

`python -m core.langmodel OUT` writes the cache file to OUT."""
import importlib.util
import json
import logging
import mmap
import os
import subprocess
import sys

from core.config import LANG_MODEL_CACHE_DIR

log = logging.getLogger(__name__)

AVAILABLE = importlib.util.find_spec('py3langid') is not None
MAGIC = b'RDVLANG1'
_ALIGN = 64
_BUILD_TIMEOUT = 300
_PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def cache_path():
    """Where this py3langid version's cache file lives (it is rebuilt when the version
    or the bundled model changes)."""
    from importlib.metadata import version
    from py3langid.langid import MODEL_DIR, MODEL_FILE
    size = os.stat(MODEL_DIR / MODEL_FILE).st_size
    return os.path.join(LANG_MODEL_CACHE_DIR,
                        f'langid-{version("py3langid")}-{size}-{sys.byteorder}.bin')


def build(out_path):
    """Unpack the bundled model into the cache file at `out_path` (atomically)."""
    from array import array
    import numpy as np
    from py3langid.langid import MODEL_DIR, MODEL_FILE
    from py3langid.modelio import load_model

    ptc, pc, classes, nextmove, row, output = load_model(MODEL_DIR / MODEL_FILE)
    tables = {
        'nextmove': (nextmove.typecode, nextmove.tobytes()),
        # py3langid's own pre-shifted row offsets (LanguageIdentifier._rowbase)
        'rowbase': ('I', array('I', (r << 8 for r in row)).tobytes()),
        'row': (row.typecode, row.tobytes()),
        'out': ('i', array('i', output).tobytes()),
        'ptc': ('e', np.ascontiguousarray(ptc, dtype=np.float16).tobytes()),
        'pc': ('f', np.ascontiguousarray(pc, dtype=np.float32).tobytes()),
    }
    header = {'classes': classes, 'ptc_cols': int(ptc.shape[1]), 'tables': {}}
    # Offsets depend on the header's length, which depends on the offsets: lay out with
    # a generous fixed header area instead.
    header_area = _align(len(MAGIC) + 4 + len(json.dumps(header)) + 64 * len(tables) + 1024)
    offset = header_area
    for name, (typecode, data) in tables.items():
        header['tables'][name] = [offset, len(data), typecode]
        offset = _align(offset + len(data))
    head = json.dumps(header).encode()
    if len(MAGIC) + 4 + len(head) > header_area:
        raise ValueError('language model header does not fit')

    os.makedirs(os.path.dirname(out_path) or '.', exist_ok=True)
    tmp = f'{out_path}.{os.getpid()}.tmp'
    try:
        with open(tmp, 'wb') as f:
            f.write(MAGIC + len(head).to_bytes(4, 'little') + head)
            for name, (_, data) in tables.items():
                f.seek(header['tables'][name][0])
                f.write(data)
            f.truncate(offset)
        os.replace(tmp, out_path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _align(n):
    return -(-n // _ALIGN) * _ALIGN


def open_cache(path):
    """A LanguageIdentifier over the cache file at `path`."""
    import numpy as np
    from py3langid.langid import LanguageIdentifier

    with open(path, 'rb') as f:
        mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
    if mm[:len(MAGIC)] != MAGIC:
        raise ValueError(f'{path}: not a language model cache file')
    start = len(MAGIC) + 4
    head_len = int.from_bytes(mm[len(MAGIC):start], 'little')
    header = json.loads(mm[start:start + head_len])
    view = memoryview(mm)

    def table(name):
        offset, nbytes, typecode = header['tables'][name]
        if typecode in ('e', 'f'):
            dtype = np.float16 if typecode == 'e' else np.float32
            return np.frombuffer(mm, dtype=dtype, count=nbytes // np.dtype(dtype).itemsize,
                                 offset=offset)
        return view[offset:offset + nbytes].cast(typecode)

    classes = header['classes']
    ptc = table('ptc').reshape(-1, header['ptc_cols'])
    # tk_row=[] skips building the rowbase list; the precomputed table replaces it.
    ident = LanguageIdentifier(ptc, table('pc'), classes, table('nextmove'), table('out'),
                               norm_probs=True, tk_row=[])
    ident.tk_row = table('row')
    ident._rowbase = table('rowbase')
    return ident


def load():
    """The detector, from the cache file (built first if missing). Falls back to loading
    the model into memory the stock way if the cache can't be written or read."""
    path = cache_path()
    try:
        if not os.path.exists(path):
            log.info("unpacking the language model into %s", path)
            subprocess.run([sys.executable, '-m', 'core.langmodel', path], check=True,
                           timeout=_BUILD_TIMEOUT, cwd=_PROJECT_DIR)
        return open_cache(path)
    except Exception:
        log.exception("language model cache unavailable; loading it into memory instead")
        from py3langid.langid import LanguageIdentifier, MODEL_FILE
        return LanguageIdentifier.from_model_file(MODEL_FILE, norm_probs=True)


if __name__ == '__main__':
    build(sys.argv[1])
