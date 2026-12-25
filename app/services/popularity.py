"""Servislerin kategori içindeki popülerlik sırası (en popülerden en aza).

Kesin bir ölçüm değildir: Türkiye'deki bilinirliğe ve App Store Türkiye oy sayılarına bakılarak elle hazırlandı.
Yeni eklenen servis listeye yazılana kadar kategorisinin sonunda, alfabe sırasıyla görünür.
"""

from app.models import Service
from app.text import turkish_sort_key

# Bir servis ek kategorisinde de yer alabilir (ör. Amazon Prime: E-ticaret ve Dizi & Film)
POPULAR: dict[str, tuple[str, ...]] = {
    "yapay-zeka": ("claude", "chatgpt", "google-ai", "grok", "perplexity", "github-copilot", "midjourney", "suno",
                   "character-ai", "elevenlabs", "runway", "poe"),
    "dizi-film": ("netflix", "amazon-prime", "disney-plus", "hbo-max", "exxen", "tabii", "tv-plus", "gain", "mubi",
                  "tivibu", "crunchyroll", "d-smart-go", "apple-tv-plus"),
    "spor": ("bein-connect", "tod", "s-sport-plus", "exxen-spor", "nba-league-pass", "strava"),
    "muzik": ("spotify", "youtube-premium", "apple-music", "fizy", "deezer", "muud"),
    "oyun": ("ps-plus", "xbox-game-pass", "ea-play", "geforce-now", "ubisoft-plus", "apple-arcade",
             "nintendo-switch-online", "google-play-pass"),
    "bulut-depolama": ("icloud-plus", "google-one", "dropbox", "lifebox"),
    "verimlilik": ("canva", "microsoft-365", "capcut", "adobe-cc", "zoom", "notion", "grammarly", "goodnotes", "todoist",
                   "apple-one"),
    "e-ticaret": ("amazon-prime", "trendyol-plus", "hepsiburada-premium", "uber-one"),
    "egitim-kitap": ("duolingo", "storytel", "babbel", "coursera-plus"),
    "sosyal": ("meta-verified", "snapchat-plus", "linkedin-premium", "telegram-premium", "grok", "discord-nitro", "x-premium"),
    "saglik-fitness": ("myfitnesspal", "meditopia", "strava", "diyetkolik", "hevy"),
    "fotograf-video": ("capcut", "canva", "inshot", "picsart", "beautyplus", "vn", "vsco", "adobe-cc"),
    "guvenlik": ("getcontact", "adguard", "bitdefender", "1password"),
}

_RANKS = {(category, slug): i for category, slugs in POPULAR.items() for i, slug in enumerate(slugs)}
_LAST = 10_000


def category_key(service: Service, category_slug: str) -> tuple:
    """Bir kategorinin içindeki sıra."""
    return _RANKS.get((category_slug, service.slug), _LAST), turkish_sort_key(service.name)


def overall_key(service: Service) -> tuple:
    """Bütün servisler bir arada: önce her kategorinin birincileri, sonra ikincileri…"""
    rank, name = category_key(service, service.category.slug)
    return rank, service.category.sort_order, name
