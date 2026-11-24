"use client";

import { Calculator, ChevronDown, FileSearch, Gavel, ListChecks, Scale, ShieldCheck, Wallet, type LucideIcon } from "lucide-react";

import { Shimmer } from "@/components/ai-elements/shimmer";
import { Task, TaskContent, TaskTrigger } from "@/components/ai-elements/task";
import { ToolCallView } from "@/components/trace-steps";
import { fmtMs, fmtUsd, type Step, type VerifiedReview } from "@/lib/api";
import { cn } from "@/lib/utils";

type AgentStep = Step & { agent?: string };

// 多 Agent 审查：规划 Agent 把条款分派给三个审查 Agent，金额测算 Agent 并行抄数字（ADR 012 / 014）
const AGENTS: Record<string, { title: string; icon: LucideIcon }> = {
  planner: { title: "规划：通读合同，把条款分派给审查 Agent", icon: ListChecks },
  pricing: { title: "价款与履约 Agent", icon: Wallet },
  liability: { title: "责任与违约 Agent", icon: Gavel },
  rights: { title: "权利与争议 Agent", icon: Scale },
  quant: { title: "金额测算 Agent：只抄数字，金额由规则代码计算", icon: Calculator },
  main: { title: "审查 Agent", icon: FileSearch },
};
const ORDER = ["planner", "main", "pricing", "liability", "rights", "quant"];

function AgentGroup({ id, steps, running, multi }: { id: string; steps: AgentStep[]; running: boolean; multi: boolean }) {
  // 多 Agent 审查时，不带 agent 字段的是主审：通读合同、分派条款、汇总意见
  const meta = id === "main" && multi ? { title: "主审：通读合同、分派条款、汇总意见", icon: ListChecks } : (AGENTS[id] ?? { title: `${id} Agent`, icon: FileSearch });
  const calls = steps.flatMap((s) => s.tool_calls);
  const ms = steps.reduce((a, s) => a + (s.llm_ms ?? 0), 0);
  const cost = steps.reduce((a, s) => a + (s.cost_usd ?? 0), 0);
  return (
    <Task defaultOpen={false}>
      <TaskTrigger title={meta.title}>
        <div className="group/agent flex w-full cursor-pointer items-center gap-2 text-sm text-muted-foreground transition-colors hover:text-foreground">
          <meta.icon className={cn("size-4 shrink-0", running && "text-primary")} />
          <span className="text-foreground/90">{meta.title}</span>
          <span className="ml-auto shrink-0 font-mono text-xs tabular-nums">
            {steps.length} 步 · {calls.length} 次工具调用 · {fmtMs(ms)} · {fmtUsd(cost)}
          </span>
          <ChevronDown className="size-4 shrink-0 transition-transform group-data-[panel-open]/agent:rotate-180" />
        </div>
      </TaskTrigger>
      <TaskContent>
        {calls.length === 0 ? (
          <p className="text-xs text-muted-foreground">直接作答，没有调用工具</p>
        ) : (
          calls.map((c, i) => <ToolCallView key={i} call={c} />)
        )}
      </TaskContent>
    </Task>
  );
}

/**
 * Agent 执行过程：按子 Agent 分组（多 Agent 审查时并行），每组展开看工具调用的输入输出；
 * 最后一步是依据校验（逐条核对理由有没有原文支撑，核实不了的转法务复核）。
 */
export function AgentTrace({ steps, verified, running, hasResult }: { steps: AgentStep[]; verified?: VerifiedReview; running: boolean; hasResult: boolean }) {
  const groups = new Map<string, AgentStep[]>();
  for (const s of steps) {
    const k = s.agent ?? "main";
    groups.set(k, [...(groups.get(k) ?? []), s]);
  }
  const ids = [...groups.keys()].sort((a, b) => ORDER.indexOf(a) - ORDER.indexOf(b));
  const subAgents = ids.filter((k) => !["planner", "main"].includes(k)).length;
  const parallel = subAgents + (groups.has("main") || groups.has("planner") ? 1 : 0);
  const calls = steps.flatMap((s) => s.tool_calls).length;
  const lastAgent = steps.at(-1)?.agent ?? "main";

  return (
    <section className="space-y-3 rounded-xl border p-4" aria-label="Agent 执行过程">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span className="font-medium">执行过程</span>
        {running ? (
          <Shimmer className="text-sm">
            {hasResult
              ? "正在逐条核对意见的依据…"
              : steps.length
                ? `${parallel > 1 ? `${parallel} 个 Agent 并行审查中` : "审查中"}，已调用工具 ${calls} 次…`
                : "通读合同、规划分工…"}
          </Shimmer>
        ) : (
          <span className="text-muted-foreground">
            {parallel > 1 ? `${parallel} 个 Agent 并行` : "单 Agent"} · {steps.length} 步 · {calls} 次工具调用
          </span>
        )}
      </div>
      <div className="space-y-2.5">
        {ids.map((k) => (
          <AgentGroup key={k} id={k} steps={groups.get(k)!} running={running && !hasResult && k === lastAgent} multi={subAgents > 0} />
        ))}
        {verified && verified.latency_ms > 0 && (
          <div className="flex items-center gap-2 text-sm text-muted-foreground">
            <ShieldCheck className="size-4 shrink-0 text-primary" />
            <span className="text-foreground/90">依据校验</span>
            <span className="text-xs">
              逐条核对理由的原文支撑：转法务复核 {verified.flagged} 条，改写理由 {verified.revised} 条
            </span>
            <span className="ml-auto shrink-0 font-mono text-xs tabular-nums">
              {fmtMs(verified.latency_ms)} · {fmtUsd(verified.cost_usd)}
            </span>
          </div>
        )}
      </div>
    </section>
  );
}
