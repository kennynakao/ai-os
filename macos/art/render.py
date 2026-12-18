"""Regenerate the macOS icon with Python 3, Pillow, NumPy and Xcode command line tools."""
from pathlib import Path
import subprocess
import tempfile

import numpy as np
from PIL import Image, ImageFilter

ART = Path(__file__).resolve().parent
N = 1024


def ring(tmp):
    # Use the workspace's mesh renderer for a higher resolution, less tilted
    # view. A different studio gradient gives the still image its blue finish.
    source = (ART.parents[1] / 'scripts/ring.cpp').read_text()
    source = (source.replace("size = 192, samples = 3", "size = 1024, samples = 2")
              .replace("288, across = 112", "960, across = 424")
              .replace(".43+.15*sin(time)", ".21")
              .replace("-.4+.15*cos(time)", "-.29")
              .replace("for(int i=0;i<64;++i) frame(i*tau/64);", "frame(0);"))
    exe = tmp / "mesh"
    subprocess.run(["c++", "-std=c++17", "-O3", "-x", "c++", "-", "-o", exe],
                   input=source.encode(), check=True)
    raw = subprocess.check_output([exe])
    pic = Image.frombytes("RGBA", (N, N), raw)
    pic = pic.crop(pic.getbbox())
    pic.thumbnail((642, 642), Image.Resampling.LANCZOS)
    canvas = Image.new('RGBA', (N, N))
    canvas.paste(pic, ((N-pic.width)//2, (N-pic.height)//2-8))
    return canvas


def band(x):
    return np.exp(-x*x)


def color(rgb):
    return np.array(rgb, dtype=np.float32)


def rgba(rgb, alpha):
    return Image.fromarray(np.dstack((rgb, alpha*255)).clip(0, 255).astype('uint8'))


def blur(mask, radius):
    return np.asarray(mask.filter(ImageFilter.GaussianBlur(radius)), dtype=np.float32) / 255.


def render(mesh):
    axis = (np.arange(N, dtype=np.float32)+.5-N/2)/412
    x, y = np.meshgrid(axis, axis)
    d = 1-(abs(x)**5 + abs(y)**5)**.2
    tile = np.clip(412*d+.5, 0, 1)
    base = color([4, 9, 34]) + band((x+.65)*.94)[...,None]*band((y+1)*1.55)[...,None]*color([16,49,94])
    base += band((x-.55)*1.5)[...,None]*band((y-.93)*2.1)[...,None]*color([27,23,99])
    base += (band(d/.036)*(1-y*.32)+band((d-.006)/.003)*1.35)[...,None]*color([43,71,100])
    mask = mesh.getchannel('A')
    base += blur(mask, 75)[...,None]*color([10,75,164])
    base *= 1-.74*np.roll(blur(mask, 25), 28, axis=0)[...,None]
    base += blur(mask, 8)[...,None]*color([31,83,147])
    shadow = np.roll(blur(Image.fromarray((tile*255).astype('uint8')), 17), 13, axis=0)
    result = rgba(base*0, shadow*.35)
    result.alpha_composite(rgba(base, tile))
    values = np.array(mesh, dtype=np.float32)
    levels = [0,50,85,115,159,194,225,248,255]
    colors = np.array([[3,3,22],[13,14,83],[28,45,163],[41,103,232],[88,174,255],
                       [147,221,255],[204,247,255],[249,255,255],[255,255,255]])
    surface = np.stack([np.interp(values[:,:,1], levels, c) for c in colors.T], axis=-1)
    surface += (band((values[:,:,0]-values[:,:,1]-12)/12)*band((values[:,:,1]-135)/90))[...,None]*color([62,-18,8])
    result.alpha_composite(rgba(surface, values[:,:,3]/255.))
    return result


with tempfile.TemporaryDirectory() as directory:
    tmp = Path(directory)
    icon = render(ring(tmp))
    icon.save(ART / 'AIOS.png')
    folder = tmp / "AIOS.iconset"
    folder.mkdir()
    for size in (16, 32, 128, 256, 512):
        for scale, suffix in [(1, ""), (2, "@2x")]:
            icon.resize((size*scale,)*2, Image.Resampling.LANCZOS).save(
                folder / f"icon_{size}x{size}{suffix}.png")
    subprocess.run(["iconutil", "-c", "icns", str(folder), "-o", str(ART / "AIOS.icns")], check=True)
