param(
    [string]$Repo = $(if ($env:YLMZSRHT_REPO) { $env:YLMZSRHT_REPO } else { "Serhatylmz68/ylmzsrht" }),
    [string]$Branch = "main"
)

$ErrorActionPreference = "Stop"

$BridgeDir = Join-Path $HOME ".ai-bridge-ylmzsrht"
$BinDir    = Join-Path $HOME ".local\bin"
$GemSkill  = Join-Path $HOME ".gemini\config\skills\ylmzsrht"
$ClSkill   = Join-Path $HOME ".claude\skills\ylmzsrht"

$ScriptDir = if ($PSScriptRoot) { $PSScriptRoot } else { (Get-Location).Path }
$TempDir   = $null
$SourceDir = $null

try {
    if ((Test-Path (Join-Path $ScriptDir "src\orchestrator.py")) -and
        (Test-Path (Join-Path $ScriptDir "src\launcher_gui.py"))) {
        $SourceDir = $ScriptDir
        Write-Host "Yerel kaynak klasoru kullaniliyor: $SourceDir" -ForegroundColor Cyan
    } else {
        $TempDir = Join-Path ([IO.Path]::GetTempPath()) ("ylmzsrht-install-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
        New-Item -ItemType Directory -Force -Path $TempDir | Out-Null
        $ZipPath = Join-Path $TempDir "repo.zip"
        $ZipUrl  = "https://github.com/$Repo/archive/refs/heads/$Branch.zip"
        Write-Host "GitHub uzerinden indiriliyor: $ZipUrl" -ForegroundColor Cyan
        Invoke-WebRequest -Uri $ZipUrl -OutFile $ZipPath -UseBasicParsing
        Expand-Archive -Path $ZipPath -DestinationPath $TempDir -Force
        $Extracted = Get-ChildItem -Path $TempDir -Directory | Select-Object -First 1
        if (-not $Extracted) {
            throw "Indirilen arsiv acilamadi."
        }
        $SourceDir = $Extracted.FullName
    }

    foreach ($d in @($BridgeDir, $BinDir, $GemSkill, $ClSkill)) {
        New-Item -ItemType Directory -Force -Path $d | Out-Null
    }

    # 1. Python kaynak dosyalarini kopyala
    foreach ($f in @("orchestrator.py", "launcher_gui.py", "gemini_guard.py")) {
        Copy-Item (Join-Path $SourceDir "src\$f") (Join-Path $BridgeDir $f) -Force
    }

    # 2. models.json yoksa varsayilan sablondan olustur (mevcut ayarlar korunur)
    $ModelsDst = Join-Path $BridgeDir "models.json"
    if (-not (Test-Path $ModelsDst)) {
        Copy-Item (Join-Path $SourceDir "src\models.default.json") $ModelsDst -Force
    }

    # 3. Antigravity / Gemini ve Claude skill dosyalarini kur
    Copy-Item (Join-Path $SourceDir "skills\ylmzsrht\SKILL.md") (Join-Path $GemSkill "SKILL.md") -Force
    Copy-Item (Join-Path $SourceDir "skills\ylmzsrht-claude\SKILL.md") (Join-Path $ClSkill "SKILL.md") -Force

    # 4. Komut kisayollarini olustur (PowerShell/CMD + Git Bash)
    $Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [IO.File]::WriteAllText((Join-Path $BinDir "ylmzsrht-bridge.cmd"),
        "@echo off`r`npython `"%USERPROFILE%\.ai-bridge-ylmzsrht\orchestrator.py`" %*`r`n", $Utf8NoBom)
    [IO.File]::WriteAllText((Join-Path $BinDir "ylmzsrht-bridge-gui.cmd"),
        "@echo off`r`npython `"%USERPROFILE%\.ai-bridge-ylmzsrht\launcher_gui.py`" %*`r`n", $Utf8NoBom)
    [IO.File]::WriteAllText((Join-Path $BinDir "ylmzsrht-bridge"),
        "#!/bin/sh`nexec python `"`$HOME/.ai-bridge-ylmzsrht/orchestrator.py`" `"`$@`"`n", $Utf8NoBom)
    [IO.File]::WriteAllText((Join-Path $BinDir "ylmzsrht-bridge-gui"),
        "#!/bin/sh`nexec python `"`$HOME/.ai-bridge-ylmzsrht/launcher_gui.py`" `"`$@`"`n", $Utf8NoBom)

    # 5. ~/.local/bin yolunu kullanici PATH degiskenine ekle
    $UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
    $PathParts = @()
    if ($UserPath) { $PathParts = $UserPath -split ";" | Where-Object { $_ } }
    if ($PathParts -notcontains $BinDir) {
        $NewPath = (@($UserPath, $BinDir) | Where-Object { $_ }) -join ";"
        [Environment]::SetEnvironmentVariable("Path", $NewPath, "User")
        $env:Path = "$env:Path;$BinDir"
        Write-Host "PATH guncellendi: $BinDir" -ForegroundColor Green
    }

    # 6. Yerel CLI yollarini ve modelleri tara (discover)
    $PyCmd = Get-Command python -ErrorAction SilentlyContinue
    if ($PyCmd) {
        Write-Host "Yerel CLI ve modeller taraniyor (discover)..." -ForegroundColor Cyan
        & python (Join-Path $BridgeDir "orchestrator.py") discover
    } else {
        Write-Warning "Python 3 bulunamadi. Python 3.10+ kurduktan sonra 'ylmzsrht-bridge discover' calistirin."
    }

    Write-Host ""
    Write-Host "Kurulum tamamlandi!" -ForegroundColor Green
    Write-Host "  GUI baslatmak icin : ylmzsrht-bridge-gui"
    Write-Host "  Sohbet komutu      : /ylmzsrht"
}
finally {
    if ($TempDir -and (Test-Path $TempDir)) {
        Remove-Item -Recurse -Force $TempDir -ErrorAction SilentlyContinue
    }
}
