"""Next.js sayfalarının içindeki yapılandırılmış veri (<script id="__NEXT_DATA__">) için ortak okuma."""

import json
from collections.abc import Iterator
from typing import Any

from selectolax.lexbor import LexborHTMLParser

from app.fetchers.base import ParseError


def next_data(html: str) -> dict[str, Any]:
    node = LexborHTMLParser(html).css_first("script#__NEXT_DATA__")
    try:
        data = json.loads(node.text()) if node is not None else None
    except ValueError as exc:
        raise ParseError("Sayfa verisi (__NEXT_DATA__) okunamadı.") from exc
    if not isinstance(data, dict):
        raise ParseError("Sayfa verisi (__NEXT_DATA__) bulunamadı.")
    return data


def dicts_with(data: Any, *keys: str) -> Iterator[dict[str, Any]]:
    """Verinin içinde bu alanların hepsini taşıyan nesneler (nerede dururlarsa dursunlar)."""
    if isinstance(data, dict):
        if all(k in data for k in keys):
            yield data
        for value in data.values():
            yield from dicts_with(value, *keys)
    elif isinstance(data, list):
        for value in data:
            yield from dicts_with(value, *keys)
