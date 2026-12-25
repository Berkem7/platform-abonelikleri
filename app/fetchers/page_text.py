"""Sayfanın görünen yazısı (betik ve stil hariç, tek boşlukla)."""

from selectolax.lexbor import LexborHTMLParser


def page_text(html: str) -> str:
    tree = LexborHTMLParser(html)
    for node in tree.css("script, style, noscript"):
        node.decompose()
    return " ".join(tree.body.text(separator=" ").split()) if tree.body else ""
