# Saved workspace encryption

Version 0.9 stores the workspace as one authenticated, encrypted file. The Context editor, history, search, workflows and connected clients use the same unlocked workspace. There is no password prompt. The app reads a private key owned by the account running the workspace.

## Before upgrading

Version 0.9.1 added message receipts to the encrypted workspace. A receipt links a send attempt to its saved conversation. Version 0.9.2 adds upload receipts when you first import or save a file through the updated client. Each receipt contains a random request ID, a digest of the selection, the resulting file IDs and a timestamp. It contains no extra copy of the text or filenames. A new upload removes receipts older than seven days.

Version 0.9.4 saves installed instructions, skill names and source links in the encrypted workspace. The table is omitted when empty. Builds through 0.9.3 cannot open a snapshot containing installed skills. Remove all skills in 0.9.4 to omit the table on the next save. Names of previously used skills and their identifiers remain in the activity for the corresponding chats.

**Back up before upgrading.** Version 0.9.0 cannot open snapshots containing message receipts. Version 0.9.1 cannot open snapshots containing upload receipts. Keep the pre-upgrade workspace, lock file and matching key together in a protected backup. To roll back, restore that backup separately. Changes since the backup remain in the newer workspace.

Stop the old app or shut down the VM. Keep a protected backup. For an existing Linux guest, back up the stopped VM disk. For a direct Mac workspace, back up the closed data directory including any SQLite sidecar files. Earlier backups can still contain plaintext.

Use **Launch-Workspace.command** from the updated build to start Linux with the updated app. Choose your existing trusted installation if prompted. For direct Mac chat, start this build with **Start.command**. A separate checkout starts with its own empty data directory unless you point AIOS_HOME at an existing workspace.

The first open of a supported legacy workspace checks the database, includes committed WAL records, rebuilds it in memory, then verifies an encrypted snapshot before replacing the old file. Older builds cannot open the new format. If the app reports a problem, stop it and check the original workspace, key permissions and OpenSSL version. Never delete a key or replace it with a new one to resolve an error.

## Where to back up

| Environment | Saved data directory | Key directory |
| --- | --- | --- |
| Linux desktop | ~/.local/share/ai-os | ~/.config/ai-os/keys |
| Mac chat | .runtime/data in the app folder | ~/.config/ai-os/keys in the Mac account |
| System service | /var/lib/ai-os | /var/lib/ai-os-keys/keys |

Keep **workspace.sqlite3** and its **workspace.sqlite3.lock** file together. The lock file records the workspace identifier. The matching key filename is that 32-character hexadecimal identifier plus .key. To identify it without printing any secret, run the following in the closed data directory.

~~~sh
python3 -c 'from pathlib import Path; p=Path("workspace.sqlite3"); f=p.open("rb"); assert f.read(8)==b"AIOS-PQ\x01"; print(f.read(16).hex()+".key")'
~~~

Store the matching key backup separately in an encrypted location. To restore, stop the app and restore both data files together, then restore the matching key to the key directory with the original owner, mode 0700 on the directory and 0600 on the key. Losing this key makes the encrypted workspace unrecoverable. For direct launches, AIOS_KEY_DIR selects a separate absolute private directory and must point to the correct key location every time. Use a filesystem that supports file ownership, private permissions and hard links for the key. Keep keys outside shared folders and off any removable disk containing the data.

## What this protects

The encrypted snapshot includes the local context note, saved chat titles, prompts, answers, imported text and filenames, preferences, events, model counters, workflow definitions and run history. Unsent prompts stay in the tab's memory when switching chats. Reloading clears them. Existing browser or operating system recovery data can retain older material.

A copy of the encrypted database alone cannot supply the key. Anyone able to read the key and the database, access the open workspace or run code as the same user can read the data. **The Linux VM disk contains both the key and the database.** Use full-disk encryption for the laptop and portable drive. File size, write timing and the workspace identifier remain visible. This preview cannot detect restoring an older, valid snapshot of the same workspace.

This feature covers storage. It leaves original source files, shared folders, exported files, RAM, swap, browser caches and provider logs outside its protection. It does not change transport security or create end-to-end encryption. Keep the service on loopback. Use the SSH setup for remote access. A provider can read content approved for cloud processing. The local Context note stays out of automatic cloud requests. Text you paste or attach can still include private material.

## Implementation and checks

SQLite runs in memory. The app stores table data as typed values and rebuilds the schema from its own code. Every durable write uses a new ML-KEM-768 encapsulation, HKDF-SHA-256 with a separate local secret, a fresh 96-bit nonce and AES-256-GCM with a 128-bit authentication tag. The authenticated header binds the version, workspace identifier, encapsulation and nonce. The 96-byte key file contains the 64-byte private ML-KEM seed and the 32-byte local secret. The key file relies on account permissions and disk protection.

A single lock serializes access. A same-directory encrypted temporary file is flushed and atomically renamed. The app stops on invalid authentication or a missing key. It keeps no plaintext fallback. It reads and writes whole snapshots, so CPU, memory and write cost grow with the archive. Use this design for the prototype and benchmark larger archives before deployment.

The preview requires OpenSSL 3.5 or newer with ML-KEM-768 and AES-256-GCM. The direct Mac build looks for Homebrew OpenSSL 3 or 4. Linux uses libcrypto.so.3 or libcrypto.so.4. The OpenSSL binding and this application format have not undergone an independent security audit.

Run **Run Tests.command** with the desktop stopped. The suite creates temporary workspaces and keys. Tests exercise the cryptographic provider, tampering, key loss, recovery, migration, concurrent editing, transaction failures and local versus cloud routing.

References include [NIST FIPS 203](https://csrc.nist.gov/pubs/fips/203/final), [NIST SP 800-227](https://csrc.nist.gov/pubs/sp/800/227/final), [NIST SP 800-38D](https://csrc.nist.gov/pubs/sp/800/38/d/final), [RFC 5869](https://www.rfc-editor.org/rfc/rfc5869) and the [OpenSSL ML-KEM documentation](https://docs.openssl.org/3.5/man7/EVP_PKEY-ML-KEM/).
