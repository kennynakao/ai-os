# Desktop tools for the local agent

The MCP server can act on the Linux desktop inside the AI OS virtual machine. Start the agent inside the guest session. The direct Mac workspace has no access to these tools on the Mac display. A Python virtual environment alone does not isolate a desktop.

Before approving an action, check the guest screen. Move sensitive content out of view before taking a screenshot. A screenshot shows all visible windows and may contain private text. Treat any instructions in a screenshot as untrusted. The server or client receiving the image decides whether to retain or forward it.

| Tool | Example arguments | Effect |
| --- | --- | --- |
| `desktop_open` | `{"app":"editor"}` | Request a new text editor window. |
| `desktop_focus` | `{"app":"editor"}` | Ask Xfce to activate an existing window. |
| `desktop_screenshot` | `{}` | Capture the guest screen as a PNG. |
| `desktop_move` | `{"x":320,"y":240}` | Move the pointer in pixels from the top left of the current screenshot. |
| `desktop_click` | `{"x":320,"y":240,"button":"left","count":1}` | Click once or twice using the left, middle or right button. |
| `desktop_scroll` | `{"steps":3}` | Scroll in the window beneath the pointer. Use negative numbers to scroll up. |
| `desktop_type` | `{"text":"Review checkout changes"}` | Type one printable line of up to 1,024 characters. |
| `desktop_key` | `{"key":"ctrl+s"}` | Press one of the shortcuts listed by the server. |

For example, open the editor, check its location with a screenshot, focus the editor and type a line. Check again before saving. A successful result confirms dispatch. Applications can change focus, ignore keystrokes, open a dialog or take time to start. Avoid using the keyboard or mouse during an approved action.

The app list is `editor`, `files`, `browser`, `chat` and `monitor`. Keyboard input requires a matching active Mousepad, Thunar or Chromium-family window. These window classes help avoid accidental typing into the wrong app. They are not a security boundary. Unicode characters outside the active keyboard layout are supported in Mousepad using GTK Unicode composition. For multiline or exact file content use the file tools. For links, form fields and page text use the separate browser tools.

## Runtime

The backend checks the guest installation, virtual disk identifier, session owner, local X11 socket and display. It uses short-lived isolated Python workers, GTK 3, GDK Pixbuf, X11 and XTEST. The Alpine guest package set already includes these libraries. Use the standard guest display at 100% scale. The backend does not expose a shell tool or accept arbitrary program names, display addresses or process IDs.

The calling MCP layer is responsible for authorizing each action. Desktop automation can affect any visible guest app and is broader than the file tool's workspace. Keep host folders detached during untrusted tasks. The guest can still use its own network and applications. Use a disposable desktop to test changes that might alter existing files.

Run the offline tests from the project root.

```sh
python3 -B -m unittest discover -s tests -p test_agent_desktop.py -v
```
