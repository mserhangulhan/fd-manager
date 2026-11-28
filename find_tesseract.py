"""Find tesseract.exe on the system."""
import os
from pathlib import Path

# Common locations
locations = [
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    r"C:\Users\MURAT\AppData\Local\Programs\Tesseract-OCR\tesseract.exe",
    r"C:\tesseract\tesseract.exe",
]

for loc in locations:
    if os.path.exists(loc):
        print(f"Found: {loc}")

# Search in AppData
try:
    appdata = os.environ.get('LOCALAPPDATA', '')
    for root, dirs, files in os.walk(appdata):
        if 'tesseract.exe' in files:
            print(f"Found: {os.path.join(root, 'tesseract.exe')}")
            break
except Exception as e:
    print(f"Search failed: {e}")
