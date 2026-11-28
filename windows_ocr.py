"""Use Windows built-in OCR API to extract text from images."""
import asyncio
import sys
from pathlib import Path

images = [
    r"C:\Users\MURAT\AppData\Local\Temp\opencode\uploads\06879ae7-204c-48f2-92e1-69fa97052e89\image.png",
    r"C:\Users\MURAT\AppData\Local\Temp\opencode\uploads\0628291c-b111-4c9c-bc4a-9ad2b4d367fc\image.png",
    r"C:\Users\MURAT\AppData\Local\Temp\opencode\uploads\3acf98d0-7bcb-4ffc-90ad-2bd511942c0f\image.png",
]

async def ocr_image(img_path):
    """Use Windows.Media.Ocr via winrt."""
    try:
        import winrt.windows.graphics.imaging as imaging
        import winrt.windows.media.ocr as ocr
        import winrt.windows.storage as storage
        import winrt.windows.storage.streams as streams
    except ImportError:
        return None
    
    try:
        # Open file
        file = await storage.StorageFile.get_file_from_path_async(img_path)
        stream = await file.open_async(storage.FileAccessMode.read)
        
        # Decode image
        bitmap = await imaging.BitmapDecoder.create_async(stream)
        software_bitmap = await bitmap.get_software_bitmap_async()
        
        # OCR
        engine = ocr.OcrEngine.try_create_from_user_profile_languages()
        if not engine:
            engine = ocr.OcrEngine(ocr.OcrLanguage("en-US"))
        
        result = await engine.recognize_async(software_bitmap)
        return result.text
    except Exception as e:
        return f"Error: {e}"

async def main():
    for img_path in images:
        print(f"\n=== {Path(img_path).parent.name}/image.png ===")
        text = await ocr_image(img_path)
        if text is None:
            print("winrt not available")
            break
        print(text if text.strip() else "(no text detected)")

asyncio.run(main())