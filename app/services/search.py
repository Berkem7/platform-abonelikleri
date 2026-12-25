"""Servis arama: Türkçe büyük/küçük harf ve aksan duyarsız ("cay" → "Çay")."""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models import Service
from app.text import search_fold, turkish_sort_key

MAX_QUERY_LENGTH = 100


def active_services(db: Session) -> list[Service]:
    """Aktif servisler, Türkçe alfabe sırasıyla."""
    services = db.scalars(
        select(Service).where(Service.is_active.is_(True)).options(selectinload(Service.category))
    ).all()
    return sorted(services, key=lambda s: turkish_sort_key(s.name))


@dataclass(frozen=True)
class SearchHit:
    service: Service
    rank: int  # 0: ad sorguyla başlıyor, 1: bir kelimesi sorguyla başlıyor, 2: içinde geçiyor


def search_services(services: list[Service], query: str) -> list[SearchHit]:
    """static/js/search.js aynı sıralamayı uygular."""
    q = search_fold(query[:MAX_QUERY_LENGTH])
    if not q:
        return []
    hits = []
    for service in services:
        name = search_fold(service.name)
        slug = service.slug.replace("-", " ")
        if name.startswith(q):
            rank = 0
        elif any(word.startswith(q) for word in name.split()) or slug.startswith(q):
            rank = 1
        elif q in name or q in slug:
            rank = 2
        else:
            continue
        hits.append(SearchHit(service, rank))
    hits.sort(key=lambda h: (h.rank, turkish_sort_key(h.service.name)))
    return hits
