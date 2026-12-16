# Giving a local model its own workspace

Start the [current source build](platforms.md). The **Agent** button beside the chat controls opens a separate task in the same workspace. The shipping preview downloads linked from older releases predate this feature.

1. Open **Agent** and check the local model, working folder and available tools. The [first-launch helper](helper-setup.md) uses Qwen3 0.6B by default. You can select another installed local model. The planner does not use a paid provider.
2. Try “Create a file called hello.txt containing exactly Hello there”. Choose **Propose step**. Review the proposed file path and contents. The planner can make mistakes, particularly with multi-step tasks.
3. Choose **Allow step** to run exactly that proposal once. Check the returned path and size. **Next step** asks the model what to do with the last result. Each additional action needs separate approval. **Cancel** clears this task and closes its isolated browser. It cannot undo a completed action.
4. Try a new goal such as “Read hello.txt”. A text summary can omit details. The tool result is the source of truth.

The workspace keeps one task in memory for up to eight actions. Approvals expire after five minutes of inactivity. Closing the dialog hides a task. Reopen Agent to resume or cancel it. The planner receives the goal, completed tool names and a limited excerpt of the **latest** result. Screenshots are for human review. The bundled text model cannot see them. If the goal needs a larger planning model, select one from the local library.

## What the model can use

| Tool family | Scope | Operator controls |
| --- | --- | --- |
| [Files](agent-files.md) | 10 tools to list, find, read, create, edit, copy, rename, move to trash and restore text files or create a folder | Use a dedicated folder, normally ~/Agent. To edit an existing file the planner first needs a read of its current revision. |
| [Browser](agent-browser.md) | 7 tools for a temporary Chromium session, including page text, controls, screenshots, clicks and typing | Check the site and the control label. Site content is untrusted. Sites can receive information even before form submission. |
| [Desktop](agent-desktop.md) | 8 tools for the installed Xfce guest, including open, focus, screenshots and input | Check the guest display and current focus. Approving from a window inside the guest can itself change focus. Desktop actions can reach other guest apps. |

Use the VM for desktop control. A Python virtual environment separates dependencies and does not isolate the operating system. In the direct Mac workspace, the file tools use a folder on the Mac and the browser uses a new local profile. Desktop tools stay off. Inside the guest, **~/Agent** means **/home/ai/Agent**. Copy chosen input files there from [Downloads → From Mac](mac-files.md). Detach host shares when they are no longer needed.

Set **AIOS_AGENT_ROOT** before startup to choose an absolute dedicated folder outside the app, workspace database and keys. The system service uses /var/lib/ai-os-agent/files. Keep the directory private. Ordinary working files, including trash, remain plaintext so other applications can edit them. [Vault protection](vault.md) applies to data saved in the workspace database. Use disk encryption for working files and keys.

## Connect an external MCP client

The **built-in** planner calls the same tool implementations in process. It needs no extra server. For another local client use the [stdio launcher](../scripts/agent-mcp) from a trusted checkout. The launcher creates or reuses the checkout’s virtual environment. It opens no listening port. This minimal example lists, finds and reads files only. Replace both example paths with absolute paths on your machine.

~~~json
{
  "mcpServers": {
    "ai-os": {
      "command": "/absolute/path/to/ai-os/scripts/agent-mcp",
      "args": ["--root", "/absolute/path/to/Agent"]
    }
  }
}
~~~

Add **--write** to enable changes, **--browser** for a temporary Chromium profile, and **--headless** for a browser without a window. **--desktop** works only inside the installed AI OS guest with an active Xfce session. In a guest terminal, a client can launch the complete server using the following working directory, environment and command.

~~~sh
cd /opt/ai-os
AIOS_GUEST=1 .venv/bin/python -E -B -m system.mcp_server --write --browser --desktop
~~~

The server waits for newline-delimited JSON-RPC on standard input. When configuring a client, set its working directory to /opt/ai-os, its command to /opt/ai-os/.venv/bin/python and its environment to include AIOS_GUEST=1 and the current graphical login session. The remaining tokens are separate arguments. Setting the flag alone cannot enable desktop control on a host.

**An external client manages its own approvals.** Each enabled capability is granted for that process’s lifetime. The in-app confirmation dialog cannot intercept an external client’s calls. Use a trusted local client that asks before each action. Check whether it forwards any content to the cloud. The file rules limit the file tools only. Guest input can affect other programs and browser traffic still uses the machine’s network. Keep the workspace on loopback and do not expose the server to a public network.

## Verify a checkout

~~~sh
sh 'Run Tests.command'
python3 -B -m unittest discover -s tests -p 'test_mcp.py' -v
python3 -B -m unittest discover -s tests -p 'test*agent*.py' -v
~~~

The normal suite uses synthetic data and mocked model replies. See [browser checks](agent-browser.md) for the live Chromium opt-in and [platform notes](platforms.md) for the OpenSSL checks.
