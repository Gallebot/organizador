"""Dibuja el icono de la app de forma reproducible con Pillow."""
from pathlib import Path
import json
from PIL import Image, ImageDraw

root = Path(__file__).resolve().parents[1] / "Organizador" / "Assets.xcassets"
icon_dir = root / "AppIcon.appiconset"
icon_dir.mkdir(parents=True, exist_ok=True)
root.mkdir(parents=True, exist_ok=True)

size = 1024
image = Image.new("RGB", (size, size), "#093B3D")
pixels = image.load()
for y in range(size):
    for x in range(size):
        mix = (x / size * 0.35 + y / size * 0.65)
        pixels[x, y] = (int(8 + 9 * mix), int(53 + 78 * mix), int(57 + 68 * mix))
draw = ImageDraw.Draw(image)
draw.rounded_rectangle((188, 235, 780, 683), radius=70, fill="#67D9CA")
draw.rounded_rectangle((244, 294, 840, 738), radius=70, fill="#F6FFFD")
draw.rounded_rectangle((244, 405, 840, 490), radius=3, fill="#0A7776")
draw.rounded_rectangle((307, 561, 440, 605), radius=18, fill="#92DAD3")
draw.rounded_rectangle((307, 632, 606, 655), radius=11, fill="#B8DCD8")
draw.ellipse((684, 558, 762, 636), fill="#F0B85A")
image.save(icon_dir / "AppIcon.png", optimize=True)
(root / "Contents.json").write_text(json.dumps({"info": {"author": "xcode", "version": 1}}, indent=2) + "\n")
(icon_dir / "Contents.json").write_text(json.dumps({"images": [{"filename": "AppIcon.png", "idiom": "universal", "platform": "ios", "size": "1024x1024"}],
                                             "info": {"author": "xcode", "version": 1}}, indent=2) + "\n")
print(icon_dir / "AppIcon.png")
