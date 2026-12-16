"""Exercise the real OpenSSL provider using only ephemeral keys."""
from concurrent.futures import ThreadPoolExecutor
import os
import unittest
from unittest.mock import patch

from system import pqcrypto as pq


def flip(raw):
    return bytes([raw[0] ^ 1]) + raw[1:]


class CryptoTests(unittest.TestCase):
    def test_kem_and_implicit_rejection(self):
        seed = pq.generate()
        self.assertEqual(len(seed), 64)
        ct, key = pq.encapsulate(seed)
        self.assertEqual((len(ct), len(key)), (1088, 32))
        self.assertEqual(pq.decapsulate(seed, ct), key)
        ct2, key2 = pq.encapsulate(seed)
        self.assertNotEqual(ct, ct2)
        self.assertNotEqual(key, key2)
        plaintext = b"workspace text"
        nonce = os.urandom(12)
        data = pq.encrypt(key, nonce, plaintext, b"v1")
        for wrong in (pq.decapsulate(seed, flip(ct)), pq.decapsulate(pq.generate(), ct)):
            self.assertNotEqual(key, wrong)
            with self.assertRaises(pq.CryptoError):
                pq.decrypt(wrong, nonce, data, b"v1")

    def test_aes_256_gcm_known_answer(self):
        # Standard all-zero one-block AES-256-GCM vector, 96-bit IV.
        expected = bytes.fromhex("cea7403d4d606b6e074ec5d3baf39d18"
                                 "d0d1c8a799996bf0265b98b5d48ab919")
        self.assertEqual(pq.encrypt(bytes(32), bytes(12), bytes(16), b""), expected)
        self.assertEqual(pq.decrypt(bytes(32), bytes(12), expected, b""), bytes(16))

    def test_gcm_authentication(self):
        key, nonce, aad = os.urandom(32), os.urandom(12), b"vault\0v1"
        sealed = pq.encrypt(key, nonce, b"\x00abc", aad)
        for obj in [(flip(key), nonce, sealed, aad), (key, flip(nonce), sealed, aad),
                    (key, nonce, sealed, flip(aad)), (key, nonce, flip(sealed), aad),
                    (key, nonce, sealed[:-1] + flip(sealed[-1:]), aad),
                    (key, nonce, sealed[:-1], aad)]:
            with self.assertRaises(pq.CryptoError):
                pq.decrypt(*obj)
        self.assertEqual(pq.decrypt(key, nonce, sealed, aad), b"\x00abc")

    def test_reject_malformed_arguments(self):
        for fn, args in [
            (pq.encapsulate, (bytes(63),)),
            (pq.decapsulate, (bytes(65), bytes(1088))),
            (pq.decapsulate, (bytes(64), bytes(1087))),
            (pq.decrypt, (bytes(32), bytes(12), bytes(15), b"")),
            (pq.encrypt, (bytes(31), bytes(12), b"", b"")),
            (pq.encrypt, (bytes(32), bytes(13), b"", b"")),
            (pq.encrypt, (bytes(32), bytes(12), None, b"")),
            (pq.encrypt, (bytes(32), bytes(12), b"", "text")),
        ]:
            with self.assertRaises(pq.CryptoError):
                fn(*args)

    def test_concurrent_contexts(self):
        seed = pq.generate()

        def round_trip(n):
            ct, key = pq.encapsulate(seed)
            message, iv = os.urandom(n), os.urandom(12)
            data = pq.encrypt(key, iv, message, ct)
            self.assertEqual(len(data), n + 16)
            self.assertEqual(pq.decrypt(pq.decapsulate(seed, ct), iv, data, ct), message)

        with ThreadPoolExecutor(max_workers=4) as executor:
            list(executor.map(round_trip, [0, 1, 3, 17, 250000, 256, 4096, 16]))

    def test_no_fallback_when_library_missing(self):
        with patch.object(pq, "_bind", side_effect=OSError):
            with self.assertRaisesRegex(pq.CryptoError, "OpenSSL"):
                pq._lib.__wrapped__()
