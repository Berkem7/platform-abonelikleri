"""Adres (slug) kuralları.

Servis sayfaları kök adreste (/{servis-slug}) durur. Bu adlar sitenin kendi
sayfalarına ayrılmıştır; hiçbir servis bu slug'ları alamaz.
"""

RESERVED_SLUGS = frozenset(
    {
        "aboneliklerim",
        "alarm",
        "api",
        "ara",
        "bildir",
        "bize-ulasin",
        "eksik-abonelik",
        "gizlilik",
        "karsilastir",
        "kategori",
        "renkler.css",
        "robots.txt",
        "saglik",
        "sitemap.xml",
        "static",
        "yonetim",
        "yontem",
        "zamlar",
    }
)
