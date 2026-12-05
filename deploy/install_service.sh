#!/usr/bin/env bash
# 一键注册 systemd 开机自启（在项目根目录运行）：sudo bash deploy/install_service.sh [项目目录]
# 默认把当前目录作为项目目录；也可先整体拷贝到 /opt/safety-workbench 再执行。
set -euo pipefail

SRC_DIR="${1:-$(cd "$(dirname "$0")/.." && pwd)}"
SERVICE_NAME=safety-workbench
UNIT_SRC="$(dirname "$0")/safety-workbench.service"

if [ "$(id -u)" != "0" ]; then
  echo "请用 sudo 运行：sudo bash deploy/install_service.sh" >&2
  exit 1
fi

# 1) 若不在 /opt 下，则整体拷贝一份（含数据与配置）
TARGET=/opt/$SERVICE_NAME
if [ "$(realpath "$SRC_DIR")" != "$TARGET" ]; then
  echo "[install] 复制项目 $SRC_DIR → $TARGET"
  mkdir -p "$TARGET"
  cp -r "$SRC_DIR"/. "$TARGET"/
fi

PY="$(command -v python3 || true)"
[ -n "$PY" ] || { echo "未找到 python3" >&2; exit 2; }

# 2) 安装依赖（已装则跳过）
echo "[install] 安装依赖 …"
( cd "$TARGET" && "$PY" -m pip install -q -r requirements.txt ) || echo "[install] 依赖安装失败，请手动执行 pip install -r requirements.txt"

# 3) 生成单元文件（写入实际路径）
sed -e "s#/opt/safety-workbench#$TARGET#g" -e "s#/usr/bin/python3#$PY#g" \
    "$UNIT_SRC" > /etc/systemd/system/$SERVICE_NAME.service

# 4) 启动 + 开机自启
systemctl daemon-reload
systemctl enable --now $SERVICE_NAME
sleep 3
systemctl --no-pager --lines=5 status $SERVICE_NAME || true

IP=$(hostname -I 2>/dev/null | awk '{print $1}')
echo
echo "[install] 完成 ✓  服务已常驻并开机自启"
echo "  访问：      http://${IP:-127.0.0.1}:8000"
echo "  查看日志：  journalctl -u $SERVICE_NAME -f"
echo "  停止/重启： sudo systemctl stop|restart $SERVICE_NAME"
