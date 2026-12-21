"""Generate the project-owned generic icon without using any game artwork."""
from pathlib import Path
from PIL import Image, ImageDraw


def main():
    image = Image.new("RGBA", (256, 256))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((8, 8, 248, 248), 50, fill="#122733")
    draw.ellipse((48, 48, 208, 208), outline="#8de1c8", width=18)
    draw.arc((75, 75, 181, 181), start=30, end=310, fill="#f5b96c", width=11)
    draw.ellipse((115, 115, 141, 141), fill="#e6f2f0")
    target = Path(__file__).resolve().parents[1] / "resources" / "game.ico"
    image.save(target, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


if __name__ == "__main__":
    main()
