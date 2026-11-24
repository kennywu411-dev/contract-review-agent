#!/bin/bash
# 一键演示（回放模式，不需要 API key）：构建前端 → 起服务 → 打开浏览器。Ctrl-C 退出。
# 用法：bash scripts/demo.sh             （make demo 调用它）
#       MODE=live bash scripts/demo.sh     用 .env 里的 key 实时审查（需要先 cra ingest 建索引）
#       CRA_REPLAY_SPEED=1 make demo       按录制时的原速回放（默认 2 倍速）
set -euo pipefail
cd "$(dirname "$0")/.."

PORT=${PORT:-8000}
MODE=${MODE:-replay}

need() { command -v "$1" >/dev/null || { echo "缺少 $1：$2" >&2; exit 1; }; }
need uv "https://docs.astral.sh/uv/ 安装"
need npm "安装 Node.js 20+"

uv sync --quiet
if [ ! -f web/out/index.html ]; then
  echo "▸ 构建前端（首次约 1 分钟）"
  [ -d web/node_modules ] || npm --prefix web ci --no-audit --no-fund
  npm --prefix web run build >/dev/null
fi

if [ "$MODE" = "replay" ]; then
  export CRA_MODE=replay
  export CRA_REPLAY_SPEED=${CRA_REPLAY_SPEED:-2}  # 多 Agent 审查录制时 40–60 秒，默认 2 倍速
fi

uv run cra serve --port "$PORT" &
PID=$!
trap 'kill $PID 2>/dev/null; wait 2>/dev/null' EXIT INT TERM

for _ in $(seq 60); do
  if curl -sf -o /dev/null "http://127.0.0.1:$PORT/api/health"; then
    echo "✓ 已就绪：http://127.0.0.1:$PORT   （Ctrl-C 退出）"
    command -v open >/dev/null && open "http://127.0.0.1:$PORT" || true
    wait
    exit 0
  fi
  sleep 1
done
echo "60 秒内没有就绪，检查上面的输出" >&2
exit 1
