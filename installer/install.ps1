# RawPrep (by tfrog) - installer, started by RawPrep.exe (its setup window) or install.bat
# Installs: Python 3.12 (if missing), FFmpeg, an own Python environment with PyTorch (GPU build that fits
# the graphics card), Demucs and PySide6, the AI model, and shortcuts on the desktop and in the Start menu.
# RawPrep was called MOV Maker / StemMOV before: an existing install is taken over (Python environment and
# AI models are kept, so nothing big is downloaded again). Run again to repair / update.

# -Exe: started in a console by the exe (keep the window open on errors)
# -Gui: started hidden by the setup window of RawPrep.exe, one -Step at a time (its output is shown there)
param([switch]$Exe, [switch]$Gui,
      [ValidateSet('all', 'check', 'python', 'gpu', 'ffmpeg', 'venv', 'torch', 'packages', 'app')][string]$Step = 'all')

$ErrorActionPreference = 'Continue'
$AppName = 'RawPrep'
$AppVersion = '3.2.0'
$AppDir  = Join-Path $env:LOCALAPPDATA 'tfrog_rawprep'
$Script  = 'tfrog_rawprep.pyw'
$OldDirs = @((Join-Path $env:LOCALAPPDATA 'tfrog_stemmov'))          # MOV Maker / StemMOV
$OldScripts = @('tfrog_movmaker.py', 'tfrog_stemmov.py')
$OldNames = @('MOV Maker', 'StemMOV', 'tfrog StemMOV')
$OldKeys = @('tfrog_MOVMaker', 'tfrog_StemMOV')
$TorchIndex = 'https://download.pytorch.org/whl/'

