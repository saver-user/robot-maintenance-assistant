#!/usr/bin/env bash
# 一键推送到 GitHub（GitHub App 无建仓权限时的两步方案）
#
# 步骤 1：在浏览器打开 https://github.com/new 创建公开仓库
#        仓库名：robot-maintenance-assistant
#        不要勾选 README / License / .gitignore（本地已有）
# 步骤 2：回到项目目录执行本脚本
#        bash scripts/publish_github.sh
#
# 脚本会：校验密钥零泄露 → 添加 remote → 推送 → 验证远端

set -euo pipefail
cd "$(dirname "$0")/.."

REPO="robot-maintenance-assistant"
REMOTE_URL="https://github.com/saver-user/${REPO}.git"

echo "========== 推送前安全检查 =========="
if git diff --cached --name-only | while read -r f; do
  [ -f "$f" ] && grep -lE 'sk-[a-zA-Z0-9]{20,}|csk_[a-f0-9]{20,}|BEGIN (RSA|OPENSSH|PRIVATE) KEY' "$f" 2>/dev/null
done | grep -q .; then
  echo "ERROR: 检测到疑似密钥，终止推送"
  exit 1
fi
if git ls-files --error-unmatch .env >/dev/null 2>&1; then
  echo "ERROR: .env 被跟踪，终止推送"
  exit 1
fi
echo "安全检查通过：零密钥、.env 未跟踪"

echo ""
echo "========== 配置 remote =========="
if git remote get-url origin >/dev/null 2>&1; then
  git remote set-url origin "$REMOTE_URL"
else
  git remote add origin "$REMOTE_URL"
fi
echo "origin: $REMOTE_URL"

echo ""
echo "========== 推送 =========="
git branch -M main
git push -u origin main

echo ""
echo "========== 验证 =========="
git ls-remote origin HEAD
echo "仓库地址: https://github.com/saver-user/${REPO}"
echo "推送完成"
