# Dataset Hub — Windows oturum açılışında sistem tepsisini kaydet / kaldır
# Kullanım:
#   .\install_tray_startup.ps1
#   .\install_tray_startup.ps1 -Uninstall

param(
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$TrayScript = Join-Path $Root "start_tray.ps1"
$StartupDir = [Environment]::GetFolderPath("Startup")
$ShortcutPath = Join-Path $StartupDir "Dataset Hub Tray.lnk"

if (-not (Test-Path -LiteralPath $TrayScript)) {
    throw "Tray launcher bulunamadi: $TrayScript"
}

if ($Uninstall) {
    if (Test-Path -LiteralPath $ShortcutPath) {
        Remove-Item -LiteralPath $ShortcutPath -Force
        Write-Host "Startup kaydi kaldirildi: $ShortcutPath"
    } else {
        Write-Host "Startup kaydi zaten yok: $ShortcutPath"
    }
    exit 0
}

$Wsh = New-Object -ComObject WScript.Shell
$Shortcut = $Wsh.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
$Shortcut.Arguments = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$TrayScript`""
$Shortcut.WorkingDirectory = $Root
$Shortcut.WindowStyle = 7  # Minimized (Hidden already set via -WindowStyle)
$Shortcut.Description = "Dataset Hub sistem tepsisi"
$Shortcut.Save()

Write-Host "Startup kaydi olusturuldu:"
Write-Host "  $ShortcutPath"
Write-Host "  -> powershell (Hidden) $TrayScript"
