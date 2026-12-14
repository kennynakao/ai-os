on run
    set localChoice to "Open AI OS on this Mac"
    set shellChoice to "Open the local Python environment"
    set piChoice to "Connect to a Raspberry Pi"
    set picked to choose from list {localChoice, shellChoice, piChoice} with title "AI OS" with prompt "Choose a workspace or open a terminal." default items {localChoice} OK button name "Open" cancel button name "Cancel"
    if picked is false then return
    set appPath to POSIX path of (path to me)
    set basePath to do shell script "/usr/bin/dirname " & quoted form of appPath
    if item 1 of picked is piChoice then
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
