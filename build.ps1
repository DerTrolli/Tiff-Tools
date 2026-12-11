# Builds dist\TIFF Tools.exe (cached self-extracting launcher around a PyInstaller onedir build).
# Usage: powershell -ExecutionPolicy Bypass -File build.ps1 [-Entry tiffmerger_main.py]
param(
    [string]$Entry = "tiffmerger_main.py"
)
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
Set-Location $root

$py       = Join-Path $root ".venv\Scripts\python.exe"
$csc      = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
$work     = Join-Path $root "build"
$distDir  = Join-Path $root "dist"
$appDir   = Join-Path $work "pyi-dist\TIFFTools"
$zipPath  = Join-Path $work "app.zip"
$hashPath = Join-Path $work "app.hash"
$icon     = Join-Path $root "assets\app.ico"
$assets   = Join-Path $root "assets"
$outExe   = Join-Path $distDir "TIFF Tools.exe"

function Get-DirMB($p) { [math]::Round(((Get-ChildItem $p -Recurse -File | Measure-Object Length -Sum).Sum) / 1MB, 1) }

if (-not (Test-Path $py))  { throw "venv python not found: $py" }
if (-not (Test-Path $csc)) { throw "csc.exe not found: $csc" }

# Default entry script (only created if missing)
if ($Entry -eq "tiffmerger_main.py" -and -not (Test-Path (Join-Path $root $Entry))) {
    Set-Content -Path (Join-Path $root $Entry) -Value "from tiffmerger.__main__ import main; main()" -Encoding ASCII
}
if (-not (Test-Path $Entry)) { throw "Entry script not found: $Entry" }

# ---- 1. PyInstaller onedir ----
if (Test-Path $work) { Remove-Item $work -Recurse -Force }
New-Item -ItemType Directory -Force $work | Out-Null

$excludes = @(
    "tkinter", "unittest", "test", "pydoc", "pydoc_data", "doctest", "lib2to3", "idlelib", "turtle", "turtledemo",
    "sqlite3", "xmlrpc", "curses", "distutils", "setuptools", "pip", "pkg_resources", "email.mime", "asyncio.test",
    "matplotlib", "scipy", "pandas", "IPython", "pytest",
    "PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickWidgets", "PySide6.QtQuickControls2",
    "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtOpenGL", "PySide6.QtOpenGLWidgets",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick", "PySide6.QtWebChannel",
    "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets", "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtDesigner",
    "PySide6.QtHelp", "PySide6.QtPrintSupport", "PySide6.QtDBus", "PySide6.QtConcurrent", "PySide6.QtXml",
    "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtBluetooth",
    "PySide6.QtNfc", "PySide6.QtPositioning", "PySide6.QtSensors", "PySide6.QtSerialPort", "PySide6.QtWebSockets",
    "PySide6.QtRemoteObjects", "PySide6.QtScxml", "PySide6.QtStateMachine", "PySide6.QtSpatialAudio", "PySide6.QtTextToSpeech",
    "PySide6.QtHttpServer", "PySide6.QtGraphs", "PySide6.QtShaderTools", "PySide6.QtUiTools", "PySide6.QtAxContainer"
)

$pyiArgs = @("-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--windowed", "--name", "TIFFTools",
             "--distpath", (Join-Path $work "pyi-dist"), "--workpath", (Join-Path $work "pyi-work"),
             "--specpath", $work)
foreach ($e in $excludes) { $pyiArgs += @("--exclude-module", $e) }
# translation dictionaries are imported dynamically -> PyInstaller can't see them
foreach ($h in @("tiffmerger.i18n.de_main", "tiffmerger.i18n.de_views", "tiffmerger.i18n.de_convert", "tiffmerger.i18n.de_split", "tiffmerger.ui.main_window", "tiffmerger.ui.convert_window", "tiffmerger.ui.split_window")) { $pyiArgs += @("--hidden-import", $h) }
foreach ($c in @("pypdfium2", "pypdfium2_raw")) { $pyiArgs += @("--collect-all", $c) }   # PDF input (pdfium.dll + version data)
if (Test-Path $assets) { $pyiArgs += @("--add-data", "$assets;assets") }
$changelog = Join-Path $root "CHANGELOG.md"
if (Test-Path $changelog) { $pyiArgs += @("--add-data", "$changelog;.") }
if (Test-Path $icon)   { $pyiArgs += @("--icon", $icon) }
$pyiArgs += (Resolve-Path $Entry).Path

Write-Host "== PyInstaller =="
& $py @pyiArgs
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed ($LASTEXITCODE)" }
$before = Get-DirMB $appDir

# ---- 2. Trim ----
Write-Host "== Trimming =="
$internal = Join-Path $appDir "_internal"
if (-not (Test-Path $internal)) { $internal = $appDir }
$qt = Join-Path $internal "PySide6"

function Remove-Safe($p) { if (Test-Path $p) { Remove-Item $p -Recurse -Force -ErrorAction SilentlyContinue } }

