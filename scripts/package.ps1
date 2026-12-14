# EchoLearn 打包脚本（Windows）：白名单复制 → 清理 → 许可证 → 秘密扫描 → 打成便携 ZIP。
# 安全设计：
#   - 只复制白名单（绝不碰 .git / data / .env / .duo / 日志 / 备份）
#   - 必需文件校验到真实二进制（空目录骨架不算数），缺失立即终止
#   - 前端构建用便携 tools\node（与随包发布的 Node 一致），构建后校验产物
#   - 复制时排除符号链接/联接（robocopy /XJ），复制后再做完整性复核
#   - 内容级秘密扫描覆盖全部项目文件（含 bat/yaml/无扩展名；第三方目录豁免）
#   - ZIP 敏感路径自检（\ 与 / 都识别；第三方目录精确豁免）→ 发现即删除产物并退出失败
#   - 产物输出到项目外（staging 在 TEMP 带 PID 后缀，ZIP 在桌面），不进 Git
# 用法：先跑「一键安装.bat」装好 tools/（便携 Python/Node/ffmpeg 必须齐全），再运行本脚本。

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot

# ---- 0. 输出路径与旧产物清理 ----
$Desktop = [Environment]::GetFolderPath('Desktop')
if ([string]::IsNullOrWhiteSpace($Desktop)) {
    Write-Host "!! 无法定位桌面目录（无 Desktop 环境），请勿以服务/计划任务方式运行本脚本" -ForegroundColor Red
    exit 1
}
if ([string]::IsNullOrWhiteSpace($env:TEMP)) {
    Write-Host "!! TEMP 环境变量为空，无法建立暂存目录" -ForegroundColor Red
    exit 1
}
$Staging = Join-Path $env:TEMP ("echolearn-release-staging-" + $PID)
$ZipPath = Join-Path $Desktop "EchoLearn-portable-win64.zip"
# 构建中的 ZIP 先放 TEMP：全部自检通过后才发布到桌面，未验收产物绝不进入同步目录
$ZipBuildPath = Join-Path $env:TEMP ("EchoLearn-portable-win64.building-" + $PID + ".zip")
if ($Desktop -match 'OneDrive') {
    Write-Host ""
    Write-Host "!! 检测到桌面位于 OneDrive（自动同步目录）" -ForegroundColor Red
    Write-Host "   1.7GB 成品会被立即同步上云（公司/学校账户可见），未验收的中间产物也会外发。" -ForegroundColor Red
    Write-Host "   请先：右键 OneDrive 图标 → 暂停同步（或退出 OneDrive），然后重新运行本脚本。" -ForegroundColor Red
    exit 1
}

function Fail($msg) {
    Write-Host ""
    Write-Host "!! 打包终止：$msg" -ForegroundColor Red
    if (Test-Path $Staging) {
        Remove-Item $Staging -Recurse -Force -ErrorAction SilentlyContinue
        if (Test-Path $Staging) { Write-Host "  警告: staging 删除失败，请手动删除: $Staging" -ForegroundColor Yellow }
    }
    if (Test-Path $ZipBuildPath) {
        Remove-Item $ZipBuildPath -Force -ErrorAction SilentlyContinue
        if (Test-Path $ZipBuildPath) { Write-Host "  警告: 构建中 ZIP 删除失败（可能被占用），请手动删除: $ZipBuildPath" -ForegroundColor Yellow }
    }
    # 注意：不删除桌面上的上一份正式 ZIP——失败时保留最近一份可用成品
    exit 1
}

