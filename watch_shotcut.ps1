param(
    [string]$Workspace = "$HOME\ai-workspace",
    [switch]$Replace
)

$outDir = Join-Path $Workspace "output"
New-Item -ItemType Directory -Force -Path $outDir | Out-Null

$candidates = @(
    "$env:LOCALAPPDATA\Programs\Shotcut\shotcut.exe",
    "$env:ProgramFiles\Shotcut\shotcut.exe",
    "${env:ProgramFiles(x86)}\Shotcut\shotcut.exe"
)
$shotcut = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $shotcut) {
    $cmd = Get-Command "shotcut.exe" -ErrorAction SilentlyContinue
    if ($cmd) { $shotcut = $cmd.Source }
}
if (-not $shotcut) {
    Write-Error "Shotcut was not found. Install Shotcut or add shotcut.exe to PATH."
    exit 1
}

Write-Host "[ClipGuard Shotcut Watcher] Watching: $outDir"
Write-Host "[ClipGuard Shotcut Watcher] Shotcut:  $shotcut"
if ($Replace) {
    Write-Host "[ClipGuard Shotcut Watcher] Mode:     Replace (closes previous Shotcut window on new .mlt)"
} else {
    Write-Host "[ClipGuard Shotcut Watcher] Mode:     Open new Shotcut window on each new/updated .mlt (use -Replace for single-window)"
}
Write-Host "Press Ctrl+C to stop.`n"

$seen = @{}
# Record existing .mlt files at startup so only new/updated projects trigger Shotcut
Get-ChildItem -Path $outDir -Filter "*.mlt" -File -ErrorAction SilentlyContinue | ForEach-Object {
    $seen[$_.FullName] = "$($_.LastWriteTimeUtc.Ticks):$($_.Length)"
}

while ($true) {
    $files = Get-ChildItem -Path $outDir -Filter "*.mlt" -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTimeUtc
    foreach ($f in $files) {
        $sig = "$($f.LastWriteTimeUtc.Ticks):$($f.Length)"
        if ($seen[$f.FullName] -ne $sig) {
            Start-Sleep -Milliseconds 400
            $f.Refresh()
            $seen[$f.FullName] = "$($f.LastWriteTimeUtc.Ticks):$($f.Length)"
            Write-Host "[$(Get-Date -Format 'HH:mm:ss')] Opening $($f.Name) in Shotcut..."
            if ($Replace) {
                Get-Process -Name "shotcut" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
                Start-Sleep -Milliseconds 300
            }
            Start-Process -FilePath $shotcut -ArgumentList "`"$($f.FullName)`""
        }
    }
    Start-Sleep -Milliseconds 1500
}
