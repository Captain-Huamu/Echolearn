# EchoLearn 一键安装脚本（Windows PowerShell）
# 检查环境 → 自动准备便携工具（Python/Node/ffmpeg 装到项目 tools/ 下，不进系统、不占 C 盘）→ 安装依赖。
# 便携工具不影响用户其它软件和默认配置。

# 下载来源（由「一键安装.bat」菜单传入）：
#   -Source mirror   镜像源（公开 CDN：华为云 / npmmirror / 阿里云，国内快）
#   -Source official 官方源（python.org / nodejs.org / gyan.dev / PyPI / npm）
param([string]$Source = "mirror")
$useMirror = ($Source -ne "official")

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$ToolsDir = Join-Path $Root "tools"

# 避免 GBK 控制台下 pip 输出乱码报错
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

Write-Host "===== EchoLearn 一键安装 =====" -ForegroundColor Cyan
if ($useMirror) {
    Write-Host "[source] 镜像源（公开 CDN：华为云 / npmmirror / 阿里云）" -ForegroundColor Cyan
} else {
    Write-Host "[source] 官方源（python.org / nodejs.org / gyan.dev / PyPI / npm）" -ForegroundColor Cyan
}

# 0. 先跑一遍环境检查
& powershell -ExecutionPolicy Bypass -File "$PSScriptRoot\check_env.ps1"
Write-Host ""

function Test-Command($name) { return [bool](Get-Command $name -ErrorAction SilentlyContinue) }

# 下载文件并显示百分比进度条（Write-Progress）；失败自动重试，卡死 2 分钟即超时换源
function Download-File([string]$url, [string]$dest, [string]$label = "") {
    for ($attempt = 1; $attempt -le 2; $attempt++) {
        $req = $null; $resp = $null; $src = $null; $dst = $null
        try {
            $req = [System.Net.HttpWebRequest]::Create($url)
            $req.Timeout = 120000
            $req.ReadWriteTimeout = 120000
            $resp = $req.GetResponse()
            $total = [int64]$resp.ContentLength
            $src = $resp.GetResponseStream()
            $dst = [System.IO.File]::Create($dest)
            $buf = New-Object byte[] 65536
            $done = [int64]0
            while (($n = $src.Read($buf, 0, $buf.Length)) -gt 0) {
                $dst.Write($buf, 0, $n)
                $done += $n
                if ($total -gt 0) {
                    $pct = [int](($done * 100) / $total)
                    $mb = "{0:N1} / {1:N1} MB" -f ($done / 1MB), ($total / 1MB)
                    Write-Progress -Activity ("下载：" + $label) -PercentComplete $pct -Status ("$mb  ($pct%)")
                } else {
                    Write-Progress -Activity ("下载：" + $label) -Status ("已下载 {0:N1} MB" -f ($done / 1MB))
                }
            }
            return
        } catch {
            if ($attempt -ge 2) { throw }
            Write-Host "  下载 $label 失败，重试 $attempt/2 ..." -ForegroundColor Yellow
        } finally {
            if ($dst) { try { $dst.Close() } catch { } }
            if ($src) { try { $src.Close() } catch { } }
            if ($resp) { try { $resp.Close() } catch { } }
            Write-Progress -Activity ("下载：" + $label) -Completed
        }
    }
}

# 测速：下载前 512KB，返回字节/秒；失败返回 0（样本小、超时短，慢源不会拖太久）
function Test-Speed([string]$url) {
    try {
        $req = [System.Net.HttpWebRequest]::Create($url)
        $req.Timeout = 5000
        $req.ReadWriteTimeout = 5000
        $req.AddRange(0, 524287)
        $sw = [System.Diagnostics.Stopwatch]::StartNew()
        $resp = $req.GetResponse()
        $src = $resp.GetResponseStream()
        $buf = New-Object byte[] 65536
        $n = 0
        while (($r = $src.Read($buf, 0, $buf.Length)) -gt 0) { $n += $r }
        $sw.Stop()
        $src.Close(); $resp.Close()
        if ($sw.Elapsed.TotalSeconds -le 0) { return 0 }
        return [int64]($n / $sw.Elapsed.TotalSeconds)
    } catch {
        return 0
    }
}