# 敏感路径判定（staging 预检与 ZIP 自检共用；入参为已把 \ 换成 / 的相对路径，目录以 / 结尾）
# 注意命名约定：项目自身（含 dist 构建产物）不得使用 data/logs/backups 目录名，否则会被自检阻断
function Test-SensitivePath([string]$norm) {
    $tp = $norm -match '(^|/)(node_modules|tools|licenses)(/|$)'
    # 绝对敏感：任何位置出现都阻断（第三方目录同样阻断）
    if ($norm -match '(^|/)(\.git|\.duo)(/|$)' -or
        $norm -match '(^|/)(cookies\.txt|echolearn\.db)' ) { return $true }
    # 项目文件专属（第三方目录豁免，避免误杀其自带的 data/ 目录、测试 .env、证书等）
    if (-not $tp -and (
        $norm -match '(^|/)\.env($|[/.])' -or
        $norm -match '(^|/)\.envrc$' -or
        $norm -match '(^|/)(data|backups|logs|__pycache__|\.pytest_cache)(/|$)' -or
        $norm -match '(^|/)(config\.json|.*\.(db|sqlite|sqlite3)(-(wal|journal|shm))?|.*\.(pem|key)|.*\.(log|bak|old|backup))$'
    )) { return $true }
    return $false
}

Write-Host "===== EchoLearn 打包 =====" -ForegroundColor Cyan

# 输出位置可写性预检（在耗时的复制/压缩之前失败，而不是十几分钟后才失败）
try {
    $probe = Join-Path $Desktop (".echolearn-write-probe-" + $PID)
    [IO.File]::WriteAllText($probe, "probe")
    Remove-Item $probe -Force -ErrorAction SilentlyContinue
} catch {
    Write-Host ""
    Write-Host "!! 桌面不可写: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "   可能原因：受控文件夹访问拦截 / OneDrive 同步占用 / 无写入权限。" -ForegroundColor Red
    Write-Host "   请暂停 OneDrive、或关闭「受控文件夹访问」，或改用其他输出位置。" -ForegroundColor Red
    exit 1
}

# 清理旧版脚本可能留在项目根目录的产物（防误提交进 Git）
foreach ($legacy in @((Join-Path $Root "release-staging"), (Join-Path $Root "EchoLearn-portable-win64.zip"))) {
    if (Test-Path $legacy) {
        Write-Host "清理旧产物: $legacy"
        Remove-Item $legacy -Recurse -Force -ErrorAction SilentlyContinue
    }
}
# 清理旧版固定名 staging 与本次 staging/build 残留（TEMP）
foreach ($s in @((Join-Path $env:TEMP "echolearn-release-staging"), $Staging)) {
    if (Test-Path $s) { Remove-Item $s -Recurse -Force -ErrorAction SilentlyContinue }
}
if (Test-Path $ZipBuildPath) { Remove-Item $ZipBuildPath -Force -ErrorAction SilentlyContinue }
# 桌面上的正式 ZIP 不在此删除：新包全部自检通过后才原子替换，失败时保留上一份可用成品

# ---- 1/7 必需文件校验（真实文件 + 版本/依赖实测；dist 由本脚本构建，不在此列） ----
Write-Host "1/7 校验必需文件 ..."
$missing = @()
foreach ($rel in @(
    "apps\desktop\electron\main.cjs",
    "apps\desktop\electron\preload.cjs",
    "apps\desktop\package.json",
    "apps\desktop\node_modules\electron\dist\electron.exe",
    "apps\server\app\main.py",
    "apps\server\alembic.ini",
    "tools\ffmpeg\bin\ffmpeg.exe",
    "tools\ffmpeg\bin\ffprobe.exe",
    "README.md"
)) {
    if (-not (Test-Path (Join-Path $Root $rel) -PathType Leaf)) { $missing += $rel }
}
# 便携 Node/Python 的目录层级随版本变化，递归找真实二进制（后续步骤复用）
$nodeExe = Get-ChildItem (Join-Path $Root "tools\node") -Recurse -Filter "node.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
$npmCmd  = Get-ChildItem (Join-Path $Root "tools\node") -Recurse -Filter "npm.cmd" -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName -notmatch '[\\/]node_modules[\\/]' } | Select-Object -First 1
if (-not $npmCmd) {
    $npmCmd = Get-ChildItem (Join-Path $Root "tools\node") -Recurse -Filter "npm.cmd" -ErrorAction SilentlyContinue | Select-Object -First 1
}
$pyExe = Get-ChildItem (Join-Path $Root "tools\python") -Recurse -Filter "python.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $nodeExe) { $missing += "tools\node\node.exe" }
if (-not $npmCmd) { $missing += "tools\node\npm.cmd" }
if (-not $pyExe) { $missing += "tools\python\python.exe" }
# 版本与依赖实测（目录骨架在但工具坏掉的不算数）
if ($nodeExe) {
    $nodeVer = (& $nodeExe.FullName -v 2>&1 | Out-String).Trim()
    if ($nodeVer -notmatch '^v\d+' -or [int]($nodeVer.TrimStart('v').Split('.')[0]) -lt 20) {
        $missing += "tools\node 版本不符: $nodeVer（要求 Node 20+）"
    }
}
if ($pyExe) {
    $pyVer = (& $pyExe.FullName --version 2>&1 | Out-String).Trim()
    if ($pyVer -notmatch '^Python 3\.11\.\d+') {
        $missing += "tools\python 版本不符: $pyVer（要求 Python 3.11）"
    } else {
        & $pyExe.FullName -c "import uvicorn, paddleocr, faster_whisper" 2>$null | Out-Null
        if ($LASTEXITCODE -ne 0) {
            $missing += "后端依赖不完整（uvicorn/paddleocr/faster_whisper 导入失败，请先运行「一键安装.bat」）"
        }
    }
}
if ($missing.Count -gt 0) {
    Fail "缺少必需文件: $($missing -join ', ')（请先运行「一键安装.bat」装齐便携环境，再打包）"
}
Write-Host "  必需文件齐全"

