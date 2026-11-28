"""Flask JSON provider backed by orjson: API responses, `jsonify` and the `tojson` filter
(the server-rendered pages' hydration payloads) all serialize several times faster than
with the stdlib `json`. curl_cffi picks orjson up on its own for `resp.json()`."""
import orjson
from flask.json.provider import DefaultJSONProvider

# Keys stay in insertion order (the stdlib provider sorts them; nothing here relies on it).
_OPTIONS = orjson.OPT_NON_STR_KEYS


class OrjsonProvider(DefaultJSONProvider):
    def dumps(self, obj, **kwargs):
        kwargs.pop('sort_keys', None)   # Jinja's tojson always passes sort_keys=True
        if kwargs:   # indent, sort_keys, ... : options orjson doesn't take the same way
            return super().dumps(obj, **kwargs)
        return orjson.dumps(obj, default=self.default, option=_OPTIONS).decode()

    def loads(self, s, **kwargs):
        if kwargs:
            return super().loads(s, **kwargs)
        return orjson.loads(s)

    def response(self, *args, **kwargs):
        obj = self._prepare_response_obj(args, kwargs)
        return self._app.response_class(orjson.dumps(obj, default=self.default, option=_OPTIONS),
                                        mimetype=self.mimetype)
