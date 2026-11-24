# 运行追踪（Langfuse，可选）

每次合同审查在 Langfuse 里是一条 `agent` 类型的 trace，下面挂着每个子 Agent，子 Agent 下面是它的每次模型调用（`generation`，带模型名、输入、输出、token 用量和花费）。

默认关闭，不改变任何行为；评测脚本不经过它，评测数字不受影响。代码在 `src/contract_review/tracing.py`。

## 打开

1. 自部署 Langfuse（MIT 许可，官方 docker compose，约需 4 GB 内存）：

   ```bash
   git clone https://github.com/langfuse/langfuse.git && cd langfuse
   docker compose up -d        # 打开 http://localhost:3000 注册、建项目，在项目设置里拿到两把 key
   ```

   也可以用 Langfuse Cloud 的免费额度（`LANGFUSE_HOST` 填 `https://cloud.langfuse.com`）。

2. 安装可选依赖（Langfuse Python SDK，基于 OpenTelemetry）：

   ```bash
   uv sync --extra tracing
   ```

3. 在仓库根目录的 `.env` 或环境变量里填：

   ```
   LANGFUSE_PUBLIC_KEY=pk-lf-...
   LANGFUSE_SECRET_KEY=sk-lf-...
   LANGFUSE_HOST=http://localhost:3000
   ```

   两把 key 都设置了、且装了 `langfuse` 才会打开；只设 key 没装依赖时启动日志里有一条提示，其余照常。

4. 用实时模式启动（`uv run cra serve`）。Langfuse 占了 3000 端口，前端开发服务器（`npm run dev`）要换端口。回放模式（`CRA_MODE=replay`）不调用模型，不产生追踪。

## 能看到什么

一次首轮审查（多 Agent，ADR 012）：

```
review                      agent       输入：合同前 2000 字、字数、追问；输出：结论、意见数、高风险数、转人工数、
│                                       依据校验改为转人工的条数、最坏多花金额、trace_id、总花费、步数
├─ planner                  agent       主审：判断我方立场、分派条款（或反问）
│  └─ llm:planner           generation
├─ pricing                  agent       价款与履约组（带查台账工具）
│  ├─ llm:pricing           generation  第 1 轮：并发发起检索和查表
│  └─ llm:pricing           generation  第 2 轮：提交意见
├─ liability / rights       agent       责任与违约组、权利与争议组，同上
├─ quant                    agent       金额测算：一次强制结构化输出，只抄数字
│  └─ llm:quant             generation
└─ verify                   agent       依据校验：一次调用核对全部意见
   └─ llm:verify            generation
```

- 三个专职组和金额测算是并行的，在 Langfuse 的时间线上能直接看到它们重叠，总耗时约等于最慢那一组。
- 追问轮和"换成乙方视角"走单 Agent，子 Agent 名为 `review`；反问后补充立场的那一轮仍是多 Agent。
- 法规问答是一条 `ask` trace，下面是 `ask`（问答 agent）和 `verify`（逐句校验）。
- 每个 generation 的 `usage` 有输入、输出、缓存读取、缓存写入 token；`cost` 用项目自己的价目表（`llm.PRICING`）算，和 trace 文件、评测报告是同一个口径。

## 为什么在模型接口外包一层

审查代码的模型调用都经过 `llm.create`（Anthropic SDK 或 OpenAI 兼容接口的封装），所以 `RealEngine` 每次审查开一个 trace，把模型包一层 `TracedLLM` 再交给审查代码，审查逻辑一行没改。

三个专职组在线程池里并行，OpenTelemetry 的"当前 span"（contextvar）传不进线程池，所以不靠上下文找父节点：每个 `TracedLLM` 直接持有本次审查的 trace，按这次调用的工具和用户消息判断是哪个子 Agent（主审带 `plan_review` 工具，专职组的用户消息以"【组名】"开头，金额测算是强制工具调用），子 Agent 在第一次调用时创建，调用终止工具时关闭。