# ---- 2/7 构建前端（用便携 tools\node，与随包发布的 Node 一致） ----
Write-Host "2/7 构建前端（便携 Node）..."
if (-not $nodeExe -or -not $npmCmd) { Fail "便携 Node 不完整，无法构建（tools\node 缺 node.exe/npm.cmd）" }
$env:PATH = "$(Split-Path $nodeExe.FullName -Parent);$env:PATH"
$buildStart = Get-Date
Push-Location (Join-Path $Root "apps\desktop")
& $npmCmd.FullName run build
if ($LASTEXITCODE -ne 0) { Pop-Location; Fail "前端构建失败（npm run build 退出码 $LASTEXITCODE）" }
Pop-Location
$distIndex = Join-Path $Root "apps\desktop\dist\index.html"
if (-not (Test-Path $distIndex -PathType Leaf)) {
    Fail "构建完成但 dist\index.html 不存在，构建脚本异常"
}
if ((Get-Item $distIndex).LastWriteTime -lt $buildStart) {
    Fail "构建后 dist\index.html 时间戳未更新（早于构建开始），构建脚本疑似未真正执行"
}

# ---- 3/7 复制白名单（robocopy /XJ 排除符号链接/联接） ----
Write-Host "3/7 复制白名单 ..."
New-Item -ItemType Directory -Force -Path $Staging | Out-Null

function Copy-Allow([string]$rel) {
    $src = Join-Path $Root $rel
    if (-not (Test-Path $src)) { Fail "白名单项缺失: $rel" }
    $dst = Join-Path $Staging $rel
    if ((Get-Item $src).PSIsContainer) {
        $dstDir = Split-Path $dst -Parent
        New-Item -ItemType Directory -Force -Path $dstDir | Out-Null
        robocopy $src $dst /E /XJ /NFL /NDL /NJH /NJS /NP | Out-Null
        if ($LASTEXITCODE -ge 8) { Fail "复制失败: $rel（robocopy 退出码 $LASTEXITCODE）" }
    } else {
        $dstDir = Split-Path $dst -Parent
        New-Item -ItemType Directory -Force -Path $dstDir | Out-Null
        Copy-Item $src $dst -Force
    }
    Write-Host "  复制: $rel"
}

$allowlist = @(
    "apps\desktop\dist",
    "apps\desktop\electron",
    "apps\desktop\package.json",
    "apps\desktop\node_modules",
    "apps\server\app",
    "apps\server\alembic",
    "apps\server\alembic.ini",
    "apps\server\requirements.txt",
    "tools\python",
    "tools\node",
    "tools\ffmpeg",
    "启动 EchoLearn.bat",
    "EchoLearn.bat",
    "README.md"
)
foreach ($rel in $allowlist) { Copy-Allow $rel }
if (Test-Path (Join-Path $Root "LICENSE")) { Copy-Allow "LICENSE" }

