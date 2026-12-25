"""CSS, betik, logo ve yazı tipi dosyaları: tarayıcıda saklanır, metin olanlar sıkıştırılmış gider."""

import gzip
from functools import lru_cache
from pathlib import Path

from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles

PACKED_KINDS = (".css", ".js", ".svg")
FOREVER = "public, max-age=31536000, immutable"  # adresinde ?v= var: dosya değişince adresi de değişir
ONE_DAY = "public, max-age=86400"  # logo ve yazı tipi
ASK_EVERY_TIME = "no-cache"  # sürümsüz istenen css/js: saklanır ama her seferinde sorulur


@lru_cache(maxsize=64)
def _packed(path: str, changed: int) -> bytes:
    return gzip.compress(Path(path).read_bytes(), 9)


class StaticAssets(StaticFiles):
    async def get_response(self, path: str, scope) -> Response:
        response = await super().get_response(path, scope)
        if response.status_code not in (200, 304):
            return response
        text = path.endswith(PACKED_KINDS)
        versioned = b"v=" in scope["query_string"]
        response.headers["Cache-Control"] = (FOREVER if versioned else ASK_EVERY_TIME) if text else ONE_DAY
        if not text:
            return response
        response.headers["Vary"] = "Accept-Encoding"
        accepted = dict(scope["headers"]).get(b"accept-encoding", b"").lower()
        source = getattr(response, "path", None)
        if response.status_code != 200 or source is None or b"gzip" not in accepted:
            return response
        kept = {k: v for k, v in response.headers.items() if k not in ("content-length", "accept-ranges")}
        body = b"" if scope["method"] == "HEAD" else _packed(str(source), Path(source).stat().st_mtime_ns)
        return Response(body, headers={**kept, "content-encoding": "gzip"})
