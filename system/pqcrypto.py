"""Small OpenSSL EVP binding for the local vault. No alternate plaintext mode.

The ML-KEM private key is its 64-byte seed. Decapsulation alone does not
authenticate a ciphertext. Verify the AES-GCM tag before using any plaintext.
Native scratch space is wiped. Python bytes and interpreter copies can persist.
"""
import ctypes as c
import sys
from contextlib import contextmanager
from functools import lru_cache


class CryptoError(RuntimeError):
    """Cryptography is unavailable or a vault operation failed."""


_ML = b"ML-KEM-768"
_SEED, _KEM_CT, _KEY, _NONCE, _TAG = 64, 1088, 32, 12, 16
_P, _I, _Z = c.c_void_p, c.c_int, c.c_size_t
_R = c.byref


class _Param(c.Structure):
    # OSSL_PARAM from openssl/core.h
    _fields_ = [("key", c.c_char_p), ("type", c.c_uint), ("data", _P),
                ("size", _Z), ("return_size", _Z)]


def _bind(path):
    lib = c.CDLL(path)

    def bind(name, result, *args):
        fn = getattr(lib, name)
        fn.restype = result
        fn.argtypes = args

    bind("OpenSSL_version_num", c.c_ulong)
    if not 0x30500000 <= lib.OpenSSL_version_num() < 0x50000000:
        raise OSError("OpenSSL 3.5+ required")
    bind("ERR_clear_error", None)
    bind("EVP_PKEY_Q_keygen", _P, _P, _P, c.c_char_p)
    bind("EVP_PKEY_get_octet_string_param", _I, _P, c.c_char_p, _P, _Z, c.POINTER(_Z))
    bind("EVP_PKEY_CTX_new_from_name", _P, _P, c.c_char_p, _P)
    bind("EVP_PKEY_CTX_new_from_pkey", _P, _P, _P, _P)
    bind("EVP_PKEY_fromdata_init", _I, _P)
    bind("EVP_PKEY_fromdata", _I, _P, c.POINTER(_P), _I, c.POINTER(_Param))
    bind("EVP_PKEY_free", None, _P)
    bind("EVP_PKEY_CTX_free", None, _P)
    bind("EVP_PKEY_encapsulate_init", _I, _P, _P)
    bind("EVP_PKEY_decapsulate_init", _I, _P, _P)
    bind("EVP_PKEY_encapsulate", _I, _P, _P, c.POINTER(_Z), _P, c.POINTER(_Z))
    bind("EVP_PKEY_decapsulate", _I, _P, _P, c.POINTER(_Z), _P, _Z)
    bind("EVP_CIPHER_CTX_new", _P)
    bind("EVP_CIPHER_CTX_free", None, _P)
    bind("EVP_aes_256_gcm", _P)
    bind("EVP_CipherInit_ex2", _I, _P, _P, _P, _P, _I, _P)
    bind("EVP_CipherUpdate", _I, _P, _P, c.POINTER(_I), _P, _I)
    bind("EVP_CipherFinal_ex", _I, _P, _P, c.POINTER(_I))
    bind("EVP_CIPHER_CTX_ctrl", _I, _P, _I, _I, _P)
    return lib


@lru_cache(1)
def _lib():
    if sys.platform == "darwin":
        paths = [f"{root}/opt/openssl@{v}/lib/libcrypto.{v}.dylib"
                 for root in ("/opt/homebrew", "/usr/local") for v in (3, 4)]
    elif sys.platform.startswith("linux"):
        paths = ["libcrypto.so.3", "libcrypto.so.4"]
    else:
        paths = []
    for path in paths:
        try:
            return _bind(path)
        except (OSError, AttributeError):
            continue
    raise CryptoError("Install OpenSSL 3.5 or later with ML-KEM-768 and AES-256-GCM.")


def _check(ok):
    if not ok:
        raise CryptoError("Vault cryptography failed. Check the key, data and OpenSSL provider.")


def _require(data, size=None):
    if type(data) is not bytes or (size is not None and len(data) != size) or len(data) > 0x7fffffe0:
        raise CryptoError("Invalid cryptographic input type or length.")


@contextmanager
def _scratch(n):
    buf = c.create_string_buffer(n)
    try:
        yield buf
    finally:
        c.memset(buf, 0, n)


def generate():
    """Create an ML-KEM-768 keypair and export its private seed."""
    lib = _lib()
    key = lib.EVP_PKEY_Q_keygen(None, None, _ML)
    try:
        _check(key)
        with _scratch(_SEED) as seed:
            n = _Z()
            _check(lib.EVP_PKEY_get_octet_string_param(key, b"seed", seed, _SEED, _R(n)) == 1)
            _check(n.value == _SEED)
            return seed.raw
    finally:
        lib.EVP_PKEY_free(key)
        lib.ERR_clear_error()


