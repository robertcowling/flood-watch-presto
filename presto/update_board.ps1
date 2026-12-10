# Copies the Flood Watch app and its header font (or other files) onto the Presto over USB.
#
#   powershell -ExecutionPolicy Bypass -File presto\update_board.ps1
#   powershell -ExecutionPolicy Bypass -File presto\update_board.ps1 -Files presto\flood_display.py,presto\autostart_setup.py
#
# The app runs a watchdog that restarts the board if it stops for 8 seconds,
# which an upload would trip. So this first leaves /nowdt on the board and
# restarts it (the app then starts without the watchdog), copies the files,
# then removes /nowdt and restarts again.
param(
    [string[]]$Files = @("$PSScriptRoot\flood_display.py", "$PSScriptRoot\Outfit-Medium.af"),
    [string]$Port = 'COM3'
)
$ErrorActionPreference = 'Stop'

function Invoke-Raw([string]$code, [int]$timeoutSec = 15, [switch]$detach) {
    $s = New-Object System.IO.Ports.SerialPort $Port, 115200
    $s.DtrEnable = $true
    $s.RtsEnable = $true
    $s.ReadTimeout = 2000
    $s.WriteTimeout = 5000
    $s.Open()
    try {
        $s.Write([string][char]13 + [char]3 + [char]3)
        Start-Sleep -Milliseconds 400
        $null = $s.ReadExisting()
        $s.Write([string][char]1)
        $buf = ''
        $end = (Get-Date).AddSeconds(5)
        while ((Get-Date) -lt $end -and -not $buf.Contains('raw REPL')) {
            $buf += $s.ReadExisting(); Start-Sleep -Milliseconds 30
        }
        if (-not $buf.Contains('raw REPL')) { throw "The board did not answer on $Port" }
        $bytes = [System.Text.Encoding]::UTF8.GetBytes($code.Replace("`r`n", "`n"))
        for ($i = 0; $i -lt $bytes.Length; $i += 1024) {
            $s.Write($bytes, $i, [Math]::Min(1024, $bytes.Length - $i))
            Start-Sleep -Milliseconds 8
        }
        $s.Write([string][char]4)
        if ($detach) { Start-Sleep -Milliseconds 500; return '' }
        $out = ''
        $end = (Get-Date).AddSeconds($timeoutSec)
        while ((Get-Date) -lt $end -and -not $out.Contains([string][char]4 + '>')) {
            $out += $s.ReadExisting(); Start-Sleep -Milliseconds 30
        }
        $s.Write([string][char]2)
        return $out
    } finally {
        $s.Close()
    }
}

function Wait-Board {
    Start-Sleep -Seconds 3
    $end = (Get-Date).AddSeconds(30)
    while ((Get-Date) -lt $end) {
        if ([System.IO.Ports.SerialPort]::GetPortNames() -contains $Port) { Start-Sleep -Seconds 3; return }
        Start-Sleep -Milliseconds 500
    }
    throw "The board did not come back on $Port"
}

Write-Host "Restarting the board without its watchdog"
$null = Invoke-Raw "open('/nowdt', 'w').close()`nimport machine`nmachine.reset()" -detach
Wait-Board

foreach ($f in $Files) {
    $name = '/' + [System.IO.Path]::GetFileName($f)
    $data = [Convert]::ToBase64String([System.IO.File]::ReadAllBytes($f))
    $lines = @("import binascii, os", "f = open('$name', 'wb')")
    for ($i = 0; $i -lt $data.Length; $i += 1024) {
        $lines += "f.write(binascii.a2b_base64('" + $data.Substring($i, [Math]::Min(1024, $data.Length - $i)) + "'))"
    }
    $lines += "f.close()", "print('size', os.stat('$name')[6])"
    $out = Invoke-Raw ($lines -join "`n") 180
    $want = (Get-Item $f).Length
    if ($out -notmatch "size $want\b") { throw "Copy of $name failed: $out" }
    Write-Host "Copied $name ($want bytes)"
}

Write-Host "Restarting the board with its watchdog"
$null = Invoke-Raw "import os, machine`ntry:`n    os.remove('/nowdt')`nexcept OSError:`n    pass`nmachine.reset()" -detach
Write-Host "Done"
