# Files in the agent folder

Give the assistant a dedicated working folder. Put a copy of a task’s source files there and keep credentials, workspace keys and unrelated personal files elsewhere. The operator chooses this folder when starting the tools. The model supplies relative paths inside it.

The files and recovery records here are ordinary plaintext so desktop applications can open them. [Saved context encryption](vault.md) covers the separate workspace database. A model or MCP client receiving file contents can read them. Check its access and destination before sharing a file.

## Typical request

> Find checkout.md, change the line “Charge on tap” to “Disable Pay until the order finishes”, and keep a copy of the original.

The agent calls `file_find` with the name fragment, reads the matching path and copies it to a new name. It passes the revision from the read to `file_replace`. If someone has changed the file in the meantime, the agent needs to read it again. The existing file stays intact on a revision mismatch.

| Tool | Arguments | Result |
| --- | --- | --- |
| `file_list` | Optional `path` | Visible names and types in one folder |
| `file_find` | `query`, optional `path` | Recursive, case-insensitive name matches |
| `file_read` | `path` | Text, byte size and SHA-256 revision |
| `file_write` | `path`, `text`, `revision` for existing files | Creates a new file or replaces the corresponding revision |
| `file_replace` | `path`, `old`, `new`, `revision` | Replaces one unique, exact match |
| `file_mkdir` | `path` | Creates one folder in an existing parent |
| `file_copy` | `path`, `destination` | Copies a text file to a new path |
| `file_move` | `path`, `destination`, `revision` | Moves or renames a text file |
| `file_trash` | `path`, `revision` | Moves text to private trash and returns a recovery ticket |
| `file_restore` | `ticket` | Restores a file to its original path if vacant |

Use `.` for the top folder when listing or searching. A response with `truncated` set to true means the scan reached its limit. Narrow the folder or search. A scan examines up to 4,000 entries and returns up to 100 hits. The path limit is 20 components and 1,024 UTF-8 bytes. Text is limited to 250,000 bytes per file. The tools preserve line endings and create files with owner-only permissions. They do not preserve executable bits, file timestamps or extended attributes.

## Recovery

Save the ticket returned by `file_trash`. It works after restarting the workspace. `file_write` with a revision and `file_replace` also save the exact prior bytes as a recovery record before they change the file, and return its ticket as `backup`. The Agent panel uses that record for **Undo edit**, which applies only while the file still has the revision the edit produced. These records appear in the Agent **Trash** list. If the original path has been reused, rename the replacement before restoring. The folder’s hidden `.agent-trash` directory contains one record per ticket. The first line gives the original relative path, followed by the file’s text. There is no automatic purge or permanent delete tool. A human can manage these records directly.

## Operating limits

File tools support macOS and Linux filesystems with directory descriptors, hard links, file locks and Unix ownership. They use fixed directory handles, reject traversal and symlink components, skip hard-linked files and devices, and refuse hidden and common private file names. The name filter cannot identify every secret. Use a dedicated folder owned by the current account, with no other writers or nested mounts. Avoid concurrent edits in other programs.

The lock coordinates cooperating tool processes. A move, restore or trash operation writes and flushes its new copy before removing the source. A power failure or conflicting editor may leave two copies. Inspect both before retrying. The folder restriction covers these file tools only. Other desktop programs running as the same account may have additional access.