@contextmanager
def _kem(seed):
    _require(seed, _SEED)
    lib = _lib()
    pkey = _P()
    ctx = None
    load = lib.EVP_PKEY_CTX_new_from_name(None, _ML, None)
    try:
        _check(load and lib.EVP_PKEY_fromdata_init(load) == 1)
        with _scratch(_SEED) as data:
            data.raw = seed
            # OSSL_PARAM_OCTET_STRING, zero terminator and EVP_PKEY_KEYPAIR.
            params = (_Param * 2)(_Param(b"seed", 5, c.cast(data, _P), _SEED, -1), _Param())
            _check(lib.EVP_PKEY_fromdata(load, _R(pkey), 0x87, params) == 1 and pkey.value)
        ctx = lib.EVP_PKEY_CTX_new_from_pkey(None, pkey, None)
        _check(ctx)
        yield lib, ctx
    finally:
        lib.EVP_PKEY_CTX_free(ctx)
        lib.EVP_PKEY_CTX_free(load)
        lib.EVP_PKEY_free(pkey)
        lib.ERR_clear_error()


def encapsulate(private_bytes):
    """Return the encapsulation and a fresh 32-byte shared secret."""
    with _kem(private_bytes) as (lib, ctx), _scratch(_KEY) as shared:
        _check(lib.EVP_PKEY_encapsulate_init(ctx, None) == 1)
        ct = c.create_string_buffer(_KEM_CT)
        n, m = _Z(_KEM_CT), _Z(_KEY)
        _check(lib.EVP_PKEY_encapsulate(ctx, ct, _R(n), shared, _R(m)) == 1)
        _check(n.value == _KEM_CT and m.value == _KEY)
        return ct.raw, shared.raw


def decapsulate(private_bytes, kem_ct):
    """Return the shared secret. A wrong key can still yield 32 bytes."""
    _require(kem_ct, _KEM_CT)
    with _kem(private_bytes) as (lib, ctx), _scratch(_KEY) as shared:
        _check(lib.EVP_PKEY_decapsulate_init(ctx, None) == 1)
        n = _Z(_KEY)
        _check(lib.EVP_PKEY_decapsulate(ctx, shared, _R(n), kem_ct, _KEM_CT) == 1)
        _check(n.value == _KEY)
        return shared.raw


def _gcm(key, nonce, data, aad, seal):
    _require(key, _KEY)
    _require(nonce, _NONCE)
    _require(data)
    _require(aad)
    if not seal:
        if len(data) < _TAG:
            raise CryptoError("Missing authentication tag.")
        data, tag = data[:-_TAG], data[-_TAG:]
    lib = _lib()
    ctx = lib.EVP_CIPHER_CTX_new()
    try:
        cipher = lib.EVP_aes_256_gcm()
        _check(ctx and cipher)
        _check(lib.EVP_CipherInit_ex2(ctx, cipher, key, nonce, int(seal), None) == 1)
        n, last = _I(), _I()
        if aad:
            _check(lib.EVP_CipherUpdate(ctx, None, _R(n), aad, len(aad)) == 1)
        with _scratch(len(data) + 32) as buf:
            if not seal:
                _check(lib.EVP_CIPHER_CTX_ctrl(ctx, 0x11, _TAG, tag) == 1)  # AEAD_SET_TAG
            _check(lib.EVP_CipherUpdate(ctx, buf, _R(n), data, len(data)) == 1)
            _check(n.value == len(data))
            if lib.EVP_CipherFinal_ex(ctx, _R(buf, n.value), _R(last)) != 1:
                raise CryptoError("Vault authentication failed. Verify your key and saved data.")
            _check(last.value == 0)
            if seal:
                _check(lib.EVP_CIPHER_CTX_ctrl(ctx, 0x10, _TAG, _R(buf, n.value)) == 1)  # GET_TAG
            return buf[:n.value + (_TAG if seal else 0)]
    finally:
        lib.EVP_CIPHER_CTX_free(ctx)
        lib.ERR_clear_error()


def encrypt(key, nonce, plaintext, aad):
    """Return ciphertext followed by a 16-byte tag. Never reuse a key/nonce pair."""
    return _gcm(key, nonce, plaintext, aad, True)


def decrypt(key, nonce, ciphertext_with_tag, aad):
    return _gcm(key, nonce, ciphertext_with_tag, aad, False)
