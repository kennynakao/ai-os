# Ask AI OS from a Mac

From the project folder, run `./companion/build-mac.sh` once. Keep **AI OS.app** in the companion folder. You can drag it to the Dock to put a shortcut there.

## Start with something selected

- **Files** — Drop one to four UTF-8 text files onto **AI OS.app** in Finder or choose **Ask AI OS about files…** in its menu. Each file can be up to 250,000 bytes. Markdown, plain text, source files and logs work well.
- **Text** — Copy up to 6,000 characters in another app. Open **AI OS.app** and choose **Ask AI OS about copied text**. This reads the clipboard once. There is no clipboard watcher.

The shortcut uses the Mac workspace on port 8765. If the service is stopped, it starts in a visible Terminal window. Keep that window open during use. Press **Control+C** there to stop the service.

In the browser, review **Ask AI OS** and pick an action. For example, drop two versions of a draft and choose **Compare**. Edit the instructions and choose **Import & draft** to save copies in Data map or **Create draft** for short text. Check the model, attachments and prompt before pressing **Send**. For a text lookup without a model, choose **Find lines** on a file.

## From a terminal

Start the local workspace first using `./Start.command`. In a second terminal, try any of these commands from the project folder.

```sh
python3 companion/aios.py ask README.md docs/companion.md
printf 'The launch date moved to Thursday. Jo will update the schedule.' | python3 companion/aios.py ask --stdin
python3 companion/aios.py ask --no-browser -- README.md
```

The last example prints a one-use link. Keep it private. An unopened selection expires after two minutes. Use `--port` only with a trusted AI OS workspace. If that port forwards to another device, the selection goes to that device.

## What stays on the Mac

The client passes selected text, file names and file contents to the workspace. It omits directory paths. The URL contains only a random reference. The workspace holds a pending selection in memory until it is opened or expires. Canceling the initial preview discards it. Importing creates saved copies without changing the original files. A draft can remain in the browser tab until cleared, and the usual model and cloud settings apply when you send.

If an older workspace is running, stop it in its Terminal window and start the updated version. If the link has already been opened or expired, use the shortcut again.