# 总进度：阶段计数器（整个安装共 7 个阶段）
$script:StageTotal = 7
$script:StageNow = 0
function Next-Stage([string]$name) {
    $script:StageNow++
    Write-Host ""
    Write-Host ("[{0}/{1}] {2}" -f $script:StageNow, $script:StageTotal, $name) -ForegroundColor Green
}

# 下载 zip 并解压（带百分比进度）；返回 $null 表示失败
function Download-ExtractZip($url, $destDir, [string]$label = "") {
    $zip = Join-Path $ToolsDir ([System.IO.Path]::GetFileName($url))
    Download-File $url $zip $label
    Expand-Archive -Path $zip -DestinationPath $destDir -Force
    Remove-Item $zip -Force
}

# 在解压目录里找到某个 exe 所在目录，把其内容复制到目标目录（打平版本号子目录）
function Locate-And-Copy($srcRoot, $exeName, $destDir) {
    $found = Get-ChildItem $srcRoot -Recurse -Filter $exeName | Select-Object -First 1
    if (-not $found) { return $false }
    $srcDir = Split-Path $found.FullName -Parent
    New-Item -ItemType Directory -Force -Path $destDir | Out-Null
    Copy-Item (Join-Path $srcDir "*") $destDir -Recurse -Force
    return $true
}

# ---- 0.4 依赖包本地安装（普通用户路径：GitHub 下载的依赖包，校验后本地解压，全程不联网不碰镜像） ----
# 安全约定：用户明确放了依赖包却安装失败 → 直接停止并提示重新下载，绝不自动回退联网。
$DepsZip = Join-Path $Root "EchoLearn-deps-win64.zip"
$depsLocal = $false
if (Test-Path $DepsZip) {
    Write-Host "[依赖包] 检测到 EchoLearn-deps-win64.zip，校验并本地安装（不联网）..." -ForegroundColor Green
    try {
        # 1) SHA-256 完整性校验（.sha256 文件与 ZIP 同目录；缺失则拒绝安装，保证离线安装完整性）
        $shaFile = "$DepsZip.sha256"
        if (Test-Path $shaFile) {
            $want = (Get-Content $shaFile -Raw).Split(' ')[0].Trim().ToLower()
            $got = (Get-FileHash -Algorithm SHA256 $DepsZip).Hash.ToLower()
            if ($want -ne $got) {
                throw "SHA-256 不匹配（期望 $want，实际 $got）"
            }
            Write-Host "[依赖包] SHA-256 校验通过" -ForegroundColor Green
        } else {
            throw "缺少 .sha256 校验文件。请从 Releases 一并下载同名校验文件；如需跳过校验，请改用在线安装（删除依赖包后运行一键安装）"
        }
        # 2) 解压到项目内临时 staging（失败可整体清理重试，不污染项目）
        $depStaging = Join-Path $Root ".deps-extract-tmp"
        if (Test-Path $depStaging) { Remove-Item $depStaging -Recurse -Force -ErrorAction SilentlyContinue }
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [System.IO.Compression.ZipFile]::ExtractToDirectory($DepsZip, $depStaging)
        # 3) 关键文件逐项校验（工具二进制 + AI 模型）
        $miss = @()
        foreach ($r in @(
            "tools\python\python.exe",
            "tools\node\node.exe",
            "tools\node\npm.cmd",
            "tools\ffmpeg\bin\ffmpeg.exe",
            "tools\ffmpeg\bin\ffprobe.exe",
            "apps\desktop\node_modules\electron\dist\electron.exe",
            "deps-info.txt"
        )) {
            if (-not (Test-Path (Join-Path $depStaging $r) -PathType Leaf)) { $miss += $r }
        }
        if (-not (Get-ChildItem (Join-Path $depStaging "data\models\whisper") -Recurse -File -Filter "model.bin" -ErrorAction SilentlyContinue | Select-Object -First 1)) { $miss += "data\models\whisper\model.bin" }
        if (-not (Test-Path (Join-Path $depStaging "data\models\paddle\official_models\PP-OCRv5_mobile_det\inference.pdiparams") -PathType Leaf)) { $miss += "PP-OCRv5_mobile_det\inference.pdiparams" }
        if (-not (Test-Path (Join-Path $depStaging "data\models\paddle\official_models\PP-OCRv5_mobile_rec\inference.pdiparams") -PathType Leaf)) { $miss += "PP-OCRv5_mobile_rec\inference.pdiparams" }
        if ($miss.Count -gt 0) { throw "依赖包内容不完整，缺少: $($miss -join ', ')" }
        # 4) 合并到项目根（robocopy /E /XJ；合并失败下次运行可安全重试）
        robocopy $depStaging $Root /E /XJ /NFL /NDL /NJH /NJS /NP | Out-Null
        if ($LASTEXITCODE -ge 8) { throw "合并失败（robocopy 退出码 $LASTEXITCODE）" }
        Remove-Item $depStaging -Recurse -Force -ErrorAction SilentlyContinue
        $depsLocal = $true
        Write-Host "[依赖包] 安装完成（便携环境 + 前端依赖 + AI 模型）" -ForegroundColor Green
        if (Test-Path (Join-Path $Root "deps-info.txt")) {
            Get-Content (Join-Path $Root "deps-info.txt") -TotalCount 4 | ForEach-Object { Write-Host "  $_" }
        }
    } catch {
        Write-Host ""
        Write-Host "!! 依赖包安装失败：$($_.Exception.Message)" -ForegroundColor Red
        Write-Host "   依赖包可能损坏或不完整，请重新从 GitHub Releases 下载。"
        Write-Host "   为保护离线安装，不会自动回退联网下载。" -ForegroundColor Red
        if (Test-Path (Join-Path $Root ".deps-extract-tmp")) { Remove-Item (Join-Path $Root ".deps-extract-tmp") -Recurse -Force -ErrorAction SilentlyContinue }
        exit 1
    }
}

