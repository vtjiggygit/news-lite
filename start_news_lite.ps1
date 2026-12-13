# Starts News Lite (server.py: the TOI, Guardian, CNET, TPG and OMAAT readers, all on 127.0.0.1:5101)
# if it isn't already running. Meant for a "NewsLite-App" scheduled task with a repeating 5-minute trigger,
# like TOILite-App, so it doubles as a supervisor. Caddy fronts it at https://news.vtjiggy.duckdns.org.

# Since 2026-12-09 this task runs whether or not anyone is logged on, so after a reboot the server lives in the
# background session and the desktop can't stop it. To restart it (after a code change), create an empty
# "restart.request" file next to this script and run the task: this stops whatever listens on the port.
function Stop-PortOwner([string]$Why) {
    $RestartLog = Join-Path $PSScriptRoot "restart.log"
    $owners = netstat -ano | Select-String -Pattern ':5101\s.*LISTENING' |
        ForEach-Object { ($_.Line.Trim() -split '\s+')[-1] } | Sort-Object -Unique
    foreach ($owner in $owners) {
        try { Stop-Process -Id $owner -Force -ErrorAction Stop; "$(Get-Date -Format s) stopped PID $owner (port 5101, $Why)" | Out-File $RestartLog -Append }
        catch { "$(Get-Date -Format s) could not stop PID ${owner}: $($_.Exception.Message)" | Out-File $RestartLog -Append }
    }
    foreach ($wait in 1..15) {
        $c = New-Object Net.Sockets.TcpClient
        try { if (-not $c.ConnectAsync("127.0.0.1", 5101).Wait(1000)) { break } } catch { break } finally { $c.Close() }
        Start-Sleep -Seconds 1
    }
}
if (Test-Path (Join-Path $PSScriptRoot "restart.request")) {
    Remove-Item (Join-Path $PSScriptRoot "restart.request") -Force
    Stop-PortOwner "restart.request"
}

$RepoRoot = $PSScriptRoot
$LogFile = Join-Path $RepoRoot "supervisor.log"
"$(Get-Date -Format s) invoked" | Out-File -FilePath $LogFile -Append

# The port is the guard: a venv's pythonw.exe is only a launcher, and the child it spawns is what holds the port.
# Connect to it to see whether it's answering. Get-NetTCPConnection sometimes came back empty when the PC was
# busy, which started another copy every few minutes (hundreds of copies by 2026-11-08).
function Test-Answering([int]$Port) {
    foreach ($attempt in 1..3) {
        $client = New-Object Net.Sockets.TcpClient
        try { if ($client.ConnectAsync("127.0.0.1", $Port).Wait(3000)) { return $true } } catch {} finally { $client.Close() }
        Start-Sleep -Seconds 2
    }
    return $false
}
# An open port isn't enough: on 2026-12-13 the server kept 5101 open for hours but answered no requests.
# So also ask for a small page (the manifest is served without the PIN). After two runs in a row (about
# 10 minutes) with no page, stop the stuck server and start a new one below.
function Test-PageLoads([int]$Port) {
    foreach ($attempt in 1..2) {
        try {
            $r = Invoke-WebRequest "http://127.0.0.1:$Port/manifest.webmanifest" -UseBasicParsing -TimeoutSec 20
            if ($r.StatusCode -lt 500) { return $true }
        } catch {
            if ($_.Exception.Response -and [int]$_.Exception.Response.StatusCode -lt 500) { return $true }
        }
        Start-Sleep -Seconds 3
    }
    return $false
}
$StrikeFile = Join-Path $RepoRoot "hang_strikes.txt"
if (Test-Answering 5101) {
    if (Test-PageLoads 5101) {
        if (Test-Path $StrikeFile) { Remove-Item $StrikeFile -Force }
        "$(Get-Date -Format s) already running (answering on 5101)" | Out-File -FilePath $LogFile -Append
        exit 0
    }
    $strikes = 1
    if (Test-Path $StrikeFile) { $strikes = [int](Get-Content $StrikeFile -TotalCount 1) + 1 }
    if ($strikes -lt 2) {
        "$strikes" | Out-File -FilePath $StrikeFile -Encoding ascii
        "$(Get-Date -Format s) port 5101 open but no page came back (strike $strikes); will restart if it happens again" | Out-File -FilePath $LogFile -Append
        exit 0
    }
    Remove-Item $StrikeFile -Force -ErrorAction SilentlyContinue
    "$(Get-Date -Format s) port 5101 open but no page twice in a row: restarting the stuck server" | Out-File -FilePath $LogFile -Append
    Stop-PortOwner "hung: no page"
    if (Test-Answering 5101) {
        "$(Get-Date -Format s) port 5101 still taken after the stop; not starting a second copy" | Out-File -FilePath $LogFile -Append
        exit 1
    }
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
