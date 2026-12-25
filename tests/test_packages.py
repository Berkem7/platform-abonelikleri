"""Servis sayfasında her paketin kendi kutusu."""

from dataclasses import dataclass, field
from datetime import date

import pytest

from app.extras import split_extras
from app.models.enums import Channel, Period
from app.services.packages import Package, group_packages, package_rows
from app.services.pricing import PlanPrices
from tests.factories import add_price, make_plan, make_service
from tests.test_pages import client, seeded  # noqa: F401


@dataclass
class FakePlan:
    name: str
    period: Period = Period.MONTHLY
    channel: Channel = Channel.WEB
    extra: dict = field(default_factory=dict)


def prices(*plans):
    return [PlanPrices(FakePlan(*p)) for p in plans]


def test_same_name_goes_into_one_box_grouped_by_channel():
    [plus, pro] = group_packages(prices(
        ("Plus", Period.MONTHLY, Channel.APP_STORE), ("Plus", Period.MONTHLY, Channel.WEB),
        ("Pro", Period.YEARLY, Channel.WEB), ("Pro", Period.MONTHLY, Channel.WEB), ("Plus", Period.YEARLY, Channel.APP_STORE),
    ))
    assert [(o.plan.channel, o.plan.period) for o in plus.offers] == [
        (Channel.APP_STORE, Period.MONTHLY), (Channel.APP_STORE, Period.YEARLY), (Channel.WEB, Period.MONTHLY)]
    assert [o.plan.period for o in pro.offers] == [Period.MONTHLY, Period.YEARLY]


@pytest.mark.parametrize("sizes,rows", [
    ([], []),
    ([1], [[1]]),
    ([1, 1], [[1, 1]]),  # Amazon Prime
    ([2, 4], [[2, 4]]),  # Disney+
    ([2, 3, 1, 1, 1], [[2, 3], [1, 1, 1]]),  # ChatGPT
    ([2, 2, 2, 2], [[2, 2], [2, 2]]),  # Microsoft 365
    ([4, 4], [[4], [4]]),  # Notion
    ([1, 1, 1, 1, 1], [[1, 1, 1, 1, 1]]),  # iCloud+
    ([9, 1], [[9], [1]]),
])
def test_rows_are_balanced_and_keep_the_order(sizes, rows):
    packages = [Package(str(i), prices(*[(str(i),)] * n)) for i, n in enumerate(sizes)]
    result = package_rows(packages)
    assert [[len(p.offers) for p in row] for row in result] == rows
    assert [p for row in result for p in row] == packages


def boxes(html: str) -> dict[str, str]:
    parts = html[html.index('id="paketler-baslik"') : html.index('id="gecmis-baslik"')].split('<section class="pack ')[1:]
    return {p[p.index('">', p.index("<h3")) + 2 : p.index("</h3>")]: p for p in parts}


def test_each_package_has_its_own_box(client, db):  # noqa: F811
    service = make_service(db, "Amazon Prime", slug="amazon-deneme")
    add_price(db, make_plan(db, service, "Prime", sort_order=1), "99.90", date(2026, 1, 1))
    add_price(db, make_plan(db, service, "Reklamsız Prime Video eklentisi", sort_order=2), "59.90", date(2026, 1, 1))
    found = boxes(client.get("/amazon-deneme").text)
    assert list(found) == ["Prime", "Reklamsız Prime Video eklentisi"]
    assert "99,90 ₺" in found["Prime"] and "59,90 ₺" not in found["Prime"]
    addon = found["Reklamsız Prime Video eklentisi"]
    assert "Tek başına alınmaz" in addon and "Tek başına alınmaz" not in found["Prime"]
    assert "En ucuz aylık" not in "".join(found.values())  # eklenti, paketle yarıştırılmaz
    assert "kayıt yok" in found["Prime"]


def test_footnote_is_shown_next_to_the_package(client, db):  # noqa: F811
    service = make_service(db, "Yapay", slug="yapay-deneme")
    add_price(db, make_plan(db, service, "Pro", sort_order=1), "869.99", date(2026, 1, 1))
    make_plan(db, service, "Pro Öğrenci", sort_order=2, public_note="+ YT Lite · + <b>Defter · en fazla 4 yıl", manual_check=True,
              source_url="https://example.com/ogrenci")
    found = boxes(client.get("/yapay-deneme").text)
    student = found["Pro Öğrenci"]
    assert student.count('class="extra extra-main"') == 1 and 'title="YouTube Premium Lite dahil"' in student
    assert "+ YT Lite</span>" in student and "logos/youtube-premium.png" in student and "+ &lt;b&gt;Defter" in student
    assert "en fazla 4 yıl</span>" in student and "extra" not in found["Pro"]
    # Fiyat doğrulanmadıysa uydurulmaz; ziyaretçi resmi sayfaya gidebilir
    assert "veri bekleniyor" in found["Pro Öğrenci"] and 'href="https://example.com/ogrenci"' in found["Pro Öğrenci"]
    category = client.get(f"/kategori/{service.category.slug}").text
    assert category.count('class="extras"') == 1 and "+ YT Lite</span>" in category


def test_extras_are_short_tags_with_symbols():
    items = split_extras("+ YT Premium · + Gemini Notebook · + 5 TB ·  · en fazla 4 yıl")
    assert [(i.text, i.icon) for i in items] == [
        ("+ YT Premium", "youtube"), ("+ Gemini Notebook", "defter"), ("+ 5 TB", "bulut"), ("en fazla 4 yıl", "saat")]
    assert split_extras(None) == split_extras("") == []


def test_microsoft_boxes_have_monthly_and_yearly_side_by_side(client, seeded):  # noqa: F811
    found = boxes(client.get("/microsoft-365").text)
    basic = found["Temel"]
    assert basic.index("76,99 ₺") < basic.index("779,99 ₺") and basic.count('class="offer-cell"') == 2
    assert basic.count("Resmi kaynak") == 2


def test_service_without_plans(client, db):  # noqa: F811
    make_service(db, "Boş", slug="bos-servis")
    assert "tanımlı paket yok" in client.get("/bos-servis").text
