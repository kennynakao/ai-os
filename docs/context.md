# Control local context

Choose **Context** in the workspace header on a laptop or phone. On narrow screens, look for the bookmark icon. Type the project details you want local models to reuse. For example, “We’re moving checkout to TypeScript. Keep existing route names.”

Select **Use in local chats**, then **Save**. Start a new chat with any installed local model. Open the answer’s activity to see whether the model received your note. A request that leaves too little room skips the note and records that decision.

- To pause the note, clear **Use in local chats** and save. The editor keeps the text.
- To remove the note, choose **Erase** and confirm. This affects every client connected to the same workspace.
- To discard unsaved edits, choose **Cancel**.

## Across devices

All clients must connect to the same running workspace, for example over the [SSH connection in the setup guide](../README.md). Reopen Context to see a change made elsewhere. If another device saves while your editor is open, the workspace protects the newer version and leaves your draft visible. Copy your edits, reopen Context and merge them before saving.

The note starts empty and off. It applies to local chat across the entire workspace. Separate installations have separate notes. Anyone with access to that workspace can view and change the note, even when paused. The saved workspace uses [post-quantum key establishment and authenticated encryption](vault.md). Leave passwords, keys and other secrets out.

## What reaches a model

The workspace adds the enabled note to the current local chat request when it fits. File search, workflow drafting and cloud requests skip it. Review the exact message and selected files before approving a cloud request. Anything you manually copy or attach can be sent.

The original prompt in chat history stays as typed. Local answers can quote the note, and a workflow that saves answers can retain its own copy. Pausing or erasing affects future requests. Review earlier chats and saved files separately if you want to remove those copies.
