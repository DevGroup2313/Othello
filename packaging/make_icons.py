"""Draw Othello's icon (its brand mark: a disc, half dark and half light, on a rounded square)
and save it as PNG, Windows .ico and macOS .icns.

    python packaging/make_icons.py build/icons
"""

import sys
from pathlib import Path

from PIL import Image, ImageDraw

SIZE = 1024


def draw() -> Image.Image:
    scale = 4  # draw large, then shrink, for smooth edges
    s = SIZE * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = int(s * 0.09)
    d.rounded_rectangle([pad, pad, s - pad, s - pad], radius=int(s * 0.2), fill=(31, 42, 56, 255))
    r = int(s * 0.27)
    c = s // 2
    box = [c - r, c - r, c + r, c + r]
    d.ellipse(box, fill=(247, 244, 237, 255))
    d.pieslice(box, 90, 270, fill=(18, 18, 18, 255))  # the left half dark
    ring = int(s * 0.018)
    d.ellipse(box, outline=(247, 244, 237, 255), width=ring)
    return img.resize((SIZE, SIZE), Image.LANCZOS)


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    img = draw()
    img.save(out / "othello.png")
    img.save(out / "othello.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    img.save(out / "othello.icns")
    print(f"icons written to {out}")


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "build/icons"))
