"""/api/... JSON uçları."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db import get_db
from app.logos import logo_url
from app.responses import UTF8JSONResponse
from app.services.search import active_services

router = APIRouter(prefix="/api")


@router.get("/servisler")
def services_list(db: Session = Depends(get_db)) -> UTF8JSONResponse:
    """Üst menüdeki anlık arama için servis listesi. Fiyat içermez."""
    return UTF8JSONResponse(
        {
            "servisler": [
                {
                    "ad": s.name,
                    "slug": s.slug,
                    "harfler": s.initials,
                    "logo": logo_url(s.slug),
                    "kategori": s.category.name,
                    "kategori_id": s.category_id,
                }
                for s in active_services(db)
            ]
        },
        headers={"Cache-Control": "public, max-age=300"},
    )
