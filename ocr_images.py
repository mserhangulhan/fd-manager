"""Extract text from images using EasyOCR."""
import easyocr
from pathlib import Path

images = [
    r"C:\Users\MURAT\AppData\Local\Temp\opencode\uploads\06879ae7-204c-48f2-92e1-69fa97052e89\image.png",
    r"C:\Users\MURAT\AppData\Local\Temp\opencode\uploads\0628291c-b111-4c9c-bc4a-9ad2b4d367fc\image.png",
    r"C:\Users\MURAT\AppData\Local\Temp\opencode\uploads\3acf98d0-7bcb-4ffc-90ad-2bd511942c0f\image.png",
]

print("Loading EasyOCR reader (Turkish + English)...")
reader = easyocr.Reader(['tr', 'en'], gpu=False, verbose=False)
print("Reader loaded.\n")

for img_path in images:
    print(f"\n{'='*70}")
    print(f"IMAGE: {Path(img_path).parent.name}/image.png")
    print('='*70)
    try:
        results = reader.readtext(img_path, detail=1)
        # Sort by vertical position (top to bottom)
        results.sort(key=lambda r: (r[0][0][1], r[0][0][0]))
        for bbox, text, conf in results:
            if conf > 0.3:
                y = int(bbox[0][1])
                print(f"  [y={y:4d}, conf={conf:.2f}] {text}")
    except Exception as e:
        print(f"OCR failed: {e}")

print("\nDone.")