# ---- 0.5 准备便携工具目录 ----
New-Item -ItemType Directory -Force -Path $ToolsDir | Out-Null

# 清零上次中断的残留（临时目录与未完成的下载；已装好的 tools 保留，不重复下载）
foreach ($td in @("ffmpeg_tmp", "node_tmp", "uv_tmp", "pyembed_tmp")) {
    $p = Join-Path $ToolsDir $td
    if (Test-Path $p) { Remove-Item $p -Recurse -Force -ErrorAction SilentlyContinue }
}
$depStaging = Join-Path $Root ".deps-extract-tmp"
if (Test-Path $depStaging) { Remove-Item $depStaging -Recurse -Force -ErrorAction SilentlyContinue }
Get-ChildItem $ToolsDir -File -ErrorAction SilentlyContinue |
    Where-Object { $_.Extension -in @('.zip', '.tgz', '.whl') } |
    Remove-Item -Force -ErrorAction SilentlyContinue

# ---- 0.6 ffmpeg（便携，tools\ffmpeg\bin；打包发布必须自带，系统 ffmpeg 不算数） ----
Next-Stage "准备 ffmpeg"
$FfmpegBin = Join-Path $ToolsDir "ffmpeg\bin"
if (-not (Test-Path (Join-Path $FfmpegBin "ffmpeg.exe"))) {
    # 0) 优先用本机 winget 已装的版本直接本地复制（免下载，秒级）
    $wf = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages" -Recurse -Filter "ffmpeg.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
    $wp = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages" -Recurse -Filter "ffprobe.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($wf -and $wp -and ((Split-Path $wf.FullName -Parent) -eq (Split-Path $wp.FullName -Parent))) {
        $wbin = Split-Path $wf.FullName -Parent
        New-Item -ItemType Directory -Force -Path $FfmpegBin | Out-Null
        Copy-Item (Join-Path $wbin "*") $FfmpegBin -Recurse -Force
        $wlic = Get-ChildItem (Split-Path $wbin -Parent) -File -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -match '^(LICENSE|COPYING|NOTICE)' } |
            Select-Object -First 1
        if ($wlic) { Copy-Item $wlic.FullName (Join-Path $ToolsDir "ffmpeg\$($wlic.Name)") -Force }
        Write-Host "[ffmpeg] 已从本机 winget 复制到 tools\ffmpeg（含 ffprobe）" -ForegroundColor Green
    }
    if ((-not (Test-Path (Join-Path $FfmpegBin "ffmpeg.exe"))) -and $useMirror) {
        # 1) 镜像源专属：npmmirror 阿里 CDN 快线（实测 14-21MB/s）：
        #    ffmpeg 6.1.1（gyan 官方 essentials 构建，二进制镜像直下）+ ffprobe（gyan 2023，npm 包）+ LICENSE
        Write-Host "[ffmpeg] 从 npmmirror（阿里 CDN）下载 gyan 构建 ..." -ForegroundColor Yellow
        $tmp = Join-Path $ToolsDir "ffmpeg_tmp"
        if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue }
        New-Item -ItemType Directory -Force -Path $tmp | Out-Null
        try {
            New-Item -ItemType Directory -Force -Path $FfmpegBin | Out-Null
            Download-File "https://registry.npmmirror.com/-/binary/ffmpeg-static/b6.1.1/ffmpeg-win32-x64" (Join-Path $FfmpegBin "ffmpeg.exe") "ffmpeg"
            Download-File "https://registry.npmmirror.com/-/binary/ffmpeg-static/b6.1.1/win32-x64.LICENSE" (Join-Path $ToolsDir "ffmpeg\LICENSE.txt") "ffmpeg 许可证"
            $t2 = Join-Path $tmp "ffprobe.tgz"
            Download-File "https://registry.npmmirror.com/@ffprobe-installer/win32-x64/-/win32-x64-5.1.0.tgz" $t2 "ffprobe"
            $tar = Join-Path $env:WINDIR "System32\tar.exe"
            & $tar -xzf $t2 -C $tmp
            if (Locate-And-Copy $tmp "ffprobe.exe" $FfmpegBin) {
                Write-Host "[ffmpeg] 已装到 tools\ffmpeg\bin（ffmpeg 6.1.1 + ffprobe + LICENSE）" -ForegroundColor Green
            } else {
                Write-Host "  该源解压后缺少 ffprobe.exe，试下一个 ..." -ForegroundColor Yellow
            }
        } catch {
            Write-Host "  该源失败，试下一个 ..." -ForegroundColor Yellow
        }
        Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
    if (-not ((Test-Path (Join-Path $FfmpegBin "ffmpeg.exe")) -and (Test-Path (Join-Path $FfmpegBin "ffprobe.exe")))) {
        Write-Host "[ffmpeg] 回退 zip 下载源 ..." -ForegroundColor Yellow
        $tmp = Join-Path $ToolsDir "ffmpeg_tmp"
        if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue }
        if ($useMirror) {
            # 镜像源：BtbN 直连 → gyan → 国内加速镜像（实测速度排序）
            $ffmpegUrls = @(
                "https://github.com/BtbN/FFmpeg-Builds/releases/latest/download/ffmpeg-master-latest-win64-gpl.zip",
                "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
                "https://gh-proxy.com/https://github.com/BtbN/FFmpeg-Builds/releases/latest/download/ffmpeg-master-latest-win64-gpl.zip",
                "https://ghfast.top/https://github.com/BtbN/FFmpeg-Builds/releases/latest/download/ffmpeg-master-latest-win64-gpl.zip"
            )
        } else {
            # 官方源：只走官方发布（gyan.dev → BtbN GitHub）
            $ffmpegUrls = @(
                "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
                "https://github.com/BtbN/FFmpeg-Builds/releases/latest/download/ffmpeg-master-latest-win64-gpl.zip"
            )
        }
        $ffmpegOk = $false
        foreach ($u in $ffmpegUrls) {
            try {
                Write-Host "  尝试: $u"
                Download-ExtractZip $u $tmp
                if (Locate-And-Copy $tmp "ffmpeg.exe" $FfmpegBin) {
                    Write-Host "[ffmpeg] 已装到 tools\ffmpeg\bin" -ForegroundColor Green
                    # 归档里的许可证在构建根目录（与 bin 平级），一并复制（打包分发需要）
                    $ffLic = Get-ChildItem $tmp -Recurse -File -ErrorAction SilentlyContinue |
                        Where-Object { $_.Name -match '^(LICENSE|COPYING|NOTICE)' } |
                        Select-Object -First 1
                    if ($ffLic) {
                        Copy-Item $ffLic.FullName (Join-Path $ToolsDir "ffmpeg\LICENSE.txt") -Force
                        Write-Host "[ffmpeg] 已附带许可证到 tools\ffmpeg\LICENSE.txt" -ForegroundColor Green
                    }
                    $ffmpegOk = $true
                    break
                }
                Write-Host "  该源解压后无 ffmpeg.exe，试下一个 ..." -ForegroundColor Yellow
            } catch {
                Write-Host "  该源失败，试下一个 ..." -ForegroundColor Yellow
            }
        }
        if (-not $ffmpegOk) {
            Write-Host "[ffmpeg] 自动下载失败。请手动下载：" -ForegroundColor Yellow
            Write-Host "  https://www.gyan.dev/ffmpeg/builds/ 或 https://github.com/BtbN/FFmpeg-Builds/releases" -ForegroundColor Yellow
            Write-Host "  解压后把 ffmpeg.exe 和 ffprobe.exe 复制到 tools\ffmpeg\bin" -ForegroundColor Yellow
        }
        Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
    # 许可证兜底：tools\ffmpeg 下无任何 LICENSE 时，单独取 GPLv3 文本（gyan/BtbN 均为 GPL 构建）
    $anyLic = Get-ChildItem (Join-Path $ToolsDir "ffmpeg") -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match '^(LICENSE|COPYING|NOTICE)' } |
        Select-Object -First 1
    if ((Test-Path (Join-Path $FfmpegBin "ffmpeg.exe")) -and -not $anyLic) {
        $licUrls = if ($useMirror) {
            @("https://www.gnu.org/licenses/gpl-3.0.txt", "https://ghfast.top/https://www.gnu.org/licenses/gpl-3.0.txt")
        } else {
            @("https://www.gnu.org/licenses/gpl-3.0.txt")
        }
        foreach ($u in $licUrls) {
            try {
                Invoke-WebRequest -Uri $u -OutFile (Join-Path $ToolsDir "ffmpeg\LICENSE.txt") -UseBasicParsing -TimeoutSec 60
                Write-Host "[ffmpeg] 已单独下载许可证到 tools\ffmpeg\LICENSE.txt" -ForegroundColor Green
                break
            } catch {
                Write-Host "  许可证下载源失败，试下一个 ..." -ForegroundColor Yellow
            }
        }
    }
}

