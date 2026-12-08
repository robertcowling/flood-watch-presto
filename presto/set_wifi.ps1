# Saves your Wi-Fi name and password to the Presto's secrets.py over USB.
# Run it yourself in PowerShell: the password is typed here and sent straight
# to the board, never shown or stored on this PC.
#   powershell -ExecutionPolicy Bypass -File presto\set_wifi.ps1 [-Port COM3]
param([string]$Port = 'COM3')
$ErrorActionPreference = 'Stop'

$ssid = Read-Host 'Wi-Fi network name'
$sec = Read-Host 'Wi-Fi password' -AsSecureString
$bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)
try { $pw = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) }
finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }

function B64([string]$s) { [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($s)) }
$code = "import binascii`n" +
        "s = binascii.a2b_base64('$(B64 $ssid)').decode()`n" +
        "p = binascii.a2b_base64('$(B64 $pw)').decode()`n" +
        "f = open('/secrets.py', 'w')`n" +
        "f.write('WIFI_SSID = %r\nWIFI_PASSWORD = %r\n' % (s, p))`n" +
        "f.close()`n" +
        "print('Saved Wi-Fi settings for', s)`n"
$pw = $null

function Read-Until($s, [string]$marker, [int]$seconds) {
    $buf = ''; $end = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $end) {
        $buf += $s.ReadExisting()
        if ($buf.Contains($marker)) { break }
        Start-Sleep -Milliseconds 50
    }
    return $buf
}

try {
    $s = New-Object System.IO.Ports.SerialPort $Port, 115200
    $s.DtrEnable = $true; $s.RtsEnable = $true
    $s.Open()
} catch {
    Write-Host "Could not open $Port. Is the Presto plugged in, and is Thonny or another program using it? ($($_.Exception.Message))" -ForegroundColor Red
    exit 1
}
try {
    # Stop whatever is running, then enter raw REPL and wait until it says so.
    $s.Write([string][char]13 + [char]3 + [char]3); Start-Sleep -Milliseconds 700; $null = $s.ReadExisting()
    $s.Write([string][char]1)
    $banner = Read-Until $s 'raw REPL' 6
    if (-not $banner.Contains('raw REPL')) {
        Write-Host 'The Presto did not respond. Unplug it, plug it back in and run this again.' -ForegroundColor Red
        exit 1
    }
    Start-Sleep -Milliseconds 200; $null = $s.ReadExisting()
    $s.Write($code.Replace("`r`n", "`n")); $s.Write([string][char]4)
    $out = Read-Until $s ([string][char]4 + '>') 10
    $s.Write([string][char]2)
    if ($out.Contains('Saved Wi-Fi settings')) {
        Write-Host "Saved Wi-Fi settings for '$ssid'." -ForegroundColor Green
        Write-Host 'Now press the Presto''s reset button (or unplug and replug) and pick Flood Watch.'
    } else {
        Write-Host 'Saving failed. The Presto said:' -ForegroundColor Red
        Write-Host ($out -replace [char]4, ' ')
        exit 1
    }
} finally { $code = $null; $s.Close() }
