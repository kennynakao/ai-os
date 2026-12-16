# Copy files from a Mac to Linux

## Start the desktop

- **Existing AI OS installation** — Stop its running desktop with Control+C and wait for shutdown. Open **Open Existing VM.command** from this new build. Choose the original trusted AI OS folder containing Desktop.command and its installed runtime. The launcher reuses its Linux disk and boot tools with this build's code. Your existing source files are left alone. Linux files and desktop changes persist on the selected disk, so keep a backup. Open this build's launcher again on subsequent starts.
- **First installation** — Use **Desktop.command** in the extracted folder. On a supported Apple silicon Mac, it installs and starts a fresh VM. See [Desktop setup](desktop.md) for requirements.
- **Direct QEMU window** — Even in window mode the [desktop viewer](http://127.0.0.1:8790/) hosts the transfer controls. Drop files in the browser. The separate Mac chat, experimental Apple Virtualization launcher and Raspberry Pi image do not provide this transfer path.

## Send files

Drag one or more ordinary files from Finder onto the browser's Linux screen. You can also open the right-edge controls, select **File transfer** and use the picker. Wait until each item says **Saved in Linux**. In Linux Files open **Home → Downloads → From Mac**. The destination is always this folder, even if the cursor was over another app.

A same-name transfer gets a suffix such as `report (2).pdf`. File contents are copied. The Mac file remains untouched. Basic files of any type are supported, including photos, PDFs, archives and source code. Mac resource forks, permissions and Finder tags are omitted. Compress a whole directory first if you want to preserve its structure in one drop.

## Let Linux find files

1. In the viewer choose **File transfer → Share a folder**. Approve one specific folder in the Mac picker. During this session, programs in Linux can find and copy eligible files in that folder and its subfolders. Choose a project folder that contains only what you want the guest to read.
2. In Linux, open **Applications → Accessories → Mac Files** or look up Mac Files in the application finder. Type part of a filename and choose its number to copy it. The viewer also offers a search field and **Copy** button.
3. Choose **Stop sharing** in the viewer when finished. Closing the browser tab leaves the VM running. Stopping the VM ends the grant. Previously copied or already queued files are retained in Linux or continue transferring.

## Terminal use

Share a folder when starting the browser desktop, or turn off the entire feature for a session.

```sh
./Desktop.command --share-mac "$HOME/Documents/Project"
./Desktop.command --no-file-transfer
```

Inside Linux, a terminal or a local script can search and copy a result by its ID. Use the actual ID printed by the first command.

```sh
/usr/local/bin/ai-mac-files find invoice
/usr/local/bin/ai-mac-files get RESULT_ID
```

Search is case-insensitive and works by filename. It skips hidden names, links and files over 1 GiB. It stops at 100 matches, 50,000 scan steps or roughly five seconds, with a directory depth limit. Choose a smaller folder if results are incomplete. Old IDs expire after many searches, a folder change or shutdown. This feature does not automatically send any content to a model. The AI chat's own import limits still apply.

## Transfer limits and privacy

The viewer stages dropped files in temporary local storage and releases them after acknowledgement or normal shutdown. It verifies SHA-256 for staged copies. Direct retrieval from an approved folder streams into a temporary Linux file. Completed copies appear atomically in Linux. Allow free space on both computers. Limits are 1 GiB per file, 64 queued or staging transfers, and 2 GiB outstanding. Keep the viewer open until local staging finishes. If Linux has insufficient space, free up space and send the file again.

Use a trusted, single-user Mac and guest. The model relay and this file feature have independent switches. The guest cannot request an arbitrary host path from this interface. The per-boot credential is accessible to processes in the VM. Use a dedicated folder and stop sharing before running software you don't trust. The disposable desktop launcher disables transfers by default.
