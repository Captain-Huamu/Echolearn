#!/usr/bin/env bash
# EchoLearn 环境检查脚本（macOS / Linux / Windows Git Bash）
# 逐项检查开发所需工具，输出 [OK] / [缺失] / [警告]，不阻塞退出（末尾汇总非零退出码）。

cd "$(dirname "$0")/.." || exit 1
ROOT="$(pwd)"

PASS=0; FAIL=0; WARN=0

ok()   { echo "[OK]   $1"; PASS=$((PASS+1)); }
fail() { echo "[缺失] $1"; FAIL=$((FAIL+1)); }
warn() { echo "[警告] $1"; WARN=$((WARN+1)); }

echo "===== EchoLearn 环境检查 ====="
echo "项目根目录: $ROOT"
echo

# 1. Node.js（要求 20+）
if command -v node >/dev/null 2>&1; then
  NODE_VER=$(node -v | sed 's/v//' | cut -d. -f1)
  if [ "$NODE_VER" -ge 20 ]; then ok "Node.js $(node -v)"; else fail "Node.js $(node -v) 版本过低，需要 20+"; fi
else
  fail "Node.js 未安装（winget install OpenJS.NodeJS.LTS）"
fi

# 2. npm
if command -v npm >/dev/null 2>&1; then ok "npm $(npm -v)"; else fail "npm 未安装（随 Node.js 一起安装）"; fi

# 3. Python 3.11：优先虚拟环境，其次系统 python
SERVER_VENV="$ROOT/apps/server/.venv"
if [ -f "$SERVER_VENV/Scripts/python.exe" ]; then
  PY="$SERVER_VENV/Scripts/python.exe"
elif [ -f "$SERVER_VENV/bin/python" ]; then
  PY="$SERVER_VENV/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PY="python3"
elif command -v python >/dev/null 2>&1; then
  PY="python"
else
  PY=""
fi
if [ -n "$PY" ]; then
  PYVER=$("$PY" --version 2>&1)
  PY_MM=$(echo "$PYVER" | sed -E 's/.*Python ([0-9]+\.[0-9]+).*/\1/')
  case "$PY_MM" in
    3.11) ok "Python: $PYVER（$PY）" ;;
    3.12|3.13) warn "Python: $PYVER（$PY）——建议 3.11（3.12/3.13 可能兼容）" ;;
    *) warn "Python: $PYVER（$PY）——要求 3.11（当前 $PY_MM 未验证，可能有兼容问题）" ;;
  esac
else
  fail "Python 未找到（请先运行 scripts/setup 创建虚拟环境）"
fi

# 4. ffmpeg（PATH 优先，其次 winget 安装目录；阶段 2 起必需）
FFBIN=""
if command -v ffmpeg >/dev/null 2>&1; then
  FFBIN="PATH"
  ok "ffmpeg $(ffmpeg -version 2>&1 | head -1 | awk '{print $3}')"
else
  # winget 安装目录兜底（与后端 app/core/ffmpeg.py 探测逻辑一致）
  WINGET_BIN=$(ls -d "$LOCALAPPDATA/Microsoft/WinGet/Packages/Gyan.FFmpeg"*/ffmpeg-*/bin 2>/dev/null | sort -r | head -1)
  if [ -n "$WINGET_BIN" ] && [ -f "$WINGET_BIN/ffmpeg.exe" ]; then
    FFBIN="$WINGET_BIN"
    ok "ffmpeg $("$WINGET_BIN/ffmpeg.exe" -version 2>&1 | head -1 | awk '{print $3}')（winget 目录，当前会话 PATH 未生效）"
  else
    warn "ffmpeg 未找到（阶段 2 需要：winget install Gyan.FFmpeg）"
  fi
fi

# 5. git
if command -v git >/dev/null 2>&1; then ok "git $(git --version | awk '{print $3}')"; else fail "git 未安装"; fi

# 6. NVIDIA GPU（可选；无则 Whisper 使用 CPU 模式 + small 模型）
if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi >/dev/null 2>&1; then
  GPU_NAME=$(nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null | head -1)
  ok "NVIDIA GPU: $GPU_NAME（Whisper 可使用 CUDA）"
else
  warn "未检测到 NVIDIA 显卡：Whisper 将使用 CPU 模式 + small 模型（默认配置已适配）"
fi

echo
echo "===== 汇总: $PASS 项正常, $WARN 项警告, $FAIL 项缺失 ====="
[ "$FAIL" -eq 0 ] || exit 1
