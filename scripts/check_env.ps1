# EchoLearn 环境检查脚本（Windows PowerShell）
# 逐项检查开发所需工具，输出状态，不阻塞（末尾以退出码汇总）。

$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot
$ToolsDir = Join-Path $Root "tools"

$script:Pass = 0; $script:Fail = 0; $script:Warn = 0
function Ok($msg)   { Write-Host "[OK]   $msg" -ForegroundColor Green;  $script:Pass++ }
function Fail($msg) { Write-Host "[缺失] $msg" -ForegroundColor Red;    $script:Fail++ }
function Warn($msg) { Write-Host "[警告] $msg" -ForegroundColor Yellow; $script:Warn++ }

Write-Host "===== EchoLearn 环境检查 ====="
Write-Host "项目根目录: $Root`n"

# 1. Node.js（要求 20+；优先项目内 tools\node）
$nodeExe = $null
$localNode = Join-Path $ToolsDir "node\node.exe"
if (Test-Path $localNode) { $nodeExe = $localNode }
elseif (Get-Command node -ErrorAction SilentlyContinue) { $nodeExe = "node" }
if ($nodeExe) {
    try {
        $nodeVer = (& $nodeExe -v)
        $major = [int]($nodeVer.TrimStart('v').Split('.')[0])
        if ($major -ge 20) { Ok "Node.js $nodeVer" } else { Fail "Node.js $nodeVer 版本过低，需要 20+" }
    } catch { Fail "Node.js 版本检测失败" }
} else { Fail "Node.js 未安装（运行 setup 会自动下载到 tools\node）" }

# 2. npm（优先与已找到的 node 同目录，其次 PATH）
$npmCmd = "npm"
if ($nodeExe -match '[\\/]') {
    $npmNext = Join-Path (Split-Path $nodeExe -Parent) "npm.cmd"
    if (Test-Path $npmNext) { $npmCmd = $npmNext }
}
try { Ok "npm $(& $npmCmd -v 2>&1)" } catch { Fail "npm 未安装（随 Node.js 一起安装）" }

# 3. Python：优先项目内便携 tools\python（递归定位版本子目录），其次旧 venv（要求 3.11）
$localPy = Get-ChildItem (Join-Path $ToolsDir "python") -Recurse -Filter "python.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
$venvPy = Join-Path $Root "apps\server\.venv\Scripts\python.exe"
if ($localPy) {
    $pyVer = & $localPy.FullName --version 2>&1
} elseif (Test-Path $venvPy) {
    $pyVer = & $venvPy --version 2>&1
} else {
    try { $pyVer = (python --version 2>&1) } catch { $pyVer = "" }
}
if ($pyVer -match 'Python\s+(\d+)\.(\d+)') {
    $pyMM = "$($Matches[1]).$($Matches[2])"
    if ($pyMM -eq '3.11') { Ok "Python: $pyVer（$pyMM）" }
    elseif ($pyMM -eq '3.12' -or $pyMM -eq '3.13') { Warn "Python: $pyVer——建议 3.11（3.12/3.13 可能兼容）" }
    else { Warn "Python: $pyVer——要求 3.11（当前 $pyMM 未验证，可能有兼容问题）" }
} else {
    Fail "Python 未找到（请先运行 scripts\setup.ps1）"
}

# 4. ffmpeg（项目内 tools\ffmpeg 优先，其次 PATH，再次 winget 目录；阶段 2 起必需）
$ffmpegOk = $false
$localFfmpeg = Join-Path $ToolsDir "ffmpeg\bin\ffmpeg.exe"
if (Test-Path $localFfmpeg) {
    $v = (& $localFfmpeg -version 2>&1 | Select-Object -First 1)
    Ok "ffmpeg: $v（tools 便携版）"; $ffmpegOk = $true
}
if (-not $ffmpegOk) {
    try { $v = (ffmpeg -version 2>&1 | Select-Object -First 1); Ok "ffmpeg: $v"; $ffmpegOk = $true } catch {}
}
if (-not $ffmpegOk) {
    $wingetBin = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\Gyan.FFmpeg*\ffmpeg-*\bin" -Directory -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending | Select-Object -First 1
    if ($wingetBin -and (Test-Path (Join-Path $wingetBin.FullName "ffmpeg.exe"))) {
        $v = (& (Join-Path $wingetBin.FullName "ffmpeg.exe") -version 2>&1 | Select-Object -First 1)
        Ok "ffmpeg: $v（winget 目录，当前会话 PATH 未生效）"
    } else {
        Warn "ffmpeg 未找到（运行 setup 会自动下载到 tools\ffmpeg）"
    }
}

# 5. git
try { Ok "git $(git --version)" } catch { Fail "git 未安装" }

# 6. NVIDIA GPU（可选）
try {
    $gpu = (nvidia-smi --query-gpu=name --format=csv,noheader 2>$null | Select-Object -First 1)
    if ($gpu) { Ok "NVIDIA GPU: $gpu（Whisper 可使用 CUDA）" } else { throw "no gpu" }
} catch { Warn "未检测到 NVIDIA 显卡：Whisper 将使用 CPU 模式 + small 模型（默认配置已适配）" }

Write-Host "`n===== 汇总: $Pass 项正常, $Warn 项警告, $Fail 项缺失 ====="
if ($Fail -gt 0) { exit 1 }
