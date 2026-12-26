"""Original image cards (no third-party artwork, so no image licensing problems)."""
from __future__ import annotations

import io

from PIL import Image, ImageDraw, ImageFont

THEMES = {
    "space": "#0b1026", "cosmology": "#160b2e", "planets": "#0a1f33", "astrology": "#24123a",
    "ai": "#06231f", "tech": "#101820", "anime": "#2b0f26", "zombies": "#16210f",
    "viruses": "#2a0d10", "manipulation": "#231a0b", "survival": "#1c2415",
    "fires": "#2e1206", "world": "#14202e",
}
FONT_DIR = "/usr/share/fonts/truetype/dejavu/"


def font(size: int, bold: bool = False):
    try:
        return ImageFont.truetype(FONT_DIR + ("DejaVuSans-Bold.ttf" if bold else
                                              "DejaVuSans.ttf"), size)
    except OSError:
        return ImageFont.load_default(size=size)


def wrap(draw, text: str, fnt, width: int) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        candidate = f"{line} {word}".strip()
        if draw.textlength(candidate, font=fnt) <= width or not line:
            line = candidate
        else:
            lines.append(line)
            line = word
    return lines + [line] if line else lines


def make_card(category: str, headline: str, points: list[str], source: str,
              size: tuple[int, int]) -> bytes:
    """Return JPEG bytes. Text is shrunk until everything fits."""
    w, h = size
    margin = 80
    img = Image.new("RGB", size, THEMES.get(category, "#111111"))
    draw = ImageDraw.Draw(img)
    for scale in (1.0, 0.9, 0.8, 0.7, 0.6):
        head, body = font(int(68 * scale), True), font(int(40 * scale))
        h_lines = wrap(draw, headline, head, w - 2 * margin)
        p_lines = [wrap(draw, p, body, w - 2 * margin - 40) for p in points]
        total = (len(h_lines) * 84 * scale + 60 +
                 sum(len(p) * 54 * scale + 30 for p in p_lines))
        if total <= h - 320:
            break
    draw.text((margin, 80), category.upper(), font=font(30, True), fill="#7fd8ff")
    draw.line((margin, 135, margin + 140, 135), fill="#7fd8ff", width=6)
    y = 180 + max((h - 320 - total) / 2, 0)
    for line in h_lines:
        draw.text((margin, y), line, font=head, fill="#ffffff")
        y += 84 * scale
    y += 60
    for lines in p_lines:
        draw.ellipse((margin, y + 16 * scale, margin + 14, y + 16 * scale + 14), fill="#7fd8ff")
        for line in lines:
            draw.text((margin + 40, y), line, font=body, fill="#dbe4ee")
            y += 54 * scale
        y += 30
    footer = f"Source: {source}  |  AI-assisted"
    foot = font(26)
    while draw.textlength(footer, font=foot) > w - 2 * margin and len(source) > 8:
        source = source[:-5].rstrip() + "\u2026"
        footer = f"Source: {source}  |  AI-assisted"
    draw.text((margin, h - 80), footer, font=foot, fill="#9aa8b8")
    out = io.BytesIO()
    img.save(out, "JPEG", quality=90)
    return out.getvalue()
