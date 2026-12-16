# Desktop actions in Workflows

Run the workspace inside the installed Linux virtual desktop. Add a desktop step in Workflows, then review the specific target when the run pauses. Each desktop action requires its own approval, including actions triggered by a file or chat event. Stop the run if the target is unexpected.

| Step | Example | Effect after approval |
| --- | --- | --- |
| Open an app | `{"action":"open_app","app":"editor"}` | Launches the guest text editor. |
| Focus an app | `{"action":"focus_app","app":"files"}` | Asks Xfce to bring an existing file manager window forward. |
| Open a page | `{"action":"open_url","url":"https://example.org/"}` | Opens the reviewed address in a new Chromium tab using a separate incognito profile. |

The complete app list is `browser`, `chat`, `editor`, `files`, and `monitor`. Files opens the guest home folder. Browser opens a blank window. Chat and Device Monitor use the workspace launcher and its existing profile. Focus looks for the frontmost matching guest application using window class and title. These are hints, so verify which window came forward before typing. Open the app first if no window matches.

## Review and privacy

The URL is literal. A workflow cannot insert the previous model response or file contents into it at execution time. Check the entire URL, including query parameters, before approving. A generated draft could already include private text in its suggested URL. Never approve an address that includes secrets.

Previewing a step performs no DNS lookup. After approval, the guest checks that an HTTP or HTTPS domain resolves to public addresses. The initial address must use an ASCII domain without credentials, custom ports, local names or IP literals. Network access is required to open a public page. The browser can follow redirects, fetch other resources and repeat DNS lookups. Apply network restrictions separately if the guest needs an outbound firewall. Incognito windows can share a session while open.

A successful request confirms that the command was dispatched. It cannot attest that a page loaded or that the window manager accepted the focus change. No page contents, cookies, clipboard data or screenshots are returned to the workflow. There is no step for arbitrary commands, keystrokes, mouse clicks, form submissions or controlling the Mac.

## Runtime

`system.desktop_actions.normalize(step)` validates the entire object and returns a fresh canonical preview. The workflow runner binds a single approval to the current step, then calls `execute(step, approved=True)`. Model output alone cannot grant approval. `available()` checks the guest installation marker, virtual system disk, local X11 display and session owner. Actions fail if these checks fail. Focus uses the guest's GTK and libwnck libraries in a bounded child process.

Run the offline checks from the project directory.

```sh
python3 -B -m unittest discover -s tests -p test_desktop_actions.py -v
```
