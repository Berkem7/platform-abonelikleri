"""Character.AI — App Store Türkiye, uygulama içi satın almalar.

"Character.AI+" iki fiyatla geçer: aylık ve 10 katı yıllık. "Character.AI Lite" da iki fiyatla geçer ama
aralarında 2 kat vardır; hangisinin güncel aylık fiyat olduğu yazmadığı için okunmaz.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import PlanSpec
from app.models.enums import Channel, Period


class CharacterAIFetcher(AppStoreFetcher):
    service_slug = "character-ai"
    url = "https://apps.apple.com/tr/app/character-ai-chat-talk-text/id1671705818"
    plans = (
        PlanSpec(key="plus-monthly", name="c.ai+", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="plus-yearly", name="c.ai+", period=Period.YEARLY, channel=Channel.APP_STORE),
    )
    products = {
        "plus-monthly": Product("Character.AI+", "monthly"),
        "plus-yearly": Product("Character.AI+", "yearly"),
    }
