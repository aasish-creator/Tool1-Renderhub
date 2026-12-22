# Installs Render Hub for the person who is signed in. It needs no administrator rights.
# Everything goes into %LOCALAPPDATA%\RenderHub, and the panel into the plug-in folder of 3ds Max.
#   auto   this folder holds worker.json (the package from a dashboard): connect this PC to that dashboard
#          otherwise: dashboard, rendering part and panel, all on this PC
#   open   let other PCs reach the dashboard on this PC
param(
    [ValidateSet('auto', 'open')][string]$Role = 'auto',
    [switch]$Remove
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$PythonVersion = '3.13.9'
$Port = 8750

$source = Split-Path -Parent $MyInvocation.MyCommand.Path
$base = Join-Path $env:LOCALAPPDATA 'RenderHub'
$data = Join-Path $base 'controller-data'
$python = Join-Path $base "python-$PythonVersion"
$panel = Join-Path $env:APPDATA 'Autodesk\ApplicationPlugins\RenderHub'
$menu = Join-Path ([Environment]::GetFolderPath('Programs')) 'Render Hub'
$runKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
$scripts = @{ controller = 'run_controller.py'; pc = 'run_agent.py' }

function Get-Target([string]$part) { Join-Path (Join-Path $base $part) $scripts[$part] }

function Stop-Part([string]$part) {
    $target = Get-Target $part
    Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" |
        Where-Object { $_.CommandLine -and $_.CommandLine.Contains($target) } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 1
}

function Start-Part([string]$part) {
    $exe = Join-Path $python 'pythonw.exe'
    $target = Get-Target $part
    if (-not (Test-Path $runKey)) { New-Item -Path $runKey | Out-Null }
    New-ItemProperty -Path $runKey -Name "RenderHub-$part" -Value "`"$exe`" `"$target`"" -PropertyType String -Force | Out-Null
    Start-Process -FilePath $exe -ArgumentList "`"$target`"" -WorkingDirectory $base
}

function Install-Part([string]$part, [string[]]$files) {
    Stop-Part $part
    $app = Join-Path $base $part
    if (Test-Path $app) { Remove-Item $app -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $app | Out-Null
    Copy-Item (Join-Path $source 'renderhub') $app -Recurse
    foreach ($f in @($scripts[$part]) + $files) { Copy-Item (Join-Path $source $f) $app -Force }
    Get-ChildItem $app -Recurse -File | Unblock-File
}

function Install-Panel {
    if (Test-Path $panel) { Remove-Item $panel -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $panel | Out-Null
    Copy-Item (Join-Path $source 'renderhub\max_panel\*') $panel -Recurse
    Copy-Item (Join-Path $source 'renderhub\common.py') (Join-Path $panel 'Contents\python\renderhub_panel')
    Get-ChildItem $panel -Recurse -File | Unblock-File
}

function Install-Python {
    if (Test-Path (Join-Path $python 'pythonw.exe')) { return }
    if (Test-Path $python) { Remove-Item $python -Recurse -Force }
    Write-Host "Getting Python $PythonVersion from python.org (11 MB)..."
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $zip = Join-Path $base 'python.zip'
    $new = "$python-new"
    if (Test-Path $new) { Remove-Item $new -Recurse -Force }
    Invoke-WebRequest -UseBasicParsing -OutFile $zip -Uri "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip"
    Expand-Archive -Path $zip -DestinationPath $new -Force
    Remove-Item $zip
    foreach ($exe in 'python.exe', 'pythonw.exe') {
        $sign = Get-AuthenticodeSignature (Join-Path $new $exe)
        if ($sign.Status -ne 'Valid' -or $sign.SignerCertificate.Subject -notmatch 'Python Software Foundation') {
            Remove-Item $new -Recurse -Force
            throw "The Python download is not signed by the Python Software Foundation, so it was deleted."
        }
    }
    Move-Item -Path $new -Destination $python
}

function Set-Controller([string]$option, [string]$value) {
    & (Join-Path $python 'python.exe') (Get-Target 'controller') $option $value
    if ($LASTEXITCODE -ne 0) { throw "The dashboard could not be set up. The lines above say why." }
}

function Wait-Dashboard {
    foreach ($try in 1..20) {
        try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 -Uri "http://127.0.0.1:$Port/" | Out-Null; return }
        catch { Start-Sleep -Seconds 1 }
    }
    throw "The dashboard did not start. The reason is at the end of $data\controller.log"
}

function Add-Shortcut([string]$file, [string]$target) {
    New-Item -ItemType Directory -Force -Path $menu | Out-Null
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $menu $file))
    $link.TargetPath = $target
    $link.Save()
}

function Remove-Everything {
    $parts = @('pc')
    $here = Test-Path (Join-Path $base 'controller')
    if ($here) {
        $answer = Read-Host 'The dashboard runs on this PC too. Remove it as well? The other PCs cannot render without it. (y/n)'
        if ($answer -match '^\s*y') { $parts += 'controller'; $here = $false }
    }
    foreach ($part in $parts) {
        Stop-Part $part
        Remove-ItemProperty -Path $runKey -Name "RenderHub-$part" -ErrorAction SilentlyContinue
        $app = Join-Path $base $part
        if (Test-Path $app) { Remove-Item $app -Recurse -Force }
    }
    foreach ($path in $panel, (Join-Path $base 'panel.json'), (Join-Path $menu 'Check this PC.lnk'), (Join-Path $menu 'Remove Render Hub.lnk')) {
        if (Test-Path $path) { Remove-Item $path -Recurse -Force }
    }
    if (-not $here -and (Test-Path $menu)) { Remove-Item $menu -Recurse -Force }
    Write-Host 'Render Hub was removed from this PC. Your scenes and pictures were not touched.'
    if (Test-Path $data) { Write-Host "The password, the list of renders and scene copies made on this PC are still in $data" }
}

try {
    if ($Remove) { Remove-Everything; exit 0 }

    if ($Role -eq 'open') {
        if (-not (Test-Path (Get-Target 'controller'))) { throw 'The dashboard is not on this PC. Start this on the PC where you installed Render Hub first.' }
        Stop-Part 'controller'
        Set-Controller '--only-this-pc' 'no'
        if (-not (Get-NetFirewallRule -DisplayName 'Render Hub' -ErrorAction SilentlyContinue)) {
            Write-Host "Windows now asks for permission to let the other office PCs reach the dashboard (port $Port, this network only)."
            $rule = "New-NetFirewallRule -DisplayName 'Render Hub' -Direction Inbound -Action Allow -Protocol TCP -LocalPort $Port -RemoteAddress LocalSubnet -Profile Private,Domain"
            try { Start-Process powershell -Verb RunAs -Wait -ArgumentList "-NoProfile -Command `"$rule`"" }
            catch { Write-Warning 'Without that permission the other PCs cannot join. Start this again to allow it.' }
        }
        if (Get-NetConnectionProfile -ErrorAction SilentlyContinue | Where-Object { $_.NetworkCategory -eq 'Public' }) {
            Write-Warning 'Windows treats this network as public and keeps other PCs out. In the Windows settings for this network, choose Private.'
        }
        Start-Part 'controller'
        Wait-Dashboard
        Write-Host "Done. On each other PC, open http://$($env:COMPUTERNAME):$Port and choose Add a PC."
        Write-Host 'Then open Settings in the dashboard and enter a folder on your NAS for scene copies.'
        Start-Process "http://localhost:$Port"
        exit 0
    }

    if ($source.StartsWith($base, [StringComparison]::OrdinalIgnoreCase)) { throw 'Start the installer from the folder you copied or unzipped, not from the installed one.' }
    if (-not (Test-Path (Join-Path $source 'renderhub\common.py'))) { throw 'Unzip the whole folder first, then start this again.' }
    New-Item -ItemType Directory -Force -Path $base | Out-Null
    Install-Python
    $package = Test-Path (Join-Path $source 'worker.json')
    if ($package) {
        Copy-Item (Join-Path $source 'panel.json') $base -Force
        Copy-Item (Join-Path $source 'worker.json') $base -Force
    }
    else {
        $first = -not (Test-Path (Join-Path $data 'farm.db'))
        # The dashboard hands most of these files out to other PCs.
        Install-Part 'controller' @('run_agent.py', 'run_check.py', 'install.ps1', 'Install on this PC.bat', 'Remove from this PC.bat', 'Check this PC.bat', 'Let other PCs join.bat')
        if ($first) { Set-Controller '--only-this-pc' 'yes' }
        Set-Controller '--write-pc-files' $base
        Start-Part 'controller'
        Wait-Dashboard
        Add-Shortcut 'Let other PCs join.lnk' (Join-Path $base 'controller\Let other PCs join.bat')
    }
    Install-Part 'pc' @('run_check.py', 'install.ps1', 'Check this PC.bat', 'Remove from this PC.bat')
    Move-Item (Join-Path $base 'worker.json') (Join-Path $base 'pc\worker.json') -Force
    Install-Panel
    Start-Part 'pc'
    $address = (Get-Content (Join-Path $base 'pc\worker.json') -Raw | ConvertFrom-Json).controller -replace '127\.0\.0\.1', 'localhost'
    Add-Shortcut 'Render Hub dashboard.url' $address
    Add-Shortcut 'Check this PC.lnk' (Join-Path $base 'pc\Check this PC.bat')
    Add-Shortcut 'Remove Render Hub.lnk' (Join-Path $base 'pc\Remove from this PC.bat')

    Write-Host ''
    if ($package) { Write-Host 'Done. This PC appears in the dashboard within a minute. You can delete the downloaded folder and zip.' }
    else { Write-Host 'Done. The dashboard opens in your browser now. The first time, it asks you to choose a password.' }
    Write-Host 'Next: open the Start menu, type Check this PC, and start it. It finds out what this PC can render.'
    Write-Host 'After a restart, 3ds Max has a menu Render Hub with the entry Render cameras.'
    if (-not $package) { Start-Process "http://localhost:$Port" }
}
catch {
    Write-Host ''
    Write-Host "That did not work: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
