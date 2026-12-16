#!/bin/bash
# EchoLearn 启动脚本（macOS / Linux）。
# 双击本文件，或在终端运行：./EchoLearn.command
# 首次使用请先运行安装：bash scripts/setup.sh（用 brew 装 python@3.11 / node / ffmpeg）

cd "$(dirname "$0")"

# 清除可能的 Electron 环境干扰
unset ELECTRON_RUN_AS_NODE

# 若项目内有便携工具目录（Windows 版带过来的），优先加入 PATH；macOS 通常用 brew 已装好的
if [ -d "tools/node" ]; then export PATH="$PWD/tools/node:$PATH"; fi
if [ -d "tools/ffmpeg/bin" ]; then export PATH="$PWD/tools/ffmpeg/bin:$PATH"; fi

cd apps/desktop

# 首次运行自动构建前端
if [ ! -f "dist/index.html" ]; then
    echo "[首次运行] 构建前端 ..."
    npm run build || { echo "[错误] 构建失败，请先运行 bash scripts/setup.sh 安装依赖"; exit 1; }
fi

echo "启动 EchoLearn ...（关闭窗口即停止）"
./node_modules/.bin/electron .
