"""Perplexity — App Store Türkiye, uygulama içi satın almalar.

Liste dönem yazmaz. "Perplexity Pro" iki fiyatla geçer (aylık ve ~10 katı yıllık); küçük olan aylıktır.
"Perplexity Max" okunmaz: tek fiyatla geçer ve o fiyat Pro'nun yıllığıyla aynıdır, dönemi belli değil.
perplexity.ai bot doğrulaması istediği için kullanılmaz.
"""

from app.fetchers.app_store import AppStoreFetcher, Product
from app.fetchers.base import PlanSpec
from app.models.enums import Channel, Period


class PerplexityFetcher(AppStoreFetcher):
    service_slug = "perplexity"
    url = "https://apps.apple.com/tr/app/perplexity-ai-agent-search/id1668000334"
    plans = (
        PlanSpec(key="pro", name="Pro", period=Period.MONTHLY, channel=Channel.APP_STORE),
        PlanSpec(key="pro-yearly", name="Pro", period=Period.YEARLY, channel=Channel.APP_STORE),
    )
    products = {
        "pro": Product("Perplexity Pro", "monthly"),
        "pro-yearly": Product("Perplexity Pro", "yearly"),
    }