# 复制完整性复核（robocopy /XJ 可能静默跳过，复核真实二进制都在 staging）
Write-Host "  复制完整性复核 ..."
$postMissing = @()
foreach ($rel in @(
    "apps\desktop\dist\index.html",
    "apps\desktop\electron\main.cjs",
    "apps\desktop\electron\preload.cjs",
    "apps\desktop\package.json",
    "apps\desktop\node_modules\electron\dist\electron.exe",
    "apps\server\app\main.py",
    "apps\server\alembic.ini",
    "tools\ffmpeg\bin\ffmpeg.exe",
    "tools\ffmpeg\bin\ffprobe.exe",
    "README.md"
)) {
    if (-not (Test-Path (Join-Path $Staging $rel) -PathType Leaf)) { $postMissing += $rel }
}
if (-not (Get-ChildItem (Join-Path $Staging "tools\node") -Recurse -Filter "node.exe" -ErrorAction SilentlyContinue | Select-Object -First 1)) { $postMissing += "tools\node\node.exe" }
if (-not (Get-ChildItem (Join-Path $Staging "tools\python") -Recurse -Filter "python.exe" -ErrorAction SilentlyContinue | Select-Object -First 1)) { $postMissing += "tools\python\python.exe" }
if ($postMissing.Count -gt 0) { Fail "复制后 staging 缺失: $($postMissing -join ', ')" }

# ---- 4/7 清理缓存/临时文件 ----
Write-Host "4/7 清理缓存/临时 ..."
Get-ChildItem $Staging -Recurse -Force -ErrorAction SilentlyContinue |
    Where-Object {
        $_.Name -eq "__pycache__" -or $_.Name -eq ".pytest_cache" -or
        $_.Name -like "*.pyc" -or $_.Name -like "*.pyo" -or
        $_.Name -like "*.lock" -or $_.Name -like "*.temp" -or
        $_.FullName -match '[\\/]\.(temp|lock|tmp)[\\/]'
    } |
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue

# ---- 5/7 收集第三方许可证（Python/Node/ffmpeg 的许可义务） ----
Write-Host "5/7 收集第三方许可证 ..."
$licDir = Join-Path $Staging "licenses"
New-Item -ItemType Directory -Force -Path $licDir | Out-Null
# GPL 分发义务：随包附上 ffmpeg 构建的源代码获取方式（对应源码的书面要约）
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
$licMissing = @()
foreach ($tool in @("python", "node", "ffmpeg")) {
    $toolDir = Join-Path $Staging "tools\$tool"
    $lic = Get-ChildItem $toolDir -Recurse -Depth 3 -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match '^(LICENSE|COPYING|NOTICE)' } |
        Select-Object -First 1
    if ($lic) {
        Copy-Item $lic.FullName (Join-Path $licDir "$tool-$($lic.Name)") -Force
        Write-Host "  许可证: $tool -> licenses\$tool-$($lic.Name)"
    } else {
        $licMissing += $tool
    }
}
foreach ($tool in @($licMissing)) {
    if ($tool -eq "ffmpeg") {
        # gyan/BtbN 两源均为 GPLv3 构建，可自动取官方 GPLv3 文本
        $licOk = $false
        foreach ($u in @(
            "https://www.gnu.org/licenses/gpl-3.0.txt",
            "https://ghfast.top/https://www.gnu.org/licenses/gpl-3.0.txt"
        )) {
            try {
                Invoke-WebRequest -Uri $u -OutFile (Join-Path $licDir "ffmpeg-LICENSE.txt") -UseBasicParsing -TimeoutSec 60
                $licOk = $true
                break
            } catch {
                Write-Host "  许可证下载源失败，试下一个 ..." -ForegroundColor Yellow
            }
        }
        if ($licOk) { Write-Host "  许可证: ffmpeg -> licenses\ffmpeg-LICENSE.txt（自动下载 GPLv3）"; continue }
    }
    Fail "缺少 $tool 的许可证（tools\$tool 下无 LICENSE 且自动获取失败）。请从官网下载 LICENSE 放入 tools\$tool 后重新打包"
}

