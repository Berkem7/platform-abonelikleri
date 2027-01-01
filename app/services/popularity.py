"""Servislerin popülerlik sırası (en popülerden en aza): hepsi bir arada ve kategori içinde.

Kesin bir ölçüm değildir: Türkiye'deki bilinirliğe ve App Store Türkiye oy sayılarına bakılarak elle hazırlandı.
Yeni eklenen servis iki listeye de yazılır; yazılana kadar listenin sonunda, alfabe sırasıyla görünür.
"""

from app.models import Service
from app.text import turkish_sort_key

# Ana sayfa ve Aboneliklerim: bütün servisler bir arada
OVERALL: tuple[str, ...] = (
    "spotify", "youtube-premium", "claude", "chatgpt", "netflix", "amazon-prime", "icloud-plus", "google-ai",
    "disney-plus", "apple-music", "google-one", "ps-plus", "hbo-max", "bein-connect", "exxen", "xbox-game-pass",
    "trendyol-plus", "canva", "duolingo", "tod", "microsoft-365", "capcut", "tabii", "hepsiburada-premium", "grok",
    "tv-plus", "fizy", "snapchat-plus", "gain", "s-sport-plus", "mubi", "meta-verified", "perplexity", "getcontact",
    "uber-one", "adobe-cc", "linkedin-premium", "telegram-premium", "storytel", "github-copilot", "zoom", "notion",
    "discord-nitro", "x-premium", "ea-play", "geforce-now", "exxen-spor", "strava", "inshot", "picsart", "midjourney",
    "myfitnesspal", "deezer", "crunchyroll", "tivibu", "dropbox", "lifebox", "meditopia", "grammarly", "d-smart-go",
    "apple-tv-plus", "apple-one", "apple-arcade", "ubisoft-plus", "nba-league-pass", "suno", "character-ai", "elevenlabs",
    "coursera-plus", "babbel", "diyetkolik", "beautyplus", "vn", "vsco", "muud", "goodnotes", "todoist", "adguard",
    "bitdefender", "1password", "nintendo-switch-online", "google-play-pass", "runway", "poe", "hevy",
)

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
_OVERALL_RANKS = {slug: i for i, slug in enumerate(OVERALL)}
_LAST = 10_000


def category_key(service: Service, category_slug: str) -> tuple:
    """Bir kategorinin içindeki sıra."""
    return _RANKS.get((category_slug, service.slug), _LAST), turkish_sort_key(service.name)


def overall_key(service: Service) -> tuple:
    """Bütün servisler bir arada."""
    return _OVERALL_RANKS.get(service.slug, _LAST), turkish_sort_key(service.name)
