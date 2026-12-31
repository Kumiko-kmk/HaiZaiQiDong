# CI-only startup check of the actual frozen EXE. Never selects or draws a preset.
$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_OS -ne 'Windows') {
    throw 'Run this check on an isolated Windows Actions runner.'
}
$env:APPDATA = Join-Path $env:RUNNER_TEMP ("sketch-" + [guid]::NewGuid().ToString('N'))
$log = Join-Path $env:APPDATA 'HaiZaiQiDong\logs\runtime.log'
$exe = (Resolve-Path 'dist\HaiZaiQiDong\HaiZaiQiDong.exe').Path
$started = Get-Date
$process = Start-Process -FilePath $exe -WorkingDirectory $env:RUNNER_TEMP -PassThru
try {
    $deadline = (Get-Date).AddSeconds(40)
    do {
        Start-Sleep -Milliseconds 250
        $process.Refresh()
        if ($process.HasExited) { throw "EXE exited early ($($process.ExitCode))." }
        $ready = (Test-Path $log) -and
            (Select-String -Path $log -Pattern 'Desktop ready with [1-9]\d* presets' -Quiet)
    } until (($ready -and $process.MainWindowTitle -eq 'HaiZaiQiDong') -or (Get-Date) -gt $deadline)

    if (!$ready) { throw 'The packaged desktop did not finish startup.' }
    if (!$process.CloseMainWindow()) { throw 'The packaged desktop has no main window.' }
    if (!$process.WaitForExit(15000)) { throw 'The packaged desktop did not exit.' }
    if ($process.ExitCode -ne 0) { throw "Unclean EXE shutdown ($($process.ExitCode))." }
    if (Select-String -Path $log -Pattern ' (ERROR|CRITICAL) ' -Quiet) {
        throw 'Errors in the packaged runtime log.'
    }
    Write-Host 'Packaged desktop started from a different working directory and closed normally.'
} catch {
    Get-WinEvent -FilterHashtable @{LogName = 'Application'; StartTime = $started; Level = 2} -ErrorAction SilentlyContinue |
        Where-Object { $_.Message -match 'HaiZaiQiDong' } |
        Select-Object -First 4 -ExpandProperty Message
    throw
} finally {
    if (!$process.HasExited) { $process.Kill() }
    if (Test-Path $log) { Get-Content -Path $log -Tail 30 }
    $process.Dispose()
}
