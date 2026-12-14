# EchoLearn 依赖包打包脚本（Windows）：tools（Python/Node/ffmpeg + 全部依赖） + 前端 node_modules + AI 模型 + 许可证。
# 用途：普通用户从 GitHub 下载本依赖包 + 源码，双击「一键安装.bat」即完成本地解压安装，
#       全程不联网、不碰镜像、不写系统环境（一切装进项目 tools\ 下）。
# 安全设计（与 package.ps1 同源）：
#   - 只复制白名单（tools / 前端 node_modules / data\models / licenses），绝不碰 .git/.env/数据库/日志
#   - robocopy /XJ 排除符号链接/联接；复制后完整性复核
#   - 前缀白名单 ZIP 自检（\ 与 / 都识别）：白名单外条目、敏感名、__pycache__ 一律拦截
#   - 内容扫描（第三方文本元数据查本机路径泄露）
#   - 压缩前重解析点扫描 + 敏感路径预检；流式 CreateFromDirectory 压缩
#   - 产物输出到 D:\EchoLearn-发布（项目外）；构建 ZIP 在 TEMP，自检通过后才原子发布
# 用法：先跑「一键安装.bat」装齐 tools\ 与模型，再运行本脚本。

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot

# ---- 0. 输出路径与清理 ----
if ([string]::IsNullOrWhiteSpace($env:TEMP)) {
    Write-Host "!! TEMP 环境变量为空，无法建立暂存目录" -ForegroundColor Red
    exit 1
}
$OutDir = Join-Path (Split-Path $Root -Parent) "EchoLearn-发布"
$Staging = Join-Path $env:TEMP ("echolearn-deps-staging-" + $PID)
$ZipBuildPath = Join-Path $env:TEMP ("EchoLearn-deps-win64.building-" + $PID + ".zip")
$ZipPath = Join-Path $OutDir "EchoLearn-deps-win64.zip"

function Fail($msg) {
    Write-Host ""
    Write-Host "!! 依赖包打包终止：$msg" -ForegroundColor Red
    if (Test-Path $Staging) {
        Remove-Item $Staging -Recurse -Force -ErrorAction SilentlyContinue
        if (Test-Path $Staging) { Write-Host "  警告: staging 删除失败，请手动删除: $Staging" -ForegroundColor Yellow }
    }
    if (Test-Path $ZipBuildPath) {
        Remove-Item $ZipBuildPath -Force -ErrorAction SilentlyContinue
        if (Test-Path $ZipBuildPath) { Write-Host "  警告: 构建中 ZIP 删除失败，请手动删除: $ZipBuildPath" -ForegroundColor Yellow }
    }
    exit 1
}

# 依赖包条目判定：只允许这些顶层前缀（外加三个仅作容器的空父目录）；白名单内也禁止敏感内容
function Test-DepsPath([string]$norm) {
    if ($norm -notmatch '^(tools|apps/desktop/node_modules|data/models|licenses)(/|$)' -and
        $norm -notmatch '^(apps|apps/desktop|data)/$' -and
        $norm -notmatch '^deps-info\.txt$') { return $true }
    if ($norm -match '(^|/)(\.git|\.duo)(/|$)' -or
        $norm -match '(^|/)(cookies\.txt|echolearn\.db|\.env($|[/.]))' -or
        $norm -match '(^|/)__pycache__(/|$)' -or
        $norm -match '\.pyc$' -or
        $norm -match '^tools/python/Scripts/.+') { return $true }
    return $false
}

Write-Host "===== EchoLearn 依赖包打包 =====" -ForegroundColor Cyan

# 清理旧 staging/构建残留（TEMP）
foreach ($s in @($Staging)) {
    if (Test-Path $s) { Remove-Item $s -Recurse -Force -ErrorAction SilentlyContinue }
}
if (Test-Path $ZipBuildPath) { Remove-Item $ZipBuildPath -Force -ErrorAction SilentlyContinue }