# ---- 0.7 Node（便携，tools\node；要求 20+；打包发布必须自带，系统 node 不算数） ----
Next-Stage "准备 Node.js"
$NodeDir = Join-Path $ToolsDir "node"
function Test-NodeOk([string]$nodeCmd) {
    try {
        $v = (& $nodeCmd -v 2>&1 | Out-String).Trim()
        return [int]($v.TrimStart('v').Split('.')[0]) -ge 20
    } catch { return $false }
}
$nodeOk = $false
$localNode = Join-Path $NodeDir "node.exe"
if (Test-Path $localNode) { $nodeOk = Test-NodeOk $localNode }
if ($nodeOk) {
    Write-Host "[node] 便携版已有且版本满足 20+，跳过下载" -ForegroundColor Green
} else {
    Write-Host "[node] 下载便携版到 tools\node ..." -ForegroundColor Yellow
    $nodeVer = "22.12.0"
    $nodeUrl = if ($useMirror) {
        "https://npmmirror.com/mirrors/node/v$nodeVer/node-v$nodeVer-win-x64.zip"
    } else {
        "https://nodejs.org/dist/v$nodeVer/node-v$nodeVer-win-x64.zip"
    }
    try {
        $tmp = Join-Path $ToolsDir "node_tmp"
        if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue }
        Download-ExtractZip $nodeUrl $tmp
        if (Locate-And-Copy $tmp "node.exe" $NodeDir) {
            Write-Host "[node] 已装到 tools\node" -ForegroundColor Green
        } else {
            Write-Host "[node] 解压后未找到 node.exe" -ForegroundColor Yellow
        }
        Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
    } catch {
        Write-Host "[node] 自动下载失败：$($_.Exception.Message)" -ForegroundColor Yellow
        Write-Host "  请手动安装 Node.js 20+：https://nodejs.org" -ForegroundColor Yellow
    }
}