function Step($t) { if (-not $Gui) { Write-Host '' }; Write-Host "== $t" -ForegroundColor Green }
function Run($s) { return ($Step -eq 'all' -or $Step -eq $s) }
function Info($t) { Write-Host "   $t" -ForegroundColor DarkGray }
function Warn($t) { Write-Host "   $t" -ForegroundColor Yellow }
function Fail($t) {
    Write-Host ''; Write-Host "ERROR: $t" -ForegroundColor Red
    if ($Exe -and -not $Gui) { Read-Host 'Press Enter to close' | Out-Null }
    exit 1
}
function Has($cmd) { [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }

function Write-Launcher([string]$pyw, [string]$script) {
    # read by the .exe launcher (UTF-16LE, no BOM): line 1 = pythonw.exe, line 2 = script
    $enc = New-Object System.Text.UnicodeEncoding($false, $false)
    [IO.File]::WriteAllText((Join-Path $AppDir 'launcher.txt'), "$pyw`r`n$script`r`n", $enc)
}

function Register-Uninstall([string]$key, [string]$name, [string]$icon) {
    # entry in Windows Settings > Apps, so the app can be removed without the ZIP
    try {
        $uk = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\$key"
        New-Item -Path $uk -Force | Out-Null
        $ps = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        $vals = @{
            DisplayName = $name; DisplayVersion = $AppVersion; Publisher = 'tfrog'
            InstallLocation = $AppDir; DisplayIcon = $icon
            UninstallString = "`"$ps`" -NoProfile -ExecutionPolicy Bypass -File `"$AppDir\uninstall.ps1`""
        }
        foreach ($k in $vals.Keys) { New-ItemProperty -Path $uk -Name $k -Value $vals[$k] -PropertyType String -Force | Out-Null }
        foreach ($k in @('NoModify', 'NoRepair')) { New-ItemProperty -Path $uk -Name $k -Value 1 -PropertyType DWord -Force | Out-Null }
        $kb = [int]((Get-ChildItem $AppDir -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum / 1KB)
        New-ItemProperty -Path $uk -Name 'EstimatedSize' -Value $kb -PropertyType DWord -Force | Out-Null
        Info 'Added to Windows Settings > Apps (for uninstalling)'
    } catch {
        Warn "Could not register the uninstaller ($($_.Exception.Message))"
    }
}

function Test-AppRunning([string]$script) {
    $p = Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and $_.CommandLine -like "*$script*" }
    return [bool]$p
}

function Set-ShortcutAppId([string]$lnkPath, [string]$appId) {
    # Writes System.AppUserModel.ID into the .lnk so Windows keeps the app on its own taskbar entry
    try {
        if (-not ('TfrogLnk' -as [type])) {
            Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;

public static class TfrogLnk {
    [ComImport, Guid("00021401-0000-0000-C000-000000000046")]
    class CShellLink { }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")]
    interface IPropertyStore {
        void GetCount(out uint cProps);
        void GetAt(uint iProp, out PropKey pkey);
        void GetValue(ref PropKey key, IntPtr pv);
        void SetValue(ref PropKey key, ref PropVar pv);
        void Commit();
    }

    [StructLayout(LayoutKind.Sequential, Pack = 4)]
    struct PropKey { public Guid fmtid; public uint pid; }

    [StructLayout(LayoutKind.Explicit, Size = 24)]
    struct PropVar { [FieldOffset(0)] public ushort vt; [FieldOffset(8)] public IntPtr ptr; }

    public static void SetAppId(string path, string appId) {
        object link = new CShellLink();
        try {
            IPersistFile file = (IPersistFile)link;
            file.Load(path, 2);
            IPropertyStore store = (IPropertyStore)link;
            PropKey key = new PropKey();
            key.fmtid = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3");
            key.pid = 5;
            PropVar pv = new PropVar();
            pv.vt = 31;
            pv.ptr = Marshal.StringToCoTaskMemUni(appId);
            try { store.SetValue(ref key, ref pv); store.Commit(); }
            finally { Marshal.FreeCoTaskMem(pv.ptr); }
            file.Save(path, true);
        } finally {
            Marshal.ReleaseComObject(link);
        }
    }
}
'@
        }
        [TfrogLnk]::SetAppId($lnkPath, $appId)
    } catch {
        Warn "Taskbar ID not set for $lnkPath ($($_.Exception.Message))"
    }
}

function Refresh-Path {
    $parts = @(
        [Environment]::GetEnvironmentVariable('Path', 'Machine'),
        [Environment]::GetEnvironmentVariable('Path', 'User'),
        "$env:LOCALAPPDATA\Microsoft\WinGet\Links",
        "$env:ProgramFiles\WinGet\Links"
    )
    $env:Path = ($parts | Where-Object { $_ }) -join ';'
}

function Winget-Install($id) {
    Info "winget install $id"
    if ($Gui) {
        winget install -e --id $id --silent --accept-source-agreements --accept-package-agreements --disable-interactivity 2>&1 |
            ForEach-Object { $l = "$_".Trim(); if ($l -and $l -notmatch '^[\-\\|/ ]+$' -and $l -notmatch '[\u2580-\u259F]') { Info $l } }
    } else {
        winget install -e --id $id --silent --accept-source-agreements --accept-package-agreements
    }
    Refresh-Path
}

function Test-Py([string]$exe, [string[]]$pre) {
    try {
        $out = & $exe @pre -c "import sys; print(sys.executable if sys.version_info[:2] == (3, 12) else '')" 2>$null
        if ($LASTEXITCODE -eq 0 -and $out) {
            $p = ($out | Select-Object -Last 1).Trim()
            if ($p -and (Test-Path $p)) { return $p }
        }
    } catch {}
    return $null
}

function Find-Python312 {
    if (Has 'py')     { $p = Test-Py 'py' @('-3.12'); if ($p) { return $p } }
    if (Has 'python') { $p = Test-Py 'python' @();    if ($p) { return $p } }
    foreach ($c in @("$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
                     "$env:ProgramFiles\Python312\python.exe")) {
        if (Test-Path $c) { $p = Test-Py $c @(); if ($p) { return $p } }
    }
    return $null
}

function Get-TorchBuild([switch]$Quiet) {
    # -> @(variant, pip spec): cu132 for RTX 20xx and newer with a current driver, cu126 for older cards
    #    or older drivers, cpu without an NVIDIA card
    $variant = 'cpu'; $spec = 'torch'
    if (-not (Has 'nvidia-smi')) {
        if (-not $Quiet) { Info 'No NVIDIA graphics card found - installing the CPU version (works, but much slower).' }
        return @($variant, $spec)
    }
    $q = nvidia-smi --query-gpu=name,compute_cap,driver_version --format=csv,noheader 2>$null | Select-Object -First 1
    if ($LASTEXITCODE -ne 0 -or -not $q) {
        if (-not $Quiet) { Warn 'nvidia-smi did not answer - installing the CPU version.' }
        return @($variant, $spec)
    }
    $parts = $q -split ',\s*'
    $cap = 0.0; $drv = 0
    [double]::TryParse($parts[1], [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref]$cap) | Out-Null
    [int]::TryParse(($parts[2] -split '\.')[0], [ref]$drv) | Out-Null
    if (-not $Quiet) { Info "$($parts[0])  (compute capability $cap, driver $($parts[2]))" }
    if ($drv -lt 528) {
        if (-not $Quiet) {
            Warn 'Your NVIDIA driver is too old for CUDA - update it from nvidia.com and run the setup again.'
            Warn 'Installing the CPU version for now (works, but much slower).'
        }
    } elseif ($cap -ge 7.5 -and $drv -ge 580) {
        $variant = 'cu132'                                   # RTX 20xx and newer, current driver
    } else {
        $variant = 'cu126'; $spec = 'torch==2.14.*'          # GTX 9xx/10xx or older driver
        if ($cap -ge 7.5 -and -not $Quiet) { Warn 'Tip: update your NVIDIA driver (580+) and run the setup again for the newest PyTorch.' }
    }
    return @($variant, $spec)
}

function Remove-OldShortcuts {
    foreach ($dir in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {
        foreach ($old in $OldNames) {
            $o = Join-Path $dir "$old.lnk"
            if (Test-Path $o) { Remove-Item -Force $o; Info "removed old shortcut $o" }
        }
    }
    foreach ($k in $OldKeys) {
        Remove-Item -Recurse -Force "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\$k" -ErrorAction SilentlyContinue
    }
}

Refresh-Path
$Venv = Join-Path $AppDir 'venv'
$vpy = Join-Path $Venv 'Scripts\python.exe'
$pip = @('--disable-pip-version-check')
if ($Gui) { $pip += @('--progress-bar', 'off') }

# ---------------------------------------------------------------------------
if (Run 'check') {
Write-Host "$AppName (by tfrog) - Setup $AppVersion" -ForegroundColor Cyan
if (-not (Test-Path (Join-Path $PSScriptRoot $Script))) { Fail "$Script not found. Please extract the whole ZIP first." }
if (-not (Has 'winget')) { Fail 'winget is missing. Install "App Installer" from the Microsoft Store and run this again.' }
foreach ($s in @($Script) + $OldScripts) {
    if (Test-AppRunning $s) { Fail "$AppName (or MOV Maker) is still running - please close it and start the setup again." }
}
# MOV Maker / StemMOV installed? -> take over its folder (Python environment + AI models stay)
foreach ($old in $OldDirs) {
    if (-not (Test-Path $old)) { continue }
    if (-not (Test-Path $AppDir)) {
        try {
            Move-Item -Path $old -Destination $AppDir -ErrorAction Stop
            Info 'MOV Maker found - its Python environment and AI models are taken over.'
            foreach ($f in @('launcher.txt', 'version.txt', 'updater.py', 'updater.json', 'movmaker.log')) {
                Remove-Item -Force (Join-Path $AppDir $f) -ErrorAction SilentlyContinue
            }
        } catch {
            Warn "Could not take over $old ($($_.Exception.Message)) - installing fresh."
        }
    } else {
        $om = Join-Path $old 'models'
        if (Test-Path $om) {
            New-Item -ItemType Directory -Force -Path (Join-Path $AppDir 'models') | Out-Null
            Get-ChildItem $om -File | ForEach-Object {
                $t = Join-Path (Join-Path $AppDir 'models') $_.Name
                if (-not (Test-Path $t)) { Copy-Item $_.FullName $t; Info "model taken over: $($_.Name)" }
            }
        }
        Info "The old MOV Maker folder is still there: $old - you can delete it after this setup."
    }
}
Remove-OldShortcuts
}

# ---------------------------------------------------------------------------
if (Run 'python') {
Step '1/7  Python 3.12'
$py = Find-Python312
if (-not $py) { Winget-Install 'Python.Python.3.12'; $py = Find-Python312 }
if (-not $py) { Fail 'Python 3.12 not found. Close this window and start the setup again.' }
Info $py
}

# ---------------------------------------------------------------------------
if (Run 'gpu') {
Step '2/7  Graphics card'
$tb = Get-TorchBuild
Info "PyTorch build: $($tb[0])"
}

# ---------------------------------------------------------------------------
if (Run 'ffmpeg') {
Step '3/7  FFmpeg'
if (Has 'ffmpeg') { Info 'already installed' } else { Winget-Install 'Gyan.FFmpeg' }
if (-not (Has 'ffmpeg')) { Warn 'ffmpeg is not on PATH yet - it should work after restarting Windows.' }
}

# ---------------------------------------------------------------------------
if (Run 'venv') {
Step '4/7  Python environment'
New-Item -ItemType Directory -Force -Path $AppDir | Out-Null
if (Test-Path $vpy) {
    & $vpy -c "import sys" 2>$null
    if ($LASTEXITCODE -ne 0) { Warn 'The Python environment is damaged - making a new one.'; Remove-Item -Recurse -Force $Venv -ErrorAction SilentlyContinue }
}
if (-not (Test-Path $vpy)) {
    if (-not $py) { $py = Find-Python312 }
    if (-not $py) { Fail 'Python 3.12 not found. Start the setup again.' }
    & $py -m venv $Venv
    if (-not (Test-Path $vpy)) { Fail 'Could not create the Python environment.' }
} else { Info 'already there' }
& $vpy -m pip install @pip --upgrade -q pip
}

# ---------------------------------------------------------------------------
if (Run 'torch') {
Step '5/7  PyTorch (large download, can take a while)'
$tb = Get-TorchBuild -Quiet
$Variant = $tb[0]; $TorchSpec = $tb[1]
$have = (& $vpy -c "import torch; print(torch.__version__)" 2>$null | Select-Object -Last 1)
if ($have -and ($have -match "\+$Variant$" -or ($Variant -eq 'cpu' -and $have -notmatch '\+cu'))) {
    Info "already installed: torch $have"
} else {
    Info "downloading PyTorch ($Variant) - 2-3 GB for the GPU build, this takes a few minutes ..."
    if ($have) {
        Info "replacing torch $have"
        & $vpy -m pip install @pip --force-reinstall --no-deps $TorchSpec --index-url "$TorchIndex$Variant"
    }
    & $vpy -m pip install @pip $TorchSpec --index-url "$TorchIndex$Variant"
    if ($LASTEXITCODE -ne 0) { Fail 'PyTorch could not be installed (check your internet connection and start the setup again).' }
}
$torchVer = (& $vpy -c "import torch; print(torch.__version__)" 2>$null | Select-Object -Last 1)
if (-not $torchVer) { Fail 'PyTorch is installed but cannot be imported.' }
Info "torch $torchVer"
"torch==$(($torchVer -split '\+')[0])" | Set-Content -Encoding ascii (Join-Path $AppDir 'constraints.txt')   # pip must never swap the GPU build
}

# ---------------------------------------------------------------------------
if (Run 'packages') {
Step '6/7  Demucs, PySide6 and other packages'
$constraints = Join-Path $AppDir 'constraints.txt'
$extra = @()
$tv = (& $vpy -c "import torch; print(torch.__version__)" 2>$null | Select-Object -Last 1)
if ($tv -match '\+(cu\d+)$') { $extra = @('--extra-index-url', "$TorchIndex$($Matches[1])") }
$c = @()
if (Test-Path $constraints) { $c = @('-c', $constraints) }
& $vpy -m pip install @pip numpy soundfile demucs PySide6 @c @extra
if ($LASTEXITCODE -ne 0) { Fail 'Packages could not be installed (check your internet connection and start the setup again).' }
& $vpy -c "import demucs, soundfile, PySide6.QtWidgets" 2>$null
if ($LASTEXITCODE -ne 0) { Fail 'The packages are installed but cannot be imported.' }
}

# ---------------------------------------------------------------------------
if (Run 'app') {
Step '7/7  App, AI model and shortcuts'
New-Item -ItemType Directory -Force -Path $AppDir | Out-Null
Copy-Item -Force (Join-Path $PSScriptRoot $Script) (Join-Path $AppDir $Script)
foreach ($s in $OldScripts) { Remove-Item -Force (Join-Path $AppDir $s) -ErrorAction SilentlyContinue }
$icon = Join-Path $AppDir 'icon.ico'
if (Test-Path (Join-Path $PSScriptRoot 'icon.ico')) { Copy-Item -Force (Join-Path $PSScriptRoot 'icon.ico') $icon }
Copy-Item -Force (Join-Path $PSScriptRoot 'uninstall.ps1') (Join-Path $AppDir 'uninstall.ps1')
Remove-Item -Recurse -Force (Join-Path $AppDir 'ui') -ErrorAction SilentlyContinue   # old style images, made again
$target = Join-Path $AppDir $Script
$pyw = Join-Path $Venv 'Scripts\pythonw.exe'

Info 'AI model (only downloaded the first time) ...'
& $vpy $target --download-model
if ($LASTEXITCODE -ne 0) { Warn 'Model download failed - the app tries again on first use.' }

$check = (& $vpy $target --check 2>&1 | Select-Object -Last 1)
Info "$check"
if ($LASTEXITCODE -ne 0) { Fail "Self-test failed: $check" }

$ws = New-Object -ComObject WScript.Shell
Remove-OldShortcuts
foreach ($dir in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {
    $lnkPath = Join-Path $dir "$AppName.lnk"
    $lnk = $ws.CreateShortcut($lnkPath)
    $lnk.TargetPath = $pyw
    $lnk.Arguments = "`"$target`""
    $lnk.WorkingDirectory = $AppDir
    $lnk.Description = 'Raws to edit-ready MOVs - pick the audio or split it with AI'
    if (Test-Path $icon) { $lnk.IconLocation = "$icon,0" } else { $lnk.IconLocation = "$pyw,0" }
    $lnk.Save()
    Set-ShortcutAppId $lnkPath 'tfrog.RawPrep'
    Info "Shortcut: $dir"
}

Write-Launcher $pyw $target
Register-Uninstall 'tfrog_RawPrep' 'RawPrep' $icon

Write-Host ''
Write-Host "Done! '$AppName' is on your desktop and in the Start menu." -ForegroundColor Cyan
Write-Host 'Tip: you can also drop videos or Blu-ray folders onto the desktop icon.' -ForegroundColor DarkGray
if (-not $Gui) {
    Start-Process -FilePath $pyw -ArgumentList "`"$target`"" -WorkingDirectory $AppDir
    if ($Exe) { Start-Sleep -Seconds 3 }
}
}
exit 0
