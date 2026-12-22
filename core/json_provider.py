"""Flask JSON provider backed by core.fastjson: API responses, `jsonify` and the `tojson`
filter (the server-rendered pages' hydration payloads) all serialize several times faster
than with the stdlib `json`."""
from flask.json.provider import DefaultJSONProvider

from core import fastjson

# Keys stay in insertion order (the stdlib provider sorts them; nothing here relies on it).


class FastJSONProvider(DefaultJSONProvider):
    def dumps(self, obj, **kwargs):
        kwargs.pop('sort_keys', None)   # Jinja's tojson always passes sort_keys=True
        if kwargs:   # indent, separators, ... : leave those to the stdlib
            return super().dumps(obj, **kwargs)
        return fastjson.dumps(obj, self.default).decode()

    def loads(self, s, **kwargs):
        if kwargs:
            return super().loads(s, **kwargs)
        return fastjson.loads(s)

    def response(self, *args, **kwargs):
        obj = self._prepare_response_obj(args, kwargs)
        return self._app.response_class(fastjson.dumps(obj, self.default), mimetype=self.mimetype)