# ---- 6/7 内容级秘密扫描（两层：第一方全量秘密模式；第三方目录查本机路径泄露） ----
Write-Host "6/7 内容级秘密扫描 ..."
$thirdPartySeg = '(^|/)(node_modules|tools|licenses)(/|$)'
# 用户目录路径：任意盘符 + UNC 形态（D:/Users、\\server\share\Users 均命中）
$usersPathPat = '([A-Za-z]:[\\/]|\\\\[^\\]+\\[^\\]+\\)Users[\\/]'
$secretPattern = "sk-[A-Za-z0-9-]{20,}|gho_[A-Za-z0-9]{30,}|ghp_[A-Za-z0-9]{30,}|-----BEGIN [A-Z0-9 ]*PRIVATE KEY|SESSDATA=[A-Za-z0-9%]+|$usersPathPat|%USERPROFILE%"
# 本机路径泄露模式（第三方目录也查，防安装元数据/direct_url.json 带出打包机路径）
# 覆盖三种形态：反斜杠、正斜杠、URL 编码（file:///D:/python%20use/...）
$rootBs  = [regex]::Escape(($Root -replace '/', '\'))
$rootFs  = [regex]::Escape(($Root -replace '\\', '/'))
$rootUrl = [regex]::Escape((($Root -replace '\\', '/') -replace ' ', '%20'))
# 第三方只查本项目路径 + 打包机真实用户名路径。
# 注意：泛化 C:\Users / %USERPROFILE% 会命中第三方包文档里的用法示例（npm/env-paths/
# platformdirs 等大量引用），属假阳性；真实泄露只会带出本项目路径或本机实际用户名。
$homeBs = [regex]::Escape($env:USERPROFILE)
$homeFs = [regex]::Escape(($env:USERPROFILE -replace '\\', '/'))
$localPathPattern = "$rootBs|$rootFs|$rootUrl|$homeBs|$homeFs"
$thirdPartyExt = '^\.(json|txt|cfg|ini|py|js|cjs|mjs|ts|tsx|md|rst|html|css|map|bat|cmd|ps1|pth|yaml|yml)$'
$hits = @()
Get-ChildItem $Staging -Recurse -File -Force -ErrorAction SilentlyContinue | ForEach-Object {
    $rel = $_.FullName.Substring($Staging.Length + 1).Replace('\', '/')
    $tp = $rel -match $thirdPartySeg
    if ($tp) {
        # 第三方目录：只查本机路径泄露，且只读文本类元数据（避免公开测试密钥/二进制误报）
        if ($_.Length -gt 1MB) { return }
        if ($_.Extension -ne '' -and $_.Extension -notmatch $thirdPartyExt) { return }
    }
    # 第一方文件不设大小上限（本就少而小），必须全部可读可扫
    try { $content = [IO.File]::ReadAllText($_.FullName) } catch {
        if (-not $tp) { Fail "内容扫描无法读取项目文件: $rel" }
        return
    }
    $pattern = if ($tp) { $localPathPattern } else { $secretPattern }
    if ($content -match $pattern) {
        $hits += $rel
        Write-Host "  !! 疑似秘密/本机路径: $rel" -ForegroundColor Red
    }
}
if ($hits.Count -gt 0) { Fail "内容扫描发现疑似秘密或本机路径，已终止并删除产物" }
Write-Host "  内容扫描通过"

# ---- 7/7 打成 ZIP ----
Write-Host "7/7 打成 ZIP（约 1.7GB，耐心等）..."
# 压缩前最终防线：staging 内不应残留任何重解析点（符号链接/联接点）
$reparse = Get-ChildItem $Staging -Recurse -Force -ErrorAction SilentlyContinue |
    Where-Object { $_.Attributes -band [IO.FileAttributes]::ReparsePoint } |
    Select-Object -First 5
if ($reparse) {
    $names = ($reparse | ForEach-Object { $_.FullName.Substring($Staging.Length + 1) }) -join ', '
    Fail "staging 内发现符号链接/联接点: $names"
}
# 压缩前敏感路径预检（fail-fast：避免压缩十几分钟后才在 ZIP 自检处失败）
Write-Host "  压缩前敏感路径预检 ..."
$preBad = @()
Get-ChildItem $Staging -Recurse -Force -ErrorAction SilentlyContinue | ForEach-Object {
    $norm = $_.FullName.Substring($Staging.Length + 1).Replace('\', '/')
    if ($_.PSIsContainer) { $norm += '/' }
    if (Test-SensitivePath $norm) { $preBad += $norm }
}
if ($preBad.Count -gt 0) {
    $preBad | Select-Object -First 10 | ForEach-Object { Write-Host "  !! 敏感路径: $_" -ForegroundColor Red }
    Fail "staging 含敏感路径，已终止并删除产物"
}
# 用流式 CreateFromDirectory 代替 Compress-Archive（后者 2GB MemoryStream 上限，1.7GB 成品会踩线）
# 先写 TEMP 构建路径，自检通过后才发布
Add-Type -AssemblyName System.IO.Compression.FileSystem
try {
    [System.IO.Compression.ZipFile]::CreateFromDirectory($Staging, $ZipBuildPath, [System.IO.Compression.CompressionLevel]::Optimal, $false)
} catch {
    Fail "压缩失败: $($_.Exception.Message)"
}

# ZIP 敏感路径自检（\ 与 / 都识别；第三方目录精确豁免；发现即删产物退出失败）
Write-Host "ZIP 敏感路径自检 ..."
$zip = [System.IO.Compression.ZipFile]::OpenRead($ZipBuildPath)
$bad = @()
try {
    foreach ($entry in $zip.Entries) {
        $norm = $entry.FullName.Replace('\', '/')
        if (Test-SensitivePath $norm) { $bad += $entry.FullName }
    }
    if ($bad.Count -gt 0) {
        $bad | ForEach-Object { Write-Host "  !! 泄漏: $_" -ForegroundColor Red }
        try { $zip.Dispose() } catch { }
        Fail "ZIP 含敏感路径，已终止并删除产物"
    }
    Write-Host "  ZIP 路径自检通过"
} finally {
    if ($zip) { try { $zip.Dispose() } catch { } }
}

# 全部自检通过 → 发布到正式位置（原子替换；上一份成品在此之前完好无损）
Write-Host "发布到: $ZipPath ..."
try {
    Move-Item $ZipBuildPath $ZipPath -Force
} catch {
    Write-Host "!! 发布失败: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "   已通过全部自检的 ZIP 保留在: $ZipBuildPath" -ForegroundColor Yellow
    Write-Host "   请处理后手动把它复制到目标位置（或重新运行本脚本）。" -ForegroundColor Yellow
    exit 1
}

# 成功：清理 staging（TEMP 不留整份拷贝）
if (Test-Path $Staging) {
    Remove-Item $Staging -Recurse -Force -ErrorAction SilentlyContinue
    if (Test-Path $Staging) { Write-Host "警告: staging 清理失败（约 1.7GB 残留），请手动删除: $Staging" -ForegroundColor Yellow }
}

$sizeMB = [math]::Round((Get-Item $ZipPath).Length / 1MB, 0)
Write-Host ""
Write-Host "===== 打包完成 =====" -ForegroundColor Green
Write-Host "ZIP: $ZipPath"
Write-Host "大小: ${sizeMB} MB"
Write-Host ""
Write-Host "验收步骤（缺一不可）："
Write-Host "  1. 把 ZIP 拷到一台【干净的 Windows】，解压到【全新目录】"
Write-Host "  2. 双击「启动 EchoLearn.bat」，确认后端启动、窗口打开"
Write-Host "  3. 实测：视频导入、OCR、Whisper 听写、生词本截图识别、备份"
Write-Host "注意：Whisper/Paddle 模型首次使用才下载，成品并非完全离线；"
Write-Host "      分发时请带上 licenses\ 目录里的第三方许可证与源码要约。"
Write-Host ""
Write-Host "自检边界：路径检查为白名单+黑名单组合，第三方二进制与大文件不在内容扫描范围，"
Write-Host "          不构成「数学意义上无秘密」的保证。正式发布前建议用独立秘密扫描器复查一次。"
