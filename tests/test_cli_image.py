"""Boundary checks for the attachment envelope. Pixel decoding is a client step."""
import base64
from pathlib import Path
import struct
import unittest
import zlib

from system import cli_image


def chunk(tag, data):
    return (struct.pack('>I', len(data)) + tag + data
            + struct.pack('>I', zlib.crc32(tag + data)))


def png(width=1, height=1, more=b''):
    return (b'\x89PNG\r\n\x1a\n'
            + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 0, 0, 0, 0))
            + more + chunk(b'IDAT', zlib.compress(b'\0\0')) + chunk(b'IEND', b''))


def parse(data):
    return cli_image.parse(base64.b64encode(data).decode())


class ImageChecks(unittest.TestCase):
    def test_png_size_limit(self):
        room = cli_image.MAX_BYTES - len(png()) - 12
        data = png(more=chunk(b'raNd', bytes(room)))
        self.assertEqual(parse(data).data, data)
        with self.assertRaises(ValueError):
            parse(png(more=chunk(b'raNd', bytes(room + 1))))

    def test_reject_motion_crc_extra_data_and_extremes(self):
        malformed = png()[:-1] + b'\0'
        for data in (png(4097, 1), png(1, 4097), png(0, 1), malformed, png() + b'x',
                     png(more=chunk(b'acTL', struct.pack('>II', 2, 1))),
                     png(more=chunk(b'fdAT', b'\0'*4))):
            with self.assertRaises(ValueError):
                parse(data)

    def test_jpeg_marker_walk(self):
        image = (Path(__file__).resolve().parents[1] /
                 'desktop/overlay/usr/share/ai-os/backgrounds/sundown.jpg').read_bytes()
        self.assertEqual(parse(image).mime, 'image/jpeg')
        start = image.index(b'\xff\xda')
        for data in (image[:-1], image+b'x', image[:start]+b'\xff\xd9',
                     image[:start+2]+b'\0\1'+image[start+4:]):
            with self.assertRaises(ValueError):
                parse(data)
