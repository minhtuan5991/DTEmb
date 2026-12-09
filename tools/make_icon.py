from pathlib import Path
from PIL import Image, ImageDraw

image = Image.new("RGBA", (256, 256))
draw = ImageDraw.Draw(image)
draw.rounded_rectangle((0, 0, 255, 255), radius=62, fill="#285b4b")
draw.line([(69, 178), (69, 95), (72, 81), (83, 73), (100, 73), (117, 78), (128, 92),
           (128, 158), (131, 173), (146, 184), (163, 186), (181, 181), (191, 169), (192, 74)],
          fill="#f7f2df", width=11, joint="curve")
draw.line([(103, 133), (162, 113)], fill="#d3ab60", width=11)
destination = Path(__file__).resolve().parents[1] / "muitheu" / "assets" / "app.ico"
image.save(destination, sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
