#!/usr/bin/env bash
# SH-05 一键部署脚本（Ubuntu / Debian）
# 用法：在服务器上进入本目录后执行  bash deploy.sh
set -euo pipefail

cd "$(dirname "$0")"
APP_CTN="sh05-app"

echo "[0/5] 环境体检"
if [ ! -f .env ]; then
  cp .env.example .env
  echo "      没找到 .env，已从 .env.example 复制一份。"
  echo "      请先编辑 .env 填入 DATABASE_URL / ARK_API_KEY / SMTP_*，再重新运行 bash deploy.sh"
  exit 1
fi
if ! grep -q '^DATABASE_URL=postgresql' .env; then
  echo "      警告：.env 里 DATABASE_URL 看着不像 Neon 连接串，应用会退回本地文件模式（没有登录、数据不持久）"
fi
if grep -q '^app\.example\.com$' Caddyfile; then
  echo "      警告：Caddyfile 第一行还是占位域名 app.example.com，请先改成你自己的域名"
fi
mem_mb=$(awk '/MemTotal/ {printf "%d", $2/1024}' /proc/meminfo)
echo "      内存 ${mem_mb} MB"
if [ "$mem_mb" -lt 1800 ] && [ "$(swapon --show --noheadings | wc -l)" -eq 0 ]; then
  echo "      提示：内存偏小且没有 swap，建议先加 2G swap，否则多图页面可能被 OOM 杀掉"
fi

echo "[1/5] 检查 Docker"
if ! command -v docker >/dev/null 2>&1; then
  echo "      未安装，开始安装（官方脚本，含 compose 插件）"
  curl -fsSL https://get.docker.com | sh
  systemctl enable --now docker
else
  echo "      已安装：$(docker --version)"
fi
if ! docker compose version >/dev/null 2>&1; then
  echo "      缺少 compose 插件，尝试安装"
  (apt-get update -qq && apt-get install -y -qq docker-compose-plugin) \
    || echo "      插件安装失败，请手动安装 docker-compose-plugin 后重跑"
fi

echo "[2/5] 构建镜像"
docker compose build

echo "[3/5] 启动容器"
docker compose up -d

echo "[4/5] 等待应用健康"
status=""
for i in $(seq 1 40); do
  status=$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$APP_CTN" 2>/dev/null || true)
  if [ "$status" = "healthy" ]; then
    echo "      app 已 healthy（第 $i 次探测）"
    break
  fi
  sleep 6
done
if [ "$status" != "healthy" ]; then
  echo "      健康检查未通过（当前状态：${status:-unknown}），最近日志："
  docker compose logs --tail 80 app || true
  exit 1
fi

echo "[5/5] 自检"
echo -n "      容器内健康检查："
curl -s http://127.0.0.1:7860/_stcore/health || echo "(取不到)"
echo
docker compose ps

cat <<'TIP'

完成。接下来人工确认这几项：
  1) https://你的域名        证书有锁、出现登录框
  2) 用 625493865@qq.com 登录  原来的组合还在（说明 Neon 接上了）
  3) AI 顾问页能出建议        说明 ARK_API_KEY 生效
  4) 注册页能收到验证码        说明 SMTP 生效
  5) 第二天再打开一次          没有 "get this app back up"，休眠问题才算解决

看日志：docker compose logs -f --tail 100 app
改代码后更新：docker compose up -d --build
TIP