# ---- 1/6 原料校验 ----
Write-Host "1/6 校验原料 ..."
$missing = @()
foreach ($rel in @(
    "tools\python\python.exe",
    "tools\node\node.exe",
    "tools\node\npm.cmd",
    "tools\ffmpeg\bin\ffmpeg.exe",
    "tools\ffmpeg\bin\ffprobe.exe",
    "apps\desktop\node_modules\electron\dist\electron.exe",
    "data\models\whisper",
    "data\models\paddle"
)) {
    if (-not (Test-Path (Join-Path $Root $rel))) { $missing += $rel }
}
if ($missing.Count -gt 0) {
    Fail "缺少原料: $($missing -join ', ')（请先运行「一键安装.bat」并在应用里首次使用听写/OCR 下载模型）"
}
Write-Host "  原料齐全"

# ---- 2/6 复制白名单（robocopy /XJ） ----
Write-Host "2/6 复制白名单 ..."
New-Item -ItemType Directory -Force -Path $Staging | Out-Null

function Copy-Allow([string]$rel) {
    $src = Join-Path $Root $rel
    if (-not (Test-Path $src)) { Fail "白名单项缺失: $rel" }
    $dst = Join-Path $Staging $rel
    $dstDir = Split-Path $dst -Parent
    New-Item -ItemType Directory -Force -Path $dstDir | Out-Null
    robocopy $src $dst /E /XJ /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { Fail "复制失败: $rel（robocopy 退出码 $LASTEXITCODE）" }
    Write-Host "  复制: $rel"
}

foreach ($rel in @(
    "tools\python",
    "tools\node",
    "tools\ffmpeg",
    "apps\desktop\node_modules",
    "data\models"
)) { Copy-Allow $rel }

# 复制完整性复核（工具二进制 + AI 模型全部必需文件，逐项核对）
Write-Host "  完整性复核 ..."
$postMissing = @()
foreach ($rel in @(
    "tools\python\python.exe",
    "tools\node\node.exe",
    "tools\node\npm.cmd",
    "tools\ffmpeg\bin\ffmpeg.exe",
    "tools\ffmpeg\bin\ffprobe.exe",
    "apps\desktop\node_modules\electron\dist\electron.exe"
)) {
    if (-not (Test-Path (Join-Path $Staging $rel) -PathType Leaf)) { $postMissing += $rel }
}
# Whisper small：模型权重 + 配置 + 分词器 + 词表，四件套缺一不可
# （HF 缓存目录名随仓库 ID 变化，以 model.bin 定位后校验同目录四件套）
$wBin = Get-ChildItem (Join-Path $Staging "data\models\whisper") -Recurse -File -Filter "model.bin" -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $wBin) {
    $postMissing += "data\models\whisper\model.bin"
} else {
    $wDir = Split-Path $wBin.FullName -Parent
    foreach ($f in @("model.bin", "config.json", "tokenizer.json", "vocabulary.txt")) {
        if (-not (Test-Path (Join-Path $wDir $f) -PathType Leaf)) { $postMissing += "whisper-small\$f" }
    }
}
# PaddleOCR mobile det/rec：推理权重 + 配置，逐文件核对
foreach ($m in @("PP-OCRv5_mobile_det", "PP-OCRv5_mobile_rec")) {
    $md = Join-Path $Staging "data\models\paddle\official_models\$m"
    foreach ($f in @("config.json", "inference.json", "inference.pdiparams")) {
        if (-not (Test-Path (Join-Path $md $f) -PathType Leaf)) { $postMissing += "$m\$f" }
    }
}
if ($postMissing.Count -gt 0) { Fail "复制后 staging 缺失: $($postMissing -join ', ')" }

# 剥离 pip 控制台启动器（内嵌打包机绝对路径；应用全部走 python -m，无需它们）
$scriptsDir = Join-Path $Staging "tools\python\Scripts"
if (Test-Path $scriptsDir) {
    $n = (Get-ChildItem $scriptsDir -File -ErrorAction SilentlyContinue | Measure-Object).Count
    Get-ChildItem $scriptsDir -File -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue
    Remove-Item $scriptsDir -Force -ErrorAction SilentlyContinue
    Write-Host "  已剥离 Scripts 启动器 $n 个（清除本机路径残留）"
}

# ---- 3/6 清理缓存（只清 __pycache__/.pyc；保留 paddle 的 locks 等运行缓存） ----
Write-Host "3/6 清理缓存 ..."
Get-ChildItem $Staging -Recurse -Force -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -eq "__pycache__" -or $_.Name -eq ".pytest_cache" -or $_.Name -like "*.pyc" -or $_.Name -like "*.pyo" } |
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue

# ---- 4/6 收集许可证 + 版本说明 ----
Write-Host "4/6 收集许可证 ..."
$licDir = Join-Path $Staging "licenses"
New-Item -ItemType Directory -Force -Path $licDir | Out-Null
foreach ($tool in @("python", "node", "ffmpeg")) {
    $toolDir = Join-Path $Staging "tools\$tool"
    $lic = Get-ChildItem $toolDir -Recurse -Depth 3 -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match '^(LICENSE|COPYING|NOTICE)' } |
        Select-Object -First 1
    if ($lic) {
        Copy-Item $lic.FullName (Join-Path $licDir "$tool-$($lic.Name)") -Force
        Write-Host "  许可证: $tool -> licenses\$tool-$($lic.Name)"
    } else {
        Fail "缺少 $tool 的许可证（tools\$tool 下无 LICENSE）"
    }
}
$srcNote = Join-Path $licDir "ffmpeg-SOURCE.txt"
@"
ffmpeg 为 GPLv3 构建。依据 GPLv3 第 6 条，本软件分发构成对任何第三方提供
对应完整源代码的书面要约（自分发之日起三年内有效）。对应源代码（含构建脚本
与全部补丁）可从以下官方构建源获取：
  - https://www.gyan.dev/ffmpeg/builds/      （gyan.dev 官方构建）
  - https://github.com/BtbN/FFmpeg-Builds    （BtbN 官方构建，含 build.sh）
接收方也可直接向分发者索取源代码。
"@ | Out-File -FilePath $srcNote -Encoding UTF8
Write-Host "  许可证: ffmpeg 源码要约 -> licenses\ffmpeg-SOURCE.txt"

$info = Join-Path $Staging "deps-info.txt"
$commit = "unknown"
$tag = "unknown"
try {
    $commit = (& git -C $Root rev-parse HEAD 2>$null | Out-String).Trim()
    $tag = (& git -C $Root describe --tags --abbrev=0 2>$null | Out-String).Trim()
} catch { }
if (-not $commit) { $commit = "unknown" }
if (-not $tag) { $tag = "unknown" }
@"
EchoLearn 依赖包
================
依赖包版本: $tag
对应源码提交: $commit
打包时间: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')
内容：便携 Python 3.11（含后端全部 pip 依赖）、便携 Node（含前端全部 npm 依赖）、
      ffmpeg/ffprobe、Whisper 模型（small/tiny）、PaddleOCR 模型（PP-OCRv5 mobile）。
用途：与 EchoLearn 源码放在同一文件夹，双击「一键安装.bat」即本地解压安装，
      全程不联网、不写系统环境（全部装入项目 tools\ 与 data\models）。
"@ | Out-File -FilePath $info -Encoding UTF8
Write-Host "  已写入 deps-info.txt（版本 $tag，提交 $commit）"