Get-ChildItem $internal -Recurse -File -Filter "opengl32sw.dll" | Remove-Item -Force
Get-ChildItem $internal -Recurse -File -Filter "opencv_videoio_ffmpeg*.dll" | Remove-Item -Force
# keep only the German Qt translations (Ja/Nein/Abbrechen, file dialogs)
$tr = Join-Path $qt "translations"
if (Test-Path $tr) { Get-ChildItem $tr -File | Where-Object { $_.Name -notmatch '^(qtbase|qt)_de\.qm$' } | Remove-Item -Force }
Remove-Safe (Join-Path $qt "qml")
Remove-Safe (Join-Path $qt "resources")
Remove-Safe (Join-Path $qt "examples")
Remove-Safe (Join-Path $qt "typesystems")
Remove-Safe (Join-Path $qt "include")
Remove-Safe (Join-Path $qt "scripts")
Get-ChildItem $qt -File -Include "*.exe" -ErrorAction SilentlyContinue | Remove-Item -Force   # designer/linguist etc.
foreach ($n in @("Qt6Network","Qt6Qml","Qt6QmlModels","Qt6Quick","Qt6Pdf","Qt6OpenGL","Qt6VirtualKeyboard","Qt6Designer","Qt6DBus","D3Dcompiler_47","Qt6Svg_unused")) {
    # Only remove if not needed by retained modules (QtCore/Gui/Widgets/Svg do not depend on these)
    if ($n -in @("Qt6Network","Qt6Qml","Qt6QmlModels","Qt6Quick","Qt6Pdf","Qt6VirtualKeyboard","Qt6Designer","Qt6DBus")) {
        Get-ChildItem $internal -Recurse -File -Filter "$n.dll" | Remove-Item -Force
    }
}
# Qt plugins: keep platforms/qwindows, styles, imageformats (png/ico/svg/jpeg/tiff...), iconengines/svg
$plugins = Join-Path $qt "plugins"
if (Test-Path $plugins) {
    foreach ($d in @("generic","networkinformation","tls","platforminputcontexts","platformthemes","multimedia","position","sensors","sqldrivers","printsupport","qmltooling","designer","renderers","scenegraph","geoservices","canbus","texttospeech","assetimporters","egldeviceintegrations","xcbglintegrations","wayland-decoration-client","wayland-graphics-integration-client","wayland-shell-integration","virtualkeyboard","help")) {
        Remove-Safe (Join-Path $plugins $d)
    }
    $plat = Join-Path $plugins "platforms"
    if (Test-Path $plat) {
        Get-ChildItem $plat -File | Where-Object { $_.Name -ne "qwindows.dll" } | Remove-Item -Force
    }
    $ie = Join-Path $plugins "iconengines"
    if (Test-Path $ie) { Get-ChildItem $ie -File | Where-Object { $_.Name -ne "qsvgicon.dll" } | Remove-Item -Force }
    $if = Join-Path $plugins "imageformats"
    if (Test-Path $if) {
        $keep = @("qico.dll","qsvg.dll","qjpeg.dll","qgif.dll")
        Get-ChildItem $if -File | Where-Object { $keep -notcontains $_.Name } | Remove-Item -Force
    }
}
$after = Get-DirMB $appDir
Write-Host ("Bundle size: before trim {0} MB, after trim {1} MB" -f $before, $after)

# ---- 3. Zip + hash ----
Write-Host "== Zipping =="
Add-Type -AssemblyName System.IO.Compression.FileSystem
if (Test-Path $zipPath) { Remove-Item $zipPath -Force }
[System.IO.Compression.ZipFile]::CreateFromDirectory($appDir, $zipPath, [System.IO.Compression.CompressionLevel]::Optimal, $false)
$full = (Get-FileHash $zipPath -Algorithm SHA256).Hash.ToLower()
$hash = $full.Substring(0, 12)
Set-Content -Path $hashPath -Value $hash -Encoding ASCII -NoNewline
Write-Host ("Zip: {0} MB, hash {1}" -f ([math]::Round((Get-Item $zipPath).Length / 1MB, 1)), $hash)

# ---- 4. Compile launcher ----
Write-Host "== Compiling launcher =="
New-Item -ItemType Directory -Force $distDir | Out-Null
if (Test-Path $outExe) { Remove-Item $outExe -Force }
$cscArgs = @("/nologo", "/target:winexe", "/optimize+", "/platform:anycpu", "/out:$outExe",
             "/reference:System.dll", "/reference:System.Core.dll", "/reference:System.Drawing.dll",
             "/reference:System.Windows.Forms.dll", "/reference:System.IO.Compression.dll",
             "/reference:System.IO.Compression.FileSystem.dll",
             "/resource:$zipPath,app.zip", "/resource:$hashPath,app.hash")
if (Test-Path $icon) { $cscArgs += "/win32icon:$icon" } else { Write-Host "(assets\app.ico missing - building without icon)" }
# version info for the exe's file properties (from tiffmerger\version.py)
$verLine = Select-String -Path (Join-Path $root "tiffmerger\version.py") -Pattern '^__version__ = "([0-9.]+)"' | Select-Object -First 1
$appVersion = if ($verLine) { $verLine.Matches[0].Groups[1].Value } else { "0.0.0" }
$verCs = Join-Path $work "version_info.cs"
Set-Content -Path $verCs -Encoding UTF8 -Value @"
using System.Reflection;
[assembly: AssemblyTitle("TIFF Tools")]
[assembly: AssemblyProduct("TIFF Tools")]
[assembly: AssemblyVersion("$appVersion.0")]
[assembly: AssemblyFileVersion("$appVersion.0")]
[assembly: AssemblyInformationalVersion("$appVersion")]
"@
Write-Host "Version $appVersion"
$cscArgs += $verCs
$cscArgs += (Join-Path $root "launcher\launcher.cs")
& $csc @cscArgs
if ($LASTEXITCODE -ne 0) { throw "csc failed ($LASTEXITCODE)" }

Write-Host ("Done: {0}  ({1} MB)" -f $outExe, [math]::Round((Get-Item $outExe).Length / 1MB, 1))
