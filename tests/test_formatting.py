"""Türkçe para, yüzde, tarih biçimleri ve Türkçe sıralama."""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.models.enums import Currency
from app.templating import format_check_day, format_check_time, format_date, format_money, format_pct
from app.text import turkish_sort_key


@pytest.mark.parametrize(
    ("amount", "currency", "expected"),
    [
        ("1299.99", Currency.TRY, "1.299,99 ₺"),
        ("49.99", Currency.TRY, "49,99 ₺"),
        ("249.9", Currency.TRY, "249,90 ₺"),
        ("12999.99", Currency.TRY, "12.999,99 ₺"),
        ("1000000", Currency.TRY, "1.000.000,00 ₺"),
        ("0.5", Currency.TRY, "0,50 ₺"),
        ("19.99", Currency.USD, "$19,99"),
        ("1200", "USD", "$1.200,00"),
    ],
)
def test_format_money(amount, currency, expected):
    assert format_money(Decimal(amount), currency) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [("12.5", "+%12,5"), ("-3", "-%3,0"), ("0", "%0,0"), ("1234.5", "+%1.234,5")],
)
def test_format_pct(value, expected):
    assert format_pct(Decimal(value)) == expected


def test_format_date():
    assert format_date(date(2026, 9, 29)) == "29 Eyl 2026"
    assert format_date(date(2026, 2, 1)) == "1 Şub 2026"
    assert format_date(date(2026, 8, 15)) == "15 Ağu 2026"


def test_check_time_is_shown_in_istanbul_time():
    now = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)  # İstanbul 15:00
    assert format_check_time(datetime(2026, 12, 5, 6, 0, tzinfo=UTC), now) == "bugün 09:00"
    assert format_check_time(datetime(2026, 12, 4, 16, 0, tzinfo=UTC), now) == "dün 19:00"
    assert format_check_time(datetime(2026, 12, 1, 6, 0, tzinfo=UTC), now) == "1 Ara 2026 09:00"


def test_check_time_day_boundary_uses_istanbul_date():
    # UTC'de 4 Aralık 22:30 = İstanbul'da 5 Aralık 01:30 → "bugün"
    now = datetime(2026, 12, 5, 8, 0, tzinfo=UTC)
    assert format_check_time(datetime(2026, 12, 4, 22, 30, tzinfo=UTC), now) == "bugün 01:30"


def test_turkish_sort_order():
    names = ["Ülker", "Uber", "Şok", "Sony", "İnci", "Işık", "Çiçek", "Cem", "Öykü", "Oyun", "Ğ", "Gain", "1abc"]
    assert sorted(names, key=turkish_sort_key) == [
        "1abc", "Cem", "Çiçek", "Gain", "Ğ", "Işık", "İnci", "Oyun", "Öykü", "Sony", "Şok", "Uber", "Ülker",
    ]


def test_check_day_has_no_clock():
    now = datetime(2026, 12, 22, 17, 0, tzinfo=UTC)
    assert format_check_day(datetime(2026, 12, 2, 6, 0, tzinfo=UTC), now) == "2 Aralık"
    assert format_check_day(datetime(2026, 12, 21, 22, 30, tzinfo=UTC), now) == "22 Aralık"  # İstanbul günü
    assert format_check_day(datetime(2025, 12, 2, 6, 0, tzinfo=UTC), now) == "2 Aralık 2025"