# ---- 5/6 内容扫描（第三方文本元数据查本机路径泄露） ----
Write-Host "5/6 内容扫描 ..."
$rootBs  = [regex]::Escape(($Root -replace '/', '\'))
$rootFs  = [regex]::Escape(($Root -replace '\\', '/'))
$rootUrl = [regex]::Escape((($Root -replace '\\', '/') -replace ' ', '%20'))
$homeBs  = [regex]::Escape($env:USERPROFILE)
$homeFs  = [regex]::Escape(($env:USERPROFILE -replace '\\', '/'))
$localPathPattern = "$rootBs|$rootFs|$rootUrl|$homeBs|$homeFs"
$textExt = '^\.(json|txt|cfg|ini|py|js|cjs|mjs|ts|tsx|md|rst|html|css|map|bat|cmd|ps1|pth|yaml|yml)$'
$hits = @()
Get-ChildItem $Staging -Recurse -File -Force -ErrorAction SilentlyContinue | ForEach-Object {
    $rel = $_.FullName.Substring($Staging.Length + 1).Replace('\', '/')
    if ($rel -notmatch '^(tools|apps/desktop/node_modules)/') { return }
    if ($_.Length -gt 1MB) { return }
    if ($_.Extension -ne '' -and $_.Extension -notmatch $textExt) { return }
    try { $content = [IO.File]::ReadAllText($_.FullName) } catch { return }
    if ($content -match $localPathPattern) {
        $hits += $rel
        Write-Host "  !! 疑似本机路径: $rel" -ForegroundColor Red
    }
}
if ($hits.Count -gt 0) { Fail "内容扫描发现疑似本机路径，已终止并删除产物" }
Write-Host "  内容扫描通过"

# ---- 6/6 压缩 + 自检 + 发布 ----
Write-Host "6/6 压缩（约 1.5GB，耐心等）..."
$reparse = Get-ChildItem $Staging -Recurse -Force -ErrorAction SilentlyContinue |
    Where-Object { $_.Attributes -band [IO.FileAttributes]::ReparsePoint } |
    Select-Object -First 5
if ($reparse) {
    $names = ($reparse | ForEach-Object { $_.FullName.Substring($Staging.Length + 1) }) -join ', '
    Fail "staging 内发现符号链接/联接点: $names"
}
Write-Host "  压缩前敏感路径预检 ..."
$preBad = @()
Get-ChildItem $Staging -Recurse -Force -ErrorAction SilentlyContinue | ForEach-Object {
    $norm = $_.FullName.Substring($Staging.Length + 1).Replace('\', '/')
    if ($_.PSIsContainer) { $norm += '/' }
    if (Test-DepsPath $norm) { $preBad += $norm }
}
if ($preBad.Count -gt 0) {
    $preBad | Select-Object -First 10 | ForEach-Object { Write-Host "  !! 敏感路径: $_" -ForegroundColor Red }
    Fail "staging 含敏感路径，已终止并删除产物"
}
Add-Type -AssemblyName System.IO.Compression.FileSystem
try {
    [System.IO.Compression.ZipFile]::CreateFromDirectory($Staging, $ZipBuildPath, [System.IO.Compression.CompressionLevel]::Optimal, $false)
} catch {
    Fail "压缩失败: $($_.Exception.Message)"
}

Write-Host "ZIP 自检 ..."
$zip = [System.IO.Compression.ZipFile]::OpenRead($ZipBuildPath)
$bad = @()
try {
    foreach ($entry in $zip.Entries) {
        $norm = $entry.FullName.Replace('\', '/')
        if (Test-DepsPath $norm) { $bad += $entry.FullName }
    }
    if ($bad.Count -gt 0) {
        $bad | ForEach-Object { Write-Host "  !! 拦截: $_" -ForegroundColor Red }
        try { $zip.Dispose() } catch { }
        Fail "ZIP 含白名单外或敏感条目，已终止并删除产物"
    }
    Write-Host "  ZIP 自检通过"
} finally {
    if ($zip) { try { $zip.Dispose() } catch { } }
}

# 发布到归类文件夹（原子替换；失败保留上一份）
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
Write-Host "发布到: $ZipPath ..."
try {
    Move-Item $ZipBuildPath $ZipPath -Force
} catch {
    Write-Host "!! 发布失败: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "   已通过自检的 ZIP 保留在: $ZipBuildPath" -ForegroundColor Yellow
    exit 1
}
if (Test-Path $Staging) {
    Remove-Item $Staging -Recurse -Force -ErrorAction SilentlyContinue
    if (Test-Path $Staging) { Write-Host "警告: staging 清理失败，请手动删除: $Staging" -ForegroundColor Yellow }
}

# 生成 SHA-256 校验文件（与 ZIP 同名同目录；安装器据此校验完整性）
$shaFile = "$ZipPath.sha256"
$sha = (Get-FileHash -Algorithm SHA256 $ZipPath).Hash.ToLower()
"$sha  EchoLearn-deps-win64.zip" | Out-File -FilePath $shaFile -Encoding ASCII

$sizeMB = [math]::Round((Get-Item $ZipPath).Length / 1MB, 0)
Write-Host ""
Write-Host "===== 依赖包打包完成 =====" -ForegroundColor Green
Write-Host "ZIP: $ZipPath"
Write-Host "大小: ${sizeMB} MB"
Write-Host "SHA256: $sha"
Write-Host "校验文件: $shaFile"
Write-Host ""
Write-Host "用户使用方式（README 已说明）："
Write-Host "  1. 从 GitHub 下载源码 + 本依赖包 + .sha256 校验文件，放进同一文件夹"
Write-Host "  2. 双击「一键安装.bat」（校验 SHA-256 后本地解压，不联网；损坏会提示重新下载）"
Write-Host "  3. 双击「EchoLearn.bat」"
