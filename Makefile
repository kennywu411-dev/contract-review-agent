# 常用命令。make help 查看全部。
.PHONY: help demo live test lint web-build e2e

help:
	@grep -E '^[a-z0-9-]+:.*?## ' $(MAKEFILE_LIST) | awk -F':.*?## ' '{printf "  make %-10s %s\n", $$1, $$2}'

demo: ## 一键演示：回放模式，不需要 API key，自动打开浏览器
	@bash scripts/demo.sh

live: ## 实时模式：用 .env 里的 API key 审查任意合同（需要先 uv run cra ingest）
	@MODE=live bash scripts/demo.sh

test: ## 后端测试 + 前端单元测试
	uv run pytest -q
	npm --prefix web test

lint: ## 后端 ruff + 前端类型检查和 eslint
	uv run ruff check . && uv run ruff format --check .
	cd web && npx tsc --noEmit && npx eslint src

web-build: ## 前端构建（静态导出到 web/out，由 cra serve 托管）
	npm --prefix web run build

e2e: ## 端到端测试：回放模式下把演示流程从头点到尾（Playwright）
	npm --prefix web run e2e
