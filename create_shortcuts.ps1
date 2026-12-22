param([switch]$Remove)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$desktop = [Environment]::GetFolderPath('DesktopDirectory')
$programs = [Environment]::GetFolderPath('Programs')
$paths = @(
    (Join-Path $desktop 'MDStudio.lnk'),
    (Join-Path $programs 'MDStudio.lnk')
)
if ($Remove) {
    foreach ($path in $paths) {
        if (Test-Path -LiteralPath $path) {
            $shell = New-Object -ComObject WScript.Shell
            $link = $shell.CreateShortcut($path)
            if ($link.WorkingDirectory -eq $root) { Remove-Item -LiteralPath $path }
        }
    }
    exit 0
}
$pythonw = Join-Path $root '.venv\Scripts\pythonw.exe'
if (-not (Test-Path -LiteralPath $pythonw)) { throw 'Run install.bat first.' }
$launcher = Join-Path $root 'launch.pyw'
$icon = Join-Path $root 'assets\mdstudio.ico'
$shell = New-Object -ComObject WScript.Shell
foreach ($path in $paths) {
    $link = $shell.CreateShortcut($path)
    $link.TargetPath = $pythonw
    $link.Arguments = '"' + $launcher + '"'
    $link.WorkingDirectory = $root
    $link.IconLocation = $icon + ',0'
    $link.Description = 'MDStudio - Molecular dynamics visualization'
    $link.Save()
}
