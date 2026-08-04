#!/bin/bash
# CatMonitor 一键安装脚本
# 用法: bash install.sh

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "========================================="
echo "  CatMonitor 安装脚本"
echo "========================================="
echo ""

# ========== 步骤 1: 检查 Python ==========
echo "[1/5] 检查 Python 版本..."
if ! command -v python3 &> /dev/null; then
    echo "❌ 未找到 python3，请先安装 Python 3.8+"
    exit 1
fi

PYTHON_VERSION=$(python3 -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
echo "   Python 版本: $PYTHON_VERSION"

# ========== 步骤 2: 创建虚拟环境 ==========
echo ""
echo "[2/5] 创建虚拟环境..."
if [ -d "venv" ]; then
    echo "   虚拟环境已存在，跳过"
else
    python3 -m venv venv
    echo "   虚拟环境创建完成"
fi

source venv/bin/activate

# ========== 步骤 3: 安装依赖 ==========
echo ""
echo "[3/5] 安装依赖（可能较慢，PyTorch 约 500MB）..."
pip install -q --upgrade pip

# 优先安装 headless OpenCV（服务器环境无 GUI）
pip install -q opencv-python-headless numpy requests python-dotenv

# 安装 ultralytics（会自动拉 PyTorch，很大）
echo "   安装 ultralytics + PyTorch（约 500MB，请耐心等待）..."
pip install -q ultralytics 2>&1 | tail -3

echo "   依赖安装完成"

# ========== 步骤 4: 创建 .env 文件 ==========
echo ""
echo "[4/5] 检查 .env 配置..."
if [ ! -f ".env" ]; then
    if [ -f ".env.example" ]; then
        cp .env.example .env
        echo "   已从 .env.example 创建 .env"
    else
        touch .env
        echo "   已创建空 .env 文件"
    fi
    echo "   ⚠️ 请编辑 .env 文件填写 CAT_RTSP_URL（摄像头地址）"
else
    echo "   .env 已存在"
fi

# ========== 步骤 5: 创建快照目录 ==========
echo ""
echo "[5/5] 创建快照目录..."
mkdir -p snapshots
echo "   快照目录: $SCRIPT_DIR/snapshots"

echo ""
echo "========================================="
echo "  安装完成！"
echo "========================================"
echo ""
echo "下一步:"
echo "  1. 编辑 .env 填写 CAT_RTSP_URL"
echo "  2. 运行: python main.py (测试)"
echo "  3. 或注册 systemd 服务（见 README.md）"
