"""Provider, cross-platform startup and NIST ACVP sample checks. No network access."""
from contextlib import contextmanager
import ctypes as c
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from system import pqcrypto as pq, vault


# NIST ACVP-Server c719d09ba78c58c8a2083f0967c23fafb2e088bc
# gen-val/json-files/ML-KEM-keyGen-FIPS203/internalProjection.json, tgId 2, tcId 26.
# Compare digests of both published keys to avoid embedding 3.5 KB of test data.
D = "662F991D44C84D2580DD89393968EC2DDD33B905195C3596EC5293CD714F78CB"
Z = "C843F5583D31B7593C28859DA3A127764D124352B6A7CC5B87D74FFC22894E05"
EK_HASH = "1d36fae0368a910719b0a7f18524d0c4d4bad9f531a6b83d1b61ad2c37e1b165"
DK_HASH = "c9080ab64d442e821563837d4212f611ee0f7cdeca271e7f9623a4c7dd2c5a6a"


def _sample_hashes(seed):
    # This exercises the production key import, including OpenSSL's d || z order.
    with pq._kem(seed) as (lib, ctx):
        get_key = lib.EVP_PKEY_CTX_get0_pkey
        get_key.argtypes = [c.c_void_p]
        get_key.restype = c.c_void_p
        key = get_key(ctx)
        if not key:
            raise RuntimeError("No imported KEM key")
        result = []
        for field, size in ((b"pub", 1184), (b"priv", 2400)):
            buf = c.create_string_buffer(size)
            n = c.c_size_t()
            if lib.EVP_PKEY_get_octet_string_param(key, field, buf, size, c.byref(n)) != 1 or n.value != size:
                raise RuntimeError("Could not export the public sample for comparison")
            result.append(hashlib.sha256(buf.raw).hexdigest())
        return tuple(result)


@contextmanager
def _expanded_key(sample):
    # ACVP supplies expanded decapsulation keys for these cases. The workspace
    # stores seeds only, so adapt the test import and retain real EVP decapsulation.
    if len(sample) != 2400:
        raise ValueError("Unexpected ACVP private key length")
    lib = pq._lib()
    load = lib.EVP_PKEY_new_raw_private_key_ex
    load.argtypes = [c.c_void_p, c.c_char_p, c.c_char_p, c.c_void_p, c.c_size_t]
    load.restype = c.c_void_p
    pkey = load(None, b"ML-KEM-768", None, sample, len(sample))
    if not pkey:
        raise RuntimeError("ACVP sample import failed")
    ctx = None
    try:
        ctx = lib.EVP_PKEY_CTX_new_from_pkey(None, pkey, None)
        if not ctx:
            raise RuntimeError("No ACVP test context")
        yield lib, ctx
    finally:
        lib.EVP_PKEY_CTX_free(ctx)
        lib.EVP_PKEY_free(pkey)


class PortabilityTests(unittest.TestCase):
    def test_provider_round_trip(self):
        self.assertIn("OpenSSL", pq.self_check())

    def test_unavailable_posix_lock_stops_before_touching_files(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(vault, "fcntl", None):
            with self.assertRaisesRegex(vault.VaultError, "WSL2"):
                with vault.transaction(Path(tmp) / "workspace.sqlite3", ""):
                    self.fail("Unexpected transaction")
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_custom_library_requires_absolute_path_and_no_fallback(self):
        with patch.dict(os.environ, AIOS_LIBCRYPTO="relative/path"), patch.object(pq, "_bind") as bind:
            with self.assertRaisesRegex(pq.CryptoError, "absolute"):
                pq._lib.__wrapped__()
            bind.assert_not_called()
        path = str(Path("missing-libcrypto").resolve())
        with patch.dict(os.environ, AIOS_LIBCRYPTO=path), patch.object(pq, "_bind", side_effect=OSError) as bind:
            with self.assertRaisesRegex(pq.CryptoError, "AIOS_LIBCRYPTO"):
                pq._lib.__wrapped__()
            bind.assert_called_once_with(path)

    def test_nist_mlkem768_seed_import(self):
        self.assertEqual(_sample_hashes(bytes.fromhex(D + Z)), (EK_HASH, DK_HASH))

    @unittest.skipUnless(os.getenv("AIOS_ACVP_DIR"), "Optional NIST sample set, see docs/platforms.md")
    def test_nist_mlkem768_batch(self):
        root = Path(os.environ["AIOS_ACVP_DIR"])

        def group(mode, digest, index):
            raw = (root / f"ML-KEM-{mode}-FIPS203.json").read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(), digest)
            group = json.loads(raw)["testGroups"][index]
            self.assertEqual(group["parameterSet"], "ML-KEM-768")
            return group["tests"]

        keys = group("keyGen", "1708c2d54d17a53577cd56694c002ef7a6687baaf05d567a077fee770a56d713", 1)
        cases = group("encapDecap", "42d4cf0816c9998fd43259ffd28773944be096a94dff2140346fa3f6de75f055", 4)
        self.assertEqual((len(keys), len(cases)), (25, 10))
        for case in keys:
            with self.subTest(keygen=case["tcId"]):
                expected = tuple(hashlib.sha256(bytes.fromhex(case[field])).hexdigest() for field in ("ek", "dk"))
                self.assertEqual(_sample_hashes(bytes.fromhex(case["d"] + case["z"])), expected)
        with patch.object(pq, "_kem", _expanded_key):
            for case in cases:
                with self.subTest(decapsulate=case["tcId"]):
                    shared = pq.decapsulate(bytes.fromhex(case["dk"]), bytes.fromhex(case["c"]))
                    self.assertEqual(shared, bytes.fromhex(case["k"]))
