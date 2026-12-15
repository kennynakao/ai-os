# Ask AI OS on Linux

Open a review window directly from the Xfce desktop. For example, highlight a confusing paragraph in Chromium, press **Ctrl+Alt+A**, and choose **Explain**. Edit the instructions, choose **Create draft**, then check the selected model before pressing **Send**. The shortcut reads the current primary selection once. You can leave the clipboard alone.

## Work with files

1. In **Files** (Thunar), select one to four text documents. Try two Markdown drafts, a CSV and a note, or a Python file and its error log.
2. Right-click the selection and choose **Ask AI OS**. Pick **Compare**, **Debug**, **Summarize** or another action. Choose **Find lines** for local file search without a model.
3. Review the source names and the instructions. **Import & draft** saves the chosen copies to **Data map** and opens an editable prompt. The original files stay untouched. **Send** starts the task.

Use non-empty UTF-8 text files of up to 250,000 bytes each. The menu covers common document and source extensions. For other plain text files, use the terminal command. Folders, symbolic links, binary data and oversized files are rejected. Text selections can contain up to 6,000 characters. When the selection and instructions exceed the composer limit, the review window offers to import the selection as a file.

## Terminal and Pi

The Linux VM and newly built Raspberry Pi OS desktop images include the same command. Use it as your regular desktop user from a graphical session.

```sh
aios-ask --files "$HOME/Documents/Brief.md" "$HOME/Documents/Revision.md"
```

The managed Xfce VM installs the context menu and keyboard shortcut. Pi OS keeps its usual desktop. On a desktop that supports primary selection, you can assign `aios-ask --selection` to a shortcut. Some apps and Wayland sessions restrict this access. If the selection is unavailable, paste into the AI OS composer and choose **Quick actions**.

## What stays local

The helper passes only selected text, file names and contents to the local workspace. A one-use ID opens the review window. Unclaimed selections expire after two minutes or a server restart. Closing the review before importing leaves no new file in the Data map. Once imported, copies persist there independently of the chat until you delete them. The usual model routing and cloud approval settings apply when you send.

## Shortcut conflicts

The VM adds its bindings once per managed profile. If **Ctrl+Alt+A** was already assigned, open **Settings → Keyboard → Application Shortcuts**, then choose a free combination for `/usr/local/bin/aios-ask --selection`. To change which file types appear, open **Edit → Configure custom actions** in Thunar. Use `/usr/local/bin/aios-ask --files %F` as the command with a file count of `1-4`. Thunar supplies each selected file as its own argument.