# 若本地便携 node 存在，提前把它放到 PATH 最前（后续 npm/构建用本地的）
if (Test-Path (Join-Path $NodeDir "npm.cmd")) {
    $env:PATH = "$NodeDir;$env:PATH"
}

# ---- 0.8 准备便携 Python 3.11（tools\python，不走 venv，随项目搬动不失效） ----
Next-Stage "准备 Python 3.11"
$Py = ""
$verLine = ""

# 实测某路径的 python.exe 是否真是 3.11；是则返回版本号，否则返回空
function Test-Py311([string]$cmd) {
    if (-not (Test-Path $cmd)) { return "" }
    $v = (& $cmd --version 2>&1 | Out-String).Trim()
    if ($v -match '^Python 3\.11\.\d+') { return $v }
    return ""
}

# 找已有便携 Python（tools\python，递归定位，兼容 uv 的版本子目录）
$localPy = Get-ChildItem (Join-Path $ToolsDir "python") -Recurse -Filter "python.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
if ($localPy) {
    $v = Test-Py311 $localPy.FullName
    if ($v) { $Py = $localPy.FullName; $verLine = $v }
}

# 没有就装：嵌入式 3.11（镜像源走华为云快线；官方源走 python.org）；失败回退 uv
if (-not $Py) {
    $embedOk = $false
    $embedUrls = if ($useMirror) {
        @(
            "https://mirrors.huaweicloud.com/python/3.11.9/python-3.11.9-embed-amd64.zip",
            "https://www.python.org/ftp/python/3.11.9/python-3.11.9-embed-amd64.zip"
        )
    } else {
        @("https://www.python.org/ftp/python/3.11.9/python-3.11.9-embed-amd64.zip")
    }
    Write-Host "[python] 测速并下载嵌入式 3.11 ..." -ForegroundColor Yellow
    try {
        $zip = Join-Path $ToolsDir "python-embed.zip"
        # 先测速各源，选最快的下载（失败再按顺序回退）
        $bestUrl = $null; $bestSpeed = [int64]0
        foreach ($embedUrl in $embedUrls) {
            $s = Test-Speed $embedUrl
            $kb = if ($s -gt 0) { [math]::Round($s / 1KB) } else { 0 }
            Write-Host ("  测速 {0} KB/s : {1}" -f $kb, $embedUrl)
            if ($s -gt $bestSpeed) { $bestSpeed = $s; $bestUrl = $embedUrl }
        }
        if (-not $bestUrl) { throw "所有 Python 源均不可达" }
        Write-Host ("  选择最快源（{0} KB/s）..." -f [math]::Round($bestSpeed / 1KB))
        $ordered = @($bestUrl) + @($embedUrls | Where-Object { $_ -ne $bestUrl })
        $dlOk = $false
        foreach ($embedUrl in $ordered) {
            try {
                Download-File $embedUrl $zip "Python 3.11"
                $dlOk = $true
                break
            } catch {
                Write-Host "  该源失败，试下一个 ..." -ForegroundColor Yellow
            }
        }
        if (-not $dlOk) { throw "嵌入式 Python 下载失败（所有源均不可用）" }
        Expand-Archive -Path $zip -DestinationPath (Join-Path $ToolsDir "python") -Force
        Remove-Item $zip -Force
        # 启用 site（pip 装进 site-packages 的包才能被 import）
        $pth = Join-Path $ToolsDir "python\python311._pth"
        if (Test-Path $pth) {
            $c = [IO.File]::ReadAllText($pth) -replace '#import site', 'import site'
            [IO.File]::WriteAllText($pth, $c)
        }
        # 补齐 VC 运行库（paddle 等编译包需要；嵌入式包只带 vcruntime140）
        foreach ($dll in @("msvcp140.dll", "msvcp140_1.dll", "concrt140.dll")) {
            $src = Join-Path $env:WINDIR "System32\$dll"
            if ((Test-Path $src) -and -not (Test-Path (Join-Path $ToolsDir "python\$dll"))) {
                Copy-Item $src (Join-Path $ToolsDir "python\$dll") -Force
            }
        }
        # 引导 pip：优先用仓库内置的 pip wheel（离线、秒级、零网络）；失败再回退在线引导
        $pyExe = Join-Path $ToolsDir "python\python.exe"
        $gpOk = $false
        $vendoredPip = Join-Path $PSScriptRoot "vendor\pip-26.3.1-py3-none-any.whl"
        if (Test-Path $vendoredPip) {
            try {
                Write-Host "  用内置 pip wheel 离线安装 ..." -ForegroundColor Green
                $spDir = Join-Path $ToolsDir "python\Lib\site-packages"
                New-Item -ItemType Directory -Force -Path $spDir | Out-Null
                $whlZip = Join-Path $ToolsDir "pip-wheel.zip"
                Copy-Item $vendoredPip $whlZip -Force
                Expand-Archive -Path $whlZip -DestinationPath $spDir -Force
                Remove-Item $whlZip -Force
                & $pyExe -m pip --version 2>&1 | Out-Null
                if ($LASTEXITCODE -eq 0) { $gpOk = $true }
            } catch { }
        }
        if (-not $gpOk) {
            Write-Host "  内置 pip 不可用，回退在线引导 ..." -ForegroundColor Yellow
            $getpip = Join-Path $ToolsDir "get-pip.py"
            $getpipUrls = if ($useMirror) {
                @("https://mirrors.aliyun.com/pypi/get-pip.py", "https://bootstrap.pypa.io/get-pip.py")
            } else {
                @("https://bootstrap.pypa.io/get-pip.py")
            }
            $pipIndices = if ($useMirror) {
                @("https://mirrors.aliyun.com/pypi/simple/", "https://pypi.org/simple")
            } else {
                @("https://pypi.org/simple")
            }
            foreach ($u in $getpipUrls) {
                try {
                    Download-File $u $getpip "pip 引导脚本"
                    foreach ($idx in $pipIndices) {
                        & $pyExe $getpip -i $idx 2>&1 | Out-Null
                        if ($LASTEXITCODE -eq 0) { $gpOk = $true; break }
                    }
                    if ($gpOk) { break }
                } catch { }
            }
        }
        if ($useMirror -and -not $gpOk) {
            try {
                $idx = (Invoke-WebRequest -Uri "https://mirrors.aliyun.com/pypi/simple/pip/" -UseBasicParsing -TimeoutSec 60).Content
                $m = [regex]::Match($idx, 'href="([^"]*pip-[0-9.]+-py3-none-any\.whl)#')
                if ($m.Success) {
                    $wurl = $m.Groups[1].Value
                    if (-not $wurl.StartsWith('http')) { $wurl = "https://mirrors.aliyun.com" + $wurl }
                    $whl = Join-Path $ToolsDir "pip.whl"
                    Download-File $wurl $whl "pip wheel"
                    # Expand-Archive 只认 .zip 扩展名，先改名
                    Copy-Item $whl "$whl.zip" -Force
                    Expand-Archive -Path "$whl.zip" -DestinationPath (Join-Path $ToolsDir "python\Lib\site-packages") -Force
                    Remove-Item $whl, "$whl.zip" -Force
                    $gpOk = $true
                }
            } catch { }
        }
        if ($gpOk) {
            $v = Test-Py311 $pyExe
            if ($v) { $Py = $pyExe; $verLine = $v; $embedOk = $true }
        } else {
            Write-Host "[python] pip 引导失败，回退 uv 方案 ..." -ForegroundColor Yellow
        }
    } catch {
        Write-Host "[python] 嵌入式安装失败：$($_.Exception.Message)，回退 uv 方案 ..." -ForegroundColor Yellow
    }

    # 回退方案：uv 便携安装（GitHub，速度慢但通用）
    if (-not $embedOk) {
        Write-Host "[python] 用 uv 下载便携版 3.11 到 tools\python ..." -ForegroundColor Yellow
        $tmp = Join-Path $ToolsDir "uv_tmp"
        if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue }
        $uvUrls = if ($useMirror) {
            @(
                "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip",
                "https://ghfast.top/https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip"
            )
        } else {
            @("https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip")
        }
        $uvExe = $null
        foreach ($u in $uvUrls) {
            try {
                Write-Host "  尝试: $u"
                Download-ExtractZip $u $tmp
                $uvExe = Get-ChildItem $tmp -Recurse -Filter "uv.exe" | Select-Object -First 1
                if ($uvExe) { break }
            } catch {
                Write-Host "  该源失败，试下一个 ..." -ForegroundColor Yellow
            }
        }
        if ($uvExe) {
            try {
                & $uvExe.FullName python install 3.11 --install-dir (Join-Path $ToolsDir "python") --no-bin --no-registry
                $localPy = Get-ChildItem (Join-Path $ToolsDir "python") -Recurse -Filter "python.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
                if ($localPy) {
                    $v = Test-Py311 $localPy.FullName
                    if ($v) { $Py = $localPy.FullName; $verLine = $v }
                }
            } catch {
                Write-Host "[python] uv 安装 Python 失败：$($_.Exception.Message)" -ForegroundColor Yellow
            }
        } else {
            Write-Host "[python] 自动下载 uv 失败，请手动安装 Python 3.11：https://www.python.org/downloads/" -ForegroundColor Yellow
        }
        Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
}
if (-not $Py) {
    Write-Host "错误：未能准备便携 Python 3.11。" -ForegroundColor Red; exit 1
}
Write-Host "使用 Python: $Py ($verLine)"

