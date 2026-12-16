# Evidence for saved workspace encryption

The workspace uses **ML-KEM-768 for key establishment and AES-256-GCM for encryption at rest**. The protected object is a saved snapshot containing context notes, chats, imported text, preferences, events and workflows. A person holding only the database file lacks the key required to open it.

## How a snapshot is protected

1. [The OpenSSL binding](../system/pqcrypto.py) invokes the [ML-KEM-768 implementation](https://docs.openssl.org/3.5/man7/EVP_PKEY-ML-KEM/) of [NIST FIPS 203](https://csrc.nist.gov/pubs/fips/203/final). Each write produces a fresh 32-byte shared secret and a 1,088-byte capsule. The workspace performs both sides locally. This follows the separation between key establishment and data encryption described in [NIST SP 800-227](https://csrc.nist.gov/pubs/sp/800/227/final).
2. [The vault](../system/vault.py) derives a 32-byte encryption key with [HKDF-SHA-256](https://www.rfc-editor.org/rfc/rfc5869). It uses a separate local secret as the extraction salt and binds the expansion to the snapshot format and header. The application defines this combination and file format.
3. AES-256-GCM uses a fresh 96-bit nonce and a 128-bit tag. The format version, workspace identifier, capsule and nonce are authenticated as associated data. The vault verifies the tag before parsing saved values. See [NIST SP 800-38D](https://csrc.nist.gov/pubs/sp/800/38/d/final). A missing key, unavailable provider or failed authentication stops loading.

## Research and assurance limits

[Bos et al., CRYSTALS–Kyber](https://eprint.iacr.org/2017/634.pdf) describe the module-lattice KEM behind the design. The interoperability target here is the final FIPS 203 specification. [Almeida et al., Formally verifying Kyber, Episode V](https://eprint.iacr.org/2024/843) present machine-checked results for ML-KEM and specific Jasmin implementations. Their proofs do not cover this Python binding, the installed OpenSSL build, key storage or the application’s snapshot format. This application has no FIPS certificate, independent security audit or formal verification.

**The VM disk holds both the key file and the database.** Encrypt the disk and protect backups. The same account can unlock the workspace. The format cannot detect replay of an earlier valid snapshot. [Agent files and recovery records](agent-files.md) remain ordinary plaintext. The vault also excludes source files outside the database, screenshots, process memory, network traffic and content approved for cloud processing. See [key recovery and migration](vault.md).

## Reproduce the checks

Run from the repository root with the intended Python environment active.

~~~sh
python3 -B -m system.pqcrypto
python3 -B -m unittest discover -s tests -p 'test_pqcrypto.py' -v
python3 -B -m unittest discover -s tests -p 'test_vault.py' -v
python3 -B -m unittest discover -s tests -p 'test_portability.py' -v
~~~

These checks cover seed import, encapsulation, an AES-GCM known answer, tamper detection, migration, failed writes and recovery. The default tests compare both generated keys against digests of NIST sample 26. Follow the [pinned sample instructions](platforms.md#reproduce-the-provider-checks) for the optional batch of 25 key generation and 10 decapsulation cases. Confirm the batch ran instead of reporting a skip. The reference samples check agreement with published outputs. They cannot establish protection against every threat.
