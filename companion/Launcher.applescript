on companionPath()
    set appPath to POSIX path of (path to me)
    return do shell script "/usr/bin/dirname " & quoted form of appPath
end companionPath

on askDraft(selectedFiles, fromClipboard)
    if (count of selectedFiles) > 4 then
        display alert "Choose up to four text files."
        return
    end if
    set helper to my companionPath() & "/aios.py"
    set cmd to "python3 -E -B " & quoted form of helper & " ask --finder"
    if fromClipboard then
        set cmd to "LC_CTYPE=UTF-8 /usr/bin/pbpaste -Prefer txt | " & cmd & " --stdin"
    else
        set cmd to cmd & " --"
        repeat with selectedFile in selectedFiles
            set cmd to cmd & " " & quoted form of (POSIX path of selectedFile)
        end repeat
    end if
    try
        do shell script cmd
    on error messageText
        display alert "Could not prepare a draft" message messageText
    end try
end askDraft

on open selectedFiles
    my askDraft(selectedFiles, false)
end open

on run
    set desktopChoice to "Open the Linux desktop"
    set localChoice to "Open AI OS Chat on this Mac"
    set fileChoice to "Ask AI OS about files…"
    set textChoice to "Ask AI OS about copied text"
    set monitorChoice to "Open Device Monitor on this Mac"
    set shellChoice to "Open the local Python environment"
    set piChoice to "Connect to a Raspberry Pi"
    set picked to choose from list {desktopChoice, localChoice, fileChoice, textChoice, monitorChoice, shellChoice, piChoice} with title "AI OS" with prompt "Open a workspace or prepare a draft for review." default items {desktopChoice} OK button name "Open" cancel button name "Cancel"
    if picked is false then return
    if item 1 of picked is fileChoice then
        set selectedFiles to choose file with prompt "Choose up to four UTF-8 text files for a local draft." with multiple selections allowed
        return my askDraft(selectedFiles, false)
    else if item 1 of picked is textChoice then
        return my askDraft({}, true)
    end if
    set basePath to my companionPath()
    if item 1 of picked is desktopChoice then
        set job to basePath & "/../Desktop.command"
    else if item 1 of picked is monitorChoice then
        set job to basePath & "/../Monitor.command"
    else if item 1 of picked is piChoice then
        set job to basePath & "/Connect.command"
    else if item 1 of picked is shellChoice then
        set job to basePath & "/../Environment.command"
    else
        set job to basePath & "/../Start.command"
    end if
    try
        do shell script "/usr/bin/open -a Terminal " & quoted form of job
    on error messageText
        display alert "Could not open the workspace" message "Keep AI OS.app inside this project's companion folder." & return & messageText
    end try
end run