# ---- 1. 安装后端依赖（装进便携 Python，不走 venv；依赖包解压安装时跳过） ----
Next-Stage "安装后端依赖（pip）"
$ServerDir = Join-Path $Root "apps\server"
if (-not $depsLocal) {
    Write-Host "安装后端依赖（PaddleOCR 等约 1GB，每个包都会显示下载进度条）..."
    if ($useMirror) {
        $PipIndex = if ($env:PIP_INDEX_URL) { $env:PIP_INDEX_URL } else { "https://mirrors.aliyun.com/pypi/simple/" }
        & $Py -m pip install --break-system-packages --progress-bar on -i $PipIndex -r (Join-Path $ServerDir "requirements.txt")
        if ($LASTEXITCODE -ne 0) {
            Write-Host "镜像源安装失败，回退官方 PyPI 重试 ..." -ForegroundColor Yellow
            & $Py -m pip install --break-system-packages --progress-bar on -i https://pypi.org/simple -r (Join-Path $ServerDir "requirements.txt")
            if ($LASTEXITCODE -ne 0) { Write-Host "后端依赖安装失败" -ForegroundColor Red; exit 1 }
        }
    } else {
        & $Py -m pip install --break-system-packages --progress-bar on -i https://pypi.org/simple -r (Join-Path $ServerDir "requirements.txt")
        if ($LASTEXITCODE -ne 0) { Write-Host "后端依赖安装失败" -ForegroundColor Red; exit 1 }
    }
} else {
    Write-Host "后端依赖已随依赖包安装，跳过" -ForegroundColor Green
}

