#!/usr/bin/env bash
# EchoLearn 一键安装脚本（macOS / Linux / Windows Git Bash）
# 检查环境 → 创建 Python 虚拟环境 → 安装后端依赖 → 安装前端依赖。
# 国内网络使用镜像源：pip 清华源、npm npmmirror、Electron ELECTRON_MIRROR。

set -e
cd "$(dirname "$0")/.."
ROOT="$(pwd)"

echo "===== EchoLearn 一键安装 ====="

# 0. 先跑一遍环境检查
bash scripts/check_env.sh || true
echo

# 0.5 自动安装缺失的系统工具（macOS=brew，Debian/Ubuntu=apt；已有则跳过）
auto_install() {
  local cmd="$1" mac_pkg="$2" apt_pkg="$3"
  if command -v "$cmd" >/dev/null 2>&1; then echo "  [$cmd] 已存在，跳过"; return 0; fi
  echo "  [$cmd] 缺失，尝试自动安装 ..."
  if [ "$(uname -s)" = "Darwin" ] && command -v brew >/dev/null 2>&1; then
    brew install "$mac_pkg" >/dev/null 2>&1 && echo "  [$cmd] 已装好" || echo "  [$cmd] 自动安装失败，请手动：brew install $mac_pkg"
  elif [ -f /etc/debian_version ] && command -v apt-get >/dev/null 2>&1; then
    sudo apt-get install -y "$apt_pkg" >/dev/null 2>&1 && echo "  [$cmd] 已装好" || echo "  [$cmd] 自动安装失败，请手动：sudo apt install $apt_pkg"
  else
    echo "  [$cmd] 缺失且无可用包管理器，请手动安装 $mac_pkg（macOS）或 $apt_pkg（Debian/Ubuntu）"
  fi
}
auto_install ffmpeg ffmpeg ffmpeg
auto_install node node nodejs

# Python 3.11：macOS 用 brew python@3.11，Debian/Ubuntu 用 apt python3.11
if ! command -v python3.11 >/dev/null 2>&1; then
  if [ "$(uname -s)" = "Darwin" ] && command -v brew >/dev/null 2>&1; then
    brew install python@3.11 >/dev/null 2>&1 && echo "  [python3.11] 已装好（brew python@3.11）" || echo "  [python3.11] 自动安装失败，请手动：brew install python@3.11"
  elif [ -f /etc/debian_version ] && command -v apt-get >/dev/null 2>&1; then
    sudo apt-get install -y python3.11 >/dev/null 2>&1 && echo "  [python3.11] 已装好" || echo "  [python3.11] 自动安装失败（老发行版可能无 3.11，请用 deadsnakes PPA 或 uv）"
  fi
fi

# 1. 选择 Python 解释器（强制 3.11：PaddleOCR 等依赖在该版本验证通过，3.14 会失败）
PY=""
CANDIDATES=(
  "$HOME/AppData/Roaming/uv/python/cpython-3.11-windows-x86_64-none/python.exe"
  "$(brew --prefix python@3.11 2>/dev/null)/bin/python3.11"
  "python3.11"
  "python3"
  "python"
)
for c in "${CANDIDATES[@]}"; do
  if [ -f "$c" ] || command -v "$c" >/dev/null 2>&1; then
    PY="$c"; break
  fi
done
if [ -z "$PY" ]; then
  echo "错误：未找到 Python 解释器"; exit 1
fi
# 校验主版本为 3.11（避免 3.14 在 Paddle 安装阶段才失败）
if ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info[:2] == (3, 11) else 1)' 2>/dev/null; then
  echo "错误：EchoLearn 需要 Python 3.11（当前 $("$PY" --version 2>&1)）。"
  echo "      请安装 Python 3.11 后重试，或用 uv 安装：uv python install 3.11"
  exit 1
fi
echo "使用 Python: $PY ($("$PY" --version 2>&1))"

# 2. 创建虚拟环境并安装后端依赖
cd "$ROOT/apps/server"
if [ ! -d .venv ]; then
  echo "创建虚拟环境 apps/server/.venv ..."
  "$PY" -m venv .venv
fi
if [ -f .venv/Scripts/python.exe ]; then VENV_PY=".venv/Scripts/python.exe"; else VENV_PY=".venv/bin/python"; fi

echo "安装后端依赖..."
# 索引源可用 PIP_INDEX_URL 覆盖；默认清华镜像，失败自动回退官方 PyPI
PIP_INDEX="${PIP_INDEX_URL:-https://pypi.tuna.tsinghua.edu.cn/simple}"
# PYTHONUTF8 避免 Windows GBK 控制台下 pip 输出乱码报错
if ! PYTHONUTF8=1 PYTHONIOENCODING=utf-8 "$VENV_PY" -m pip install \
  -i "$PIP_INDEX" -r requirements.txt; then
  echo "镜像源安装失败，回退官方 PyPI 重试 ..."
  PYTHONUTF8=1 PYTHONIOENCODING=utf-8 "$VENV_PY" -m pip install -i https://pypi.org/simple -r requirements.txt
fi

# 3. 数据库迁移
echo "执行数据库迁移（alembic upgrade head）..."
PYTHONUTF8=1 "$VENV_PY" -m alembic upgrade head

# 4. 安装前端依赖（npmmirror + Electron 镜像）
cd "$ROOT/apps/desktop"
echo "安装前端依赖（npmmirror 镜像）..."
ELECTRON_MIRROR=https://npmmirror.com/mirrors/electron/ \
  npm install --registry=https://registry.npmmirror.com

echo
echo "===== 安装完成 ====="
echo "启动开发环境："
echo "  cd apps/desktop"
echo "  npm run dev        # 同时启动 Vite + Electron（Electron 会自动拉起后端）"
echo "  npm run dev:web    # 仅浏览器模式（需另开终端 npm run dev:backend）"
