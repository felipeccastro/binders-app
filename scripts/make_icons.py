"""Rasterise the Binders app icons from the canonical mark geometry.

The mark — a lowercase "b" whose bowl is a binder ring — is defined on a 48×48
grid in three places that must agree:

    templates/_partials/logo.html   inline SVG, for the web UI
    static/favicon.svg              the tile, for browser tabs
    this script                     the PNG icons, for iOS and the manifest

Everything is drawn at 8× and downsampled, which is where the antialiasing
comes from; Pillow has no vector rasteriser of its own.

    python scripts/make_icons.py

Maskable note: icon-192 and icon-512 are declared "any maskable" in
manifest.json, so they bleed to the edges and keep the mark inside the inner
80% safe circle. Only favicon.png rounds its own corners.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

STATIC = Path(__file__).resolve().parent.parent / "static"

SS = 8  # supersampling factor

# Brand gradient, 135° (top-left → bottom-right): indigo → violet → pink.
STOPS = ((0.00, (129, 140, 248)), (0.55, (168, 85, 247)), (1.00, (236, 72, 153)))

# The mark on its 48×48 grid: stem 12..17 × 6..42, ring centred (24.5, 30.5) r=9
# stroke 5. Bounding box is 24×36, already centred on the grid.
GRID = 48.0
MARK_SCALE = 0.78  # leaves tile padding; keeps the bbox inside the maskable circle


def _gradient(size: int) -> Image.Image:
    """A 135° three-stop linear gradient, size×size."""
    grad = Image.new("RGB", (size, size))
    px = grad.load()
    for y in range(size):
        for x in range(size):
            t = (x + y) / (2 * (size - 1))
            for (t0, c0), (t1, c1) in zip(STOPS, STOPS[1:]):
                if t <= t1 or t1 == 1.0:
                    f = 0.0 if t1 == t0 else (t - t0) / (t1 - t0)
                    f = min(max(f, 0.0), 1.0)
                    px[x, y] = tuple(round(a + (b - a) * f) for a, b in zip(c0, c1))
                    break
    return grad


def _draw_mark(img: Image.Image, size: int) -> None:
    """Knock the white mark into a size×size tile (already supersampled)."""
    d = ImageDraw.Draw(img)
    u = size / GRID  # one grid unit in pixels
    off = (GRID - GRID * MARK_SCALE) / 2  # centre the scaled mark on the grid

    def p(v: float) -> float:
        return (off + v * MARK_SCALE) * u

    d.rounded_rectangle(
        (p(12), p(6), p(17), p(42)),
        radius=p(2.5) - p(0),
        fill=(255, 255, 255),
    )
    stroke = p(5) - p(0)
    d.ellipse(
        (p(24.5 - 9), p(30.5 - 9), p(24.5 + 9), p(30.5 + 9)),
        outline=(255, 255, 255),
        width=round(stroke),
    )


def _tile(size: int, radius_units: float = 0.0) -> Image.Image:
    """One icon: gradient tile, white mark, optional rounded corners."""
    big = size * SS
    img = _gradient(big).convert("RGBA")
    _draw_mark(img, big)

    if radius_units:
        mask = Image.new("L", (big, big), 0)
        r = radius_units / GRID * big
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, big - 1, big - 1), radius=r, fill=255)
        img.putalpha(mask)

    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    targets = [
        ("favicon.png", 180, 11.0),  # rel=icon fallback — rounds its own corners
        ("icon-180.png", 180, 0.0),  # apple-touch-icon — iOS applies its own mask
        ("icon-192.png", 192, 0.0),  # manifest, "any maskable"
        ("icon-512.png", 512, 0.0),  # manifest, "any maskable"
    ]
    for name, size, radius in targets:
        out = STATIC / name
        _tile(size, radius).save(out)
        print(f"wrote {out.relative_to(STATIC.parent)} ({size}×{size})")


if __name__ == "__main__":
    main()