# ---- 1.5 预下载 AI 模型（在线模式；依赖包模式已内置模型） ----
Next-Stage "预下载 AI 模型（Whisper + OCR）"
if (-not $depsLocal) {
    & $Py (Join-Path $PSScriptRoot "prefetch_models.py") $Root
    if ($LASTEXITCODE -ne 0) {
        Write-Host "模型预下载失败（不影响安装，首次使用时自动补下）" -ForegroundColor Yellow
    }
} else {
    Write-Host "AI 模型已随依赖包安装，跳过" -ForegroundColor Green
}

# ---- 2. 数据库迁移 ----
Next-Stage "数据库迁移"
Write-Host "执行数据库迁移（alembic upgrade head）..."
Push-Location $ServerDir
& $Py -m alembic upgrade head
Pop-Location

# ---- 3. 安装前端依赖（镜像源走 npmmirror；官方源走 npm 官方注册表；依赖包解压安装时跳过） ----
Next-Stage "安装前端依赖（npm）"
$DesktopDir = Join-Path $Root "apps\desktop"
if (-not $depsLocal) {
    Write-Host "安装前端依赖 ..."
    Push-Location $DesktopDir
    if ($useMirror) {
        $env:ELECTRON_MIRROR = "https://npmmirror.com/mirrors/electron/"
        npm install --registry=https://registry.npmmirror.com
    } else {
        npm install --registry=https://registry.npmjs.org
    }
    Pop-Location
} else {
    Write-Host "前端依赖已随依赖包安装，跳过" -ForegroundColor Green
}

Write-Host "`n===== 安装完成 =====" -ForegroundColor Green
Write-Host "启动：双击项目根目录「EchoLearn.bat」"
Write-Host "  （首次启动会自动构建一次前端；之后直接开窗口）"
