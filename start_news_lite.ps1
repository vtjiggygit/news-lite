# Starts News Lite (server.py: the TOI, Guardian, CNET, TPG and OMAAT readers, all on 127.0.0.1:5101)
# if it isn't already running. Meant for a "NewsLite-App" scheduled task with a repeating 5-minute trigger,
# like TOILite-App, so it doubles as a supervisor. Caddy fronts it at https://news.vtjiggy.duckdns.org.

$RepoRoot = $PSScriptRoot
$LogFile = Join-Path $RepoRoot "supervisor.log"
"$(Get-Date -Format s) invoked" | Out-File -FilePath $LogFile -Append

# The listening socket is the guard: a venv's pythonw.exe is only a launcher, and the child it spawns is
# what holds the port.
$listener = Get-NetTCPConnection -State Listen -LocalPort 5101 -ErrorAction SilentlyContinue
if ($listener) {
    "$(Get-Date -Format s) already running (PID $($listener.OwningProcess) listening on 5101)" | Out-File -FilePath $LogFile -Append
    exit 0
}

$PythonW = Join-Path $RepoRoot ".venv\Scripts\pythonw.exe"
$env:NEWS_LITE_HOST = "127.0.0.1"
$env:NEWS_LITE_PORT = "5101"
"$(Get-Date -Format s) starting $PythonW server.py" | Out-File -FilePath $LogFile -Append
try {
    $proc = Start-Process -FilePath $PythonW `
        -ArgumentList @("-u", "server.py") `
        -WorkingDirectory $RepoRoot -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $RepoRoot "server_stdout.log") `
        -RedirectStandardError (Join-Path $RepoRoot "server_stderr.log")
    "$(Get-Date -Format s) Start-Process returned PID $($proc.Id)" | Out-File -FilePath $LogFile -Append
} catch {
    "$(Get-Date -Format s) Start-Process THREW: $($_.Exception.Message)" | Out-File -FilePath $LogFile -Append
}
