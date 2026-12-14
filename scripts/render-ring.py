"""Rebuild web/ring.webp offline with a C++17 compiler and Pillow."""
import os
from pathlib import Path
import subprocess
import tempfile

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as directory:
    exe = Path(directory) / "render"
    subprocess.run([os.getenv("CXX", "c++"), "-std=c++17", "-O3",
                    str(ROOT / "scripts/ring.cpp"), "-o", str(exe)], check=True)
    raw = subprocess.check_output([str(exe)])
atlas = Image.new("RGBA", (1536, 1536))
stride = 192 * 192 * 4
assert len(raw) == stride * 64
for i in range(64):
    image = Image.frombytes("RGBA", (192, 192), raw[i * stride:(i + 1) * stride])
    left, top, right, bottom = image.getbbox()
    if min(left, top, 192 - right, 192 - bottom) < 2:
        raise ValueError(f"Clipped ring frame {i}")
    atlas.paste(image, ((i % 8) * 192, (i // 8) * 192))
atlas.save(ROOT / "web/ring.webp", quality=91, method=4)
