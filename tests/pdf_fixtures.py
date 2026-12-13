"""Tiny PDFs written by hand for the tests: no PDF library, no binary fixtures in the repo.

make_pdf([Page(...), ...]) returns the bytes of a PDF 1.4 file with Helvetica text, ruled
tables (lines + text, which is what pdfplumber's default table finder detects) and optional
grayscale images (for scanned pages). `encrypt` adds the standard security handler (RC4,
revision 2) with an empty user password ("owner": opens without a password) or a user
password that is not empty ("user": needs a password).
"""
from __future__ import annotations

import hashlib
import zlib
from dataclasses import dataclass, field
from typing import Literal

PAD = bytes.fromhex("28BF4E5E4E758A4164004E56FFFA01082E2E00B6D0683E802F0CA9FE6453697A")
FILE_ID = bytes.fromhex("0123456789abcdef0123456789abcdef")


@dataclass
class Table:
    rows: list[list[str]]
    top: float = 700  # y of the top rule, PDF points from the bottom
    left: float = 72
    col_width: float = 120
    row_height: float = 20


@dataclass
class Image:
    """A grayscale image covering most of the page (a 'scan'). `pixels` is width*height bytes."""
    width: int
    height: int
    pixels: bytes


@dataclass
class Page:
    lines: list[str] = field(default_factory=list)  # text lines from the top of the page
    tables: list[Table] = field(default_factory=list)
    image: Image | None = None


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _content(page: Page) -> bytes:
    ops: list[str] = []
    y = 760.0
    for line in page.lines:
        ops.append(f"BT /F1 11 Tf 72 {y:.1f} Td ({_esc(line)}) Tj ET")
        y -= 16
    for t in page.tables:
        n, m = len(t.rows), max(len(r) for r in t.rows)
        right, bottom = t.left + m * t.col_width, t.top - n * t.row_height
        for i in range(n + 1):
            yy = t.top - i * t.row_height
            ops.append(f"{t.left} {yy} m {right} {yy} l S")
        for j in range(m + 1):
            xx = t.left + j * t.col_width
            ops.append(f"{xx} {t.top} m {xx} {bottom} l S")
        for i, row in enumerate(t.rows):
            for j, cell in enumerate(row):
                if cell:
                    ops.append(f"BT /F1 10 Tf {t.left + j * t.col_width + 4} {t.top - (i + 1) * t.row_height + 6} "
                               f"Td ({_esc(cell)}) Tj ET")
    if page.image:
        ops.append("q 540 0 0 700 36 46 cm /Im1 Do Q")
    return "\n".join(ops).encode("latin-1")


def _rc4(key: bytes, data: bytes) -> bytes:
    s, j = list(range(256)), 0
    for i in range(256):
        j = (j + s[i] + key[i % len(key)]) % 256
        s[i], s[j] = s[j], s[i]
    out, i, j = bytearray(), 0, 0
    for b in data:
        i = (i + 1) % 256
        j = (j + s[i]) % 256
        s[i], s[j] = s[j], s[i]
        out.append(b ^ s[(s[i] + s[j]) % 256])
    return bytes(out)


def _pad(pw: bytes) -> bytes:
    return (pw + PAD)[:32]


def _r2_keys(user_pw: bytes, owner_pw: bytes, p: int) -> tuple[bytes, bytes, bytes]:
    """Algorithms 3.2-3.4 of the PDF 1.7 spec (revision 2, 40-bit key): (key, O, U)."""
    o = _rc4(hashlib.md5(_pad(owner_pw)).digest()[:5], _pad(user_pw))
    key = hashlib.md5(_pad(user_pw) + o + p.to_bytes(4, "little", signed=True) + FILE_ID).digest()[:5]
    return key, o, _rc4(key, PAD)


def make_pdf(pages: list[Page], encrypt: Literal["owner", "user"] | None = None) -> bytes:
    objs: list[bytes] = [b"<< /Type /Catalog /Pages 2 0 R >>", b"", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    streams: dict[int, bytes] = {}  # object number -> raw stream data (encrypted later if asked)
    kids = []
    for page in pages:
        data = zlib.compress(_content(page))
        objs.append(f"<< /Length {len(data)} /Filter /FlateDecode >>".encode())
        streams[len(objs)] = data
        content_id = len(objs)
        xobj = b""
        if page.image:
            img = zlib.compress(page.image.pixels)
            objs.append(f"<< /Type /XObject /Subtype /Image /Width {page.image.width} /Height {page.image.height} "
                        f"/ColorSpace /DeviceGray /BitsPerComponent 8 /Length {len(img)} /Filter /FlateDecode >>".encode())
            streams[len(objs)] = img
            xobj = f" /XObject << /Im1 {len(objs)} 0 R >>".encode()
        objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >>"
                    + xobj + f" >> /Contents {content_id} 0 R >>".encode())
        kids.append(len(objs))
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>".encode()

    trailer_extra = b""
    key = None
    if encrypt:
        p = -44  # print, copy etc. allowed except modify
        key, o, u = _r2_keys(b"" if encrypt == "owner" else b"secret", b"owner-secret", p)
        objs.append(f"<< /Filter /Standard /V 1 /R 2 /O <{o.hex()}> /U <{u.hex()}> /P {p} >>".encode())
        trailer_extra = f" /Encrypt {len(objs)} 0 R /ID [<{FILE_ID.hex()}> <{FILE_ID.hex()}>]".encode()

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for num, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{num} 0 obj\n".encode() + body
        if num in streams:
            data = streams[num]
            if key is not None:
                data = _rc4(hashlib.md5(key + num.to_bytes(3, "little") + b"\x00\x00").digest()[:10], data)
            out += b"\nstream\n" + data + b"\nendstream"
        out += b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R".encode() + trailer_extra + f" >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def text_image(lines: list[str], width: int = 1100, height: int = 1400) -> Image:
    """A white 'scan' with large black text, for OCR. Uses Pillow (a pdfplumber dependency)."""
    from PIL import Image as PILImage, ImageDraw, ImageFont

    img = PILImage.new("L", (width, height), 255)
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=56)
    for i, line in enumerate(lines):
        draw.text((60, 80 + i * 90), line, fill=0, font=font)
    return Image(width, height, img.tobytes())


SALES = [["region", "month", "revenue"], ["North", "2026-01", "1,234.50"], ["South", "2026-01", "987"],
         ["East", "2026-02", ""]]


def report_pdf() -> bytes:
    """Two pages: a title, a sales table that continues on page 2 under a repeated header,
    a second table and a paragraph of prose."""
    return make_pdf([
        Page(lines=["Quarterly report"], tables=[Table(SALES)]),
        Page(tables=[Table([SALES[0], ["West", "2026-03", "2,000"]], top=760),
                     Table([["employee", "team"], ["ann", "north"], ["bob", "south"]], top=600)],
             lines=[]),
        Page(lines=["Our refund policy: customers may return goods within 30 days of delivery.",
                    "Refunds are paid to the original card within five working days."]),
    ])
