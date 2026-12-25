"""Yüklenen ekran görüntüsü: tür içerikten anlaşılır, içindeki ek bilgiler (EXIF, konum, yorum) atılır.

Sadece PNG ve JPEG kabul edilir. Dosya parça parça okunur ve sadece görüntü için gereken parçalar yeniden
yazılır; EXIF, metin, küçük resim ve dosyanın sonuna eklenmiş veri böylece saklanmaz. Yapısı bozuksa reddedilir.
"""

import struct
import zlib

MAX_BYTES = 5 * 1024 * 1024
MAX_SIDE, MAX_PIXELS = 20_000, 50_000_000  # küçük dosyaya dev görüntü saklanıp açanın bilgisayarı kilitlenemesin
_PNG = b"\x89PNG\r\n\x1a\n"
_PNG_KEEP = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"sBIT", b"pHYs"}


class ImageRejected(Exception):
    """Kullanıcıya gösterilecek Türkçe sebep."""


def _check_size(width: int, height: int) -> None:
    if not (0 < width <= MAX_SIDE and 0 < height <= MAX_SIDE and width * height <= MAX_PIXELS):
        raise ImageRejected("Görüntü çok büyük. Normal bir ekran görüntüsü yükleyin.")


def clean_image(data: bytes) -> tuple[bytes, str]:
    """(temizlenmiş dosya, uzantı). Kabul edilmezse ImageRejected."""
    if len(data) > MAX_BYTES:
        raise ImageRejected("Dosya en fazla 5 MB olabilir.")
    try:
        if data.startswith(_PNG):
            return _clean_png(data), ".png"
        if data.startswith(b"\xff\xd8\xff"):
            return _clean_jpeg(data), ".jpg"
    except (IndexError, struct.error, ValueError):
        raise ImageRejected("Dosya bozuk görünüyor. Başka bir ekran görüntüsü deneyin.") from None
    raise ImageRejected("Sadece PNG veya JPG dosyası yükleyebilirsiniz.")


def _clean_png(data: bytes) -> bytes:
    out, pos, kinds = [_PNG], len(_PNG), []
    while True:
        length, kind = struct.unpack_from(">I4s", data, pos)
        end = pos + 12 + length
        if end > len(data) or zlib.crc32(data[pos + 4:end - 4]) != struct.unpack_from(">I", data, end - 4)[0]:
            raise ValueError("bozuk parça")
        if not kinds and (kind != b"IHDR" or length != 13):
            raise ValueError("IHDR yok")
        if not kinds:
            _check_size(*struct.unpack_from(">II", data, pos + 8))
        kinds.append(kind)
        if kind in _PNG_KEEP:
            out.append(data[pos:end])
        pos = end
        if kind == b"IEND":
            break
    if b"IDAT" not in kinds:
        raise ValueError("görüntü yok")
    return b"".join(out)


def _clean_jpeg(data: bytes) -> bytes:
    out, pos, scans = [b"\xff\xd8"], 2, 0
    while True:
        if data[pos] != 0xFF:
            raise ValueError("işaret bekleniyordu")
        while data[pos] == 0xFF:  # dolgu baytları
            pos += 1
        marker = data[pos]
        pos += 1
        if marker == 0xD9:
            out.append(b"\xff\xd9")
            break
        if marker in (0x00, 0x01) or 0xD0 <= marker <= 0xD8:
            raise ValueError("beklenmeyen işaret")
        length = struct.unpack_from(">H", data, pos)[0]
        segment = data[pos:pos + length]
        if length < 2 or len(segment) != length:
            raise ValueError("bozuk bölüm")
        pos += length
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):  # SOF: görüntünün boyutu
            height, width = struct.unpack_from(">HH", segment, 3)
            _check_size(width, height)
        # APP1–APP13, APP15 (EXIF, XMP, profil) ve yorum atılır; APP0'ın sadece JFIF'i, renk için Adobe APP14 kalır
        is_app = 0xE0 <= marker <= 0xEF
        wanted = (marker == 0xE0 and segment[2:7] == b"JFIF\0") or (marker == 0xEE and segment[2:7] == b"Adobe")
        if (not is_app and marker != 0xFE) or wanted:
            out.append(bytes((0xFF, marker)) + segment)
        if marker == 0xDA:  # tarama verisi: sonraki gerçek işarete kadar
            scans += 1
            start = pos
            while True:
                pos = data.index(b"\xff", pos)
                if data[pos + 1] != 0x00 and not 0xD0 <= data[pos + 1] <= 0xD7:
                    break
                pos += 2
            out.append(data[start:pos])
    if not scans:
        raise ValueError("görüntü yok")
    return b"".join(out)
