"""Generate a crisp multi-resolution Windows .ico for YToMp3."""

from pathlib import Path
from PIL import Image, ImageDraw

OUT_PATH = Path(__file__).resolve().parent / "ytomp3.ico"


def make_icon() -> None:
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # Rounded cobalt square background
    d.rounded_rectangle((12, 12, size - 12, size - 12), radius=54, fill=(37, 99, 235, 255))

    # Crisp stylized audio waveform / download arrow mark
    bar_color = (255, 255, 255, 255)
    bars = [
        (68, 108, 88, 156),
        (100, 74, 120, 184),
        (132, 96, 152, 168),
        (164, 62, 184, 196),
    ]
    for x0, y0, x1, y1 in bars:
        d.rounded_rectangle((x0, y0, x1, y1), radius=10, fill=bar_color)

    img.save(OUT_PATH, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print(f"Generated icon: {OUT_PATH}")


if __name__ == "__main__":
    make_icon()
