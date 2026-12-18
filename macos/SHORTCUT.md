# Ask AI OS about selected text

With the native Mac app running, select text in another app and press **Control–Option–A**. Release A to open **Ask AI OS** in the personal workspace. Review the source and instructions, then decide whether to create a draft. The shortcut never presses Send. The limit is 6,000 Unicode code points. Existing drafts retain their normal replacement confirmation.

**File → Selection Shortcut** offers Control–Option–A, Control–Shift–A, Control–Option–Shift–A, and Off. The key is the physical A position on a US keyboard. AI OS remembers the choice. If the menu says Unavailable, choose a different combination or free the preferred one in the other app and select it again. A failed switch leaves a working registration in place. Off unregisters the key immediately. Quitting releases it too.

## Privacy and permissions

macOS requires Accessibility permission for the global shortcut to obtain selected text from another app. This is a broad permission. Only grant it if you trust this build. On the first shortcut attempt without permission, AI OS offers to open System Settings. It does not change permissions or retry the selection automatically. After making your choice, select the text again and press the shortcut. A replacement build may require renewed authorization.

For a route without Accessibility, select text in a supporting app and choose **Services → Ask AI OS About Selection** in that app’s menu. The Service uses only the selection that the sending app provides. If the Service is missing, launch the installed app once and check the Services list in Keyboard Shortcuts. The Service remains available when the global shortcut is Off.

The shortcut registers one Carbon hotkey. It reads the focused element’s selected text only when invoked and skips secure input. It never simulates Copy, monitors keystrokes, or reads the general clipboard. Some apps don’t expose selections. In those apps, you can copy text yourself and use **File → Ask AI OS About Copied Text**. Only that explicit command reads the general clipboard.

## Verification

Add `--check-shortcut` to an isolated native `--test` run. This checks the service selector, Unicode limit, invalid input, and the rendered review with a unique temporary pasteboard. Smoke mode skips global registration and never queries Accessibility. For manual verification, try a disposable selection in TextEdit, cancel the review, switch combinations, then turn the shortcut off. Confirm that other shortcuts stay available.
