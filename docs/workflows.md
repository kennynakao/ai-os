# Workflows

Open **Workflows** in the workspace to turn a repeated task into a sequence of steps. Try **Save chat answers** first. Select **Save workflow**, then **Run** and supply a sample answer. Look in **Data map** for a new copy of `answer.md`. Once you like the result, check **Run automatically** and save again. Each successful chat answer now creates its own local copy. Copies remain in Data map if you delete the original chat or workflow.

## Build a hook

Use **Visual** to choose a trigger, add actions and change their order. **Code** edits the same rule as JSON. Or choose **Describe a workflow** and ask an installed local model to draft one.

> When I import a Markdown note, extract the decisions and open questions. Save them in decisions.md.

A draft starts with automatic runs disabled. Check the trigger, file filter and each action before saving. If the helper returns invalid code, the editor rejects it. You can always start from a template.

```json
{
  "name": "Collect decisions",
  "trigger": "file_imported",
  "match": "*.md",
  "enabled": false,
  "model": "auto",
  "steps": [
    {"action": "prompt", "prompt": "Extract decisions and open questions. Quote supporting lines."},
    {"action": "save", "name": "decisions.md"}
  ]
}
```

| Trigger | Input |
| --- | --- |
| `manual` | Text you enter or an existing Data map file |
| `file_imported` | Each new text file imported through the workspace, including batch imports |
| `file_saved` | A new or changed plain text file directly inside the displayed Inbox |
| `chat_completed` | The final answer from a successful chat turn |

The optional `match` filter applies to file names, with case-sensitive patterns such as `*.py` and `notes-*.md`. The Inbox is `~/Workflows/Inbox` in the Linux guest and `Workflows/Inbox` under the workspace data directory elsewhere. Enabling the first save hook creates the folder. The watcher checks once a second while the workspace runs. It waits for stable file metadata and skips preexisting files at startup, hidden files, links, subfolders and files owned by another user. Use nonempty UTF-8 text up to 250 KB. The watcher does not read arbitrary host folders.

## What each step does

A workflow contains one to eight ordered steps. **Review**, **Summarize** and **Prompt** replace the current text with a local model's response. A **Prompt** can start with just an instruction. Long inputs may be excerpted to fit the device's context budget. **Save** writes a fresh text file to Data map and passes the text along. It never overwrites the source or retriggers imports. To keep a model result, add **Save**. Unsaved previews are temporary.

**Open browser and editor** demonstrates guest controls without a model. In the installed Linux desktop, **Runs** asks you to approve each individual launch, focus change or address. Supported apps are Browser, Files, Editor, Chat and Monitor. An approved web address opens a real page and makes network requests. Inspect its full URL, including any query, before allowing it. A model response never becomes a command or a URL automatically. These actions have no shell, arbitrary input or host desktop control.

## Execution and history

The helper uses installed Ollama models only. Auto follows the local memory and thermal governor. A missing, busy or overheated model leaves an error to review. The helper never falls back to a cloud subscription. You can still use templates without model steps.

Runs execute in order. A run awaiting approval yields to other work. Review or stop it under **Runs**. Stopping, editing or deleting a rule prevents later steps in the affected runs. Completed actions remain in effect. After a restart, interrupted runs stay stopped. The workspace keeps rules and recent run metadata in its local SQLite database. Deleting a rule removes its run history. Remove any saved copies separately through Data map.
