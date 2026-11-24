"use client";

import { AlertTriangle, Calculator, Check, ChevronRight, Copy, FileDown, Loader2, Pencil, SendHorizonal, UserCheck } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";

import { AgentTrace } from "@/components/agent-trace";
import { CiteChip } from "@/components/answer-view";
import { AppShell, useHealth } from "@/components/app-shell";
import { StartScreen } from "@/components/start-screen";
import { SourceViewer } from "@/components/source-viewer";
import { TableCitationView } from "@/components/table-citation";
import { Button } from "@/components/ui/button";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import {
  type Decision,
  downloadReport,
  type FeedbackLabel,
  type Finding,
  fmtMs,
  fmtUsd,
  fmtYuan,
  getJSON,
  type Quant,
  type QuantItem,
  review,
  sameAnswer,
  type ReviewResult,
  RISK_TYPES,
  type Sample,
  sendFeedback,
  type Step,
  type Tenant,
  type VerifiedReview,
} from "@/lib/api";
import { splitClauses } from "@/lib/clauses.mjs";
import { cn } from "@/lib/utils";

type Turn = {
  id: number;
  question: string; // 首轮为空
  steps: Step[];
  result?: ReviewResult;
  verified?: VerifiedReview;
  error?: string;
  done: boolean;
};

const LEVEL = {
  高: { badge: "bg-destructive/15 text-destructive", mark: "bg-destructive/10 border-destructive" },
  中: { badge: "bg-amber-500/15 text-amber-700 dark:text-amber-400", mark: "bg-amber-500/10 border-amber-500" },
  低: { badge: "bg-muted text-muted-foreground", mark: "bg-muted/60 border-muted-foreground/40" },
} as const;

const FLAG_TEXT: Record<string, string> = {
  unsupported: "依据未能在检索原文中核实",
  partial: "依据只能部分核实",
  unverified: "校验器出错，未能核实",
  quote_mismatch: "摘录与合同原文不一致",
};
const flagText = (f: string) =>
  f.startsWith("unretrieved:") ? `点名的条文未被检索到（${f.slice(12)}）` : (FLAG_TEXT[f] ?? f);

function ContractView({ text, findings, active, onPick }: { text: string; findings: Finding[]; active: string | null; onPick: (no: string) => void }) {
  const byClause = useMemo(() => {
    const m = new Map<string, Finding[]>();
    for (const f of findings) if (f.clause) m.set(f.clause, [...(m.get(f.clause) ?? []), f]);
    return m;
  }, [findings]);
  const rank = { 高: 0, 中: 1, 低: 2 } as const;
  return (
    <div className="space-y-2 font-[system-ui] text-sm leading-7">
      {splitClauses(text).map((c, i) => {
        const fs = c.no ? byClause.get(c.no) : undefined;
        const top = fs?.slice().sort((a, b) => rank[a.level] - rank[b.level])[0];
        return (
          <div
            key={i}
            id={c.no ? `clause-${c.no}` : undefined}
            onClick={() => c.no && fs && onPick(c.no)}
            className={cn(
              "rounded-md px-3 py-1.5 transition-colors",
              top && cn("cursor-pointer border-l-4", LEVEL[top.level].mark),
              c.no && c.no === active && "ring-primary ring-2",
            )}
          >
            {c.lines.map((l, j) => (
              <p key={j} className={cn(j === 0 && c.no && "font-medium")}>{l}</p>
            ))}
            {fs && (
              <p className="text-muted-foreground mt-1 text-xs">
                {fs.map((f) => `${RISK_TYPES[f.risk_type] ?? f.risk_type}（${f.level}）`).join("；")}
              </p>
            )}
          </div>
        );
      })}
    </div>
  );
}

function CopyButton({ text }: { text: string }) {
  const [ok, setOk] = useState(false);
  return (
    <button
      onClick={() => {
        navigator.clipboard.writeText(text).then(() => {
          setOk(true);
          setTimeout(() => setOk(false), 1500);
        });
      }}
      aria-label="复制修改建议"
      className="text-muted-foreground hover:text-foreground inline-flex cursor-pointer items-center gap-1 text-xs"
    >
      {ok ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
      {ok ? "已复制" : "复制"}
    </button>
  );
}

const DECISIONS: { value: Decision["decision"]; text: string; feedback: FeedbackLabel }[] = [
  { value: "accept", text: "采纳", feedback: "useful" },
  { value: "edit", text: "改写建议", feedback: "useful" },
  { value: "reject", text: "驳回", feedback: "not_risk" },
];

/**
 * 人在回路：每条意见采纳、改写或驳回。只有采纳和改写的进导出的 Word 报告；
 * 同时作为反馈记下来（采纳 = 有用，驳回 = 不是风险），汇总后补进评测集。
 */
function DecisionBar({
  f, i, sessionId, reviewId, value, onChange,
}: {
  f: Finding; i: number; sessionId: string; reviewId: string; value?: Decision; onChange: (d: Decision | undefined) => void;
}) {
  const [error, setError] = useState("");
  const pick = (v: Decision["decision"] | undefined) => {
    if (!v) return onChange(undefined);
    onChange({ decision: v, edited_suggestion: v === "edit" ? (value?.edited_suggestion ?? f.suggestion) : undefined });
    const fb = DECISIONS.find((d) => d.value === v)!.feedback;
    if (!sessionId || !reviewId) return;
    setError("");
    sendFeedback({
      session_id: sessionId,
      review_id: reviewId,
      finding_index: i,
      label: fb,
      finding: { clause: f.clause, risk_type: f.risk_type, level: f.level },
    }).catch((e: Error) => setError(e.message));
  };
  return (
    <div className="space-y-2 border-t pt-2">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className="text-muted-foreground">这条意见</span>
        <ToggleGroup size="sm" variant="outline" value={value ? [value.decision] : []} onValueChange={(v: string[]) => pick(v[0] as Decision["decision"] | undefined)} aria-label="处理这条意见">
          {DECISIONS.map((d) => (
            <ToggleGroupItem key={d.value} value={d.value} className="px-2.5">
              {d.text}
            </ToggleGroupItem>
          ))}
        </ToggleGroup>
        {error && <span className="text-destructive">{error}</span>}
      </div>
      {value?.decision === "edit" && (
        <textarea
          aria-label="改写后的修改建议"
          value={value.edited_suggestion ?? ""}
          onChange={(e) => onChange({ decision: "edit", edited_suggestion: e.target.value })}
          rows={3}
          className="w-full resize-y rounded-md border bg-background p-2 text-sm leading-relaxed outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/40"
        />
      )}
    </div>
  );
}

const NATURE = { sure: "不改就确定多花", exposure: "最坏情景下的敞口" } as const;
const quantOf = (r: ReviewResult): Quant | null => (r.quant && "items" in r.quant ? (r.quant as Quant) : null);

/** 一个测算项：金额、算式、用到的合同原文、假设。金额由规则代码计算，模型只抄数字。 */
function QuantItemView({ item, onClause }: { item: QuantItem; onClause: (no: string) => void }) {
  return (
    <div className="space-y-1.5 text-xs">
      <div className="flex flex-wrap items-baseline gap-x-2">
        <span className="font-medium">{item.title}</span>
        {item.amount != null && <span className="font-mono tabular-nums">{fmtYuan(item.amount)}</span>}
        <span className="text-muted-foreground">{NATURE[item.nature]}</span>
      </div>
      {item.formula && <p className="bg-background rounded border px-2 py-1.5 font-mono leading-relaxed break-words">{item.formula}</p>}
      {item.note && <p className="text-muted-foreground">{item.note}</p>}
      {item.inputs.length > 0 && (
        <ul className="text-muted-foreground space-y-0.5">
          {item.inputs.map((x, k) => (
            <li key={k}>
              {x.label} = {String(x.value)}，来自
              {x.clause ? (
                <button onClick={() => onClause(x.clause!)} className="text-foreground mx-0.5 cursor-pointer underline underline-offset-2">{x.clause}</button>
              ) : " 合同 "}
              “{x.quote}”
            </li>
          ))}
        </ul>
      )}
      {item.assumptions.length > 0 && (
        <p className="text-muted-foreground">假设与标准：{item.assumptions.join("；")}</p>
      )}
    </div>
  );
}

/** 意见卡片里的金额行：有金额时显示金额并可展开算式；算不了或核对不上时说明原因。 */
function FindingQuantLine({ f, quant, onClause }: { f: Finding; quant: Quant | null; onClause: (no: string) => void }) {
  const [open, setOpen] = useState(false);
  const q = f.quant;
  if (!q) return null;
  if (q.status === "quantified" && q.amount != null) {
    const items = (quant?.items ?? []).filter((i) => q.keys.includes(i.key) && i.status === "quantified");
    return (
      <div className="rounded-lg border border-emerald-600/30 bg-emerald-500/5 p-3">
        <button onClick={() => setOpen((o) => !o)} aria-expanded={open}
          className="flex w-full cursor-pointer flex-wrap items-center gap-2 text-left text-sm">
          <Calculator className="size-4 shrink-0 text-emerald-700 dark:text-emerald-400" />
          <span>这条不改，最坏多花</span>
          <span className="font-mono text-base font-semibold tabular-nums">{fmtYuan(q.amount)}</span>
          <span className="text-muted-foreground ml-auto inline-flex items-center gap-1 text-xs">
            怎么算的<ChevronRight className={cn("size-3.5 transition-transform", open && "rotate-90")} />
          </span>
        </button>
        {open && (
          <div className="mt-2 space-y-3 border-t pt-2">
            {items.map((i) => <QuantItemView key={i.key} item={i} onClause={onClause} />)}
            {items.length > 1 && <p className="text-muted-foreground text-xs">同一条款的两种口径只取较大的一项，不相加。</p>}
          </div>
        )}
      </div>
    );
  }
  return (
    <p className="text-muted-foreground inline-flex items-start gap-1.5 text-xs">
      <Calculator className="mt-0.5 size-3.5 shrink-0" />
      {q.status === "needs_check" ? "金额需人工核对：" : q.status === "within_standard" ? "金额在公司标准内：" : "无法量化："}
      {q.reason}
    </p>
  );
}

/** 汇总区：最坏情况合计、谈判优先级，以及没有挂在任何意见上的测算项。 */
function QuantSummary({ quant, findings, onClause }: { quant: Quant; findings: Finding[]; onClause: (no: string) => void }) {
  const [open, setOpen] = useState(false);
  const s = quant.summary;
  if (quant.status !== "ok") {
    return <p className="text-muted-foreground rounded-xl border p-3 text-xs">金额测算这一步没有完成（{quant.error}），审查意见不受影响，金额请人工核对。</p>;
  }
  const attached = new Set(findings.flatMap((f) => f.quant?.keys ?? []));
  const loose = quant.items.filter((i) => !attached.has(i.key));
  if (!s.priorities.length && !loose.length) return null;
  const byKey = new Map(quant.items.map((i) => [i.key, i]));
  return (
    <section aria-label="金额测算汇总" className="bg-card space-y-3 rounded-xl border p-4">
      <div className="flex flex-wrap items-end gap-x-6 gap-y-2">
        <div>
          <p className="text-muted-foreground text-xs">按现在的条款签，最坏情况多花</p>
          <p className="font-mono text-2xl font-semibold tabular-nums">{fmtYuan(s.worst_total)}</p>
        </div>
        <div className="text-muted-foreground text-xs leading-relaxed">
          <p>不改就确定多花 <span className="text-foreground font-mono tabular-nums">{fmtYuan(s.sure_total)}</span></p>
          <p>最坏情景下的敞口 <span className="text-foreground font-mono tabular-nums">{fmtYuan(s.exposure_total)}</span></p>
        </div>
      </div>
      {quant.warnings.map((w) => (
        <p key={w} className="inline-flex items-start gap-1.5 text-xs text-amber-700 dark:text-amber-400"><AlertTriangle className="mt-0.5 size-3.5 shrink-0" />{w}</p>
      ))}
      {s.priorities.length > 0 && (
        <div>
          <p className="text-muted-foreground mb-1 text-xs">谈判优先级（按金额从大到小）</p>
          <ol className="space-y-1 text-sm">
            {s.priorities.map((p) => (
              <li key={p.key} className="flex flex-wrap items-baseline gap-x-2">
                <span className="text-muted-foreground font-mono text-xs">{p.rank}</span>
                {p.clause && <button onClick={() => onClause(p.clause!)} className="cursor-pointer font-medium underline-offset-4 hover:underline">{p.clause}</button>}
                <span>{p.title}</span>
                <span className="ml-auto font-mono tabular-nums">{fmtYuan(p.amount)}</span>
                {!attached.has(p.key) && <span className="text-muted-foreground text-xs">未列为风险</span>}
              </li>
            ))}
          </ol>
        </div>
      )}
      <button onClick={() => setOpen((o) => !o)} aria-expanded={open}
        className="text-muted-foreground hover:text-foreground inline-flex cursor-pointer items-center gap-1 text-xs">
        <ChevronRight className={cn("size-3.5 transition-transform", open && "rotate-90")} />
        全部算式和假设（{quant.items.length} 项{s.unquantifiable ? `，其中无法量化 ${s.unquantifiable}` : ""}{s.needs_check ? `，需人工核对 ${s.needs_check}` : ""}）
      </button>
      {open && (
        <div className="space-y-3 border-t pt-2">
          {quant.items.map((i) => <QuantItemView key={i.key} item={byKey.get(i.key)!} onClause={onClause} />)}
        </div>
      )}
      <p className="text-muted-foreground text-xs">金额由规则代码按公式计算，模型只负责从合同里抄数字；每个数字都核对过合同原文。资金成本率、逾期天数等是假设，展开可以看到。</p>
    </section>
  );
}

function FindingCard({
  f, i, result, active, onCite, onClause, sessionId, decision, onDecide,
}: {
  f: Finding; i: number; result: ReviewResult; active: string | null;
  onCite: (cid: string) => void; onClause: (no: string) => void; sessionId: string;
  decision?: Decision; onDecide: (d: Decision | undefined) => void;
}) {
  return (
    <article
      className={cn("bg-card space-y-2 rounded-xl border p-4 transition-opacity", decision?.decision === "reject" && "opacity-55")}
      aria-label={`意见 ${i + 1}`}
    >
      <header className="flex flex-wrap items-center gap-2 text-sm">
        <span className="text-muted-foreground font-mono text-xs">#{i + 1}</span>
        <button onClick={() => f.clause && onClause(f.clause)} disabled={!f.clause}
          className="cursor-pointer font-medium underline-offset-4 hover:underline disabled:cursor-default disabled:no-underline">
          {f.clause ?? "缺失条款"}
        </button>
        <span className="bg-secondary rounded px-1.5 py-0.5 text-xs">{RISK_TYPES[f.risk_type] ?? f.risk_type}</span>
        <span className={cn("rounded px-1.5 py-0.5 text-xs", LEVEL[f.level].badge)}>{f.level}风险</span>
        {f.needs_human_review && (
          <span className="inline-flex items-center gap-1 rounded bg-sky-500/15 px-1.5 py-0.5 text-xs text-sky-700 dark:text-sky-400">
            <UserCheck className="size-3" />转法务复核
          </span>
        )}
      </header>
      {f.quote && <blockquote className="text-muted-foreground border-l-2 pl-3 text-sm">“{f.quote}”</blockquote>}
      <p className="text-sm leading-relaxed">
        {f.reason}
        {f.citations.map((c) => (
          <CiteChip key={c} id={c} citation={result.citations[c]} active={active === c} onOpen={onCite} />
        ))}
      </p>
      {f.verify_flags?.length ? (
        <p className="inline-flex items-start gap-1.5 text-xs text-amber-700 dark:text-amber-400">
          <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
          校验：{f.verify_flags.map(flagText).join("；")}，已转人工复核
        </p>
      ) : null}
      {f.revised_from && <p className="text-muted-foreground text-xs">理由已由校验器改写为只保留有原文依据的部分。</p>}
      <FindingQuantLine f={f} quant={quantOf(result)} onClause={onClause} />
      <div className="bg-muted/50 rounded-lg p-3">
        <div className="mb-1 flex items-center justify-between">
          <span className="text-muted-foreground text-xs">修改建议</span>
          <CopyButton text={f.suggestion} />
        </div>
        <p className="text-sm leading-relaxed whitespace-pre-wrap">{f.suggestion}</p>
      </div>
      <DecisionBar f={f} i={i} sessionId={sessionId} reviewId={result.trace?.trace_id ?? ""} value={decision} onChange={onDecide} />
    </article>
  );
}

/** 审查小结：多 Agent 时是各组小结拼起来的，默认只露三行，金额汇总和逐条意见才是重点。 */
function Summary({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  if (!text.trim()) return null;
  return (
    <div className="text-sm">
      <p className={cn("text-muted-foreground leading-relaxed whitespace-pre-line", !open && "line-clamp-3")}>{text}</p>
      <button onClick={() => setOpen((o) => !o)} aria-expanded={open} className="text-muted-foreground hover:text-foreground mt-1 inline-flex cursor-pointer items-center gap-1 text-xs">
        <ChevronRight className={cn("size-3.5 transition-transform", open && "rotate-90")} />
        {open ? "收起小结" : "展开各组小结"}
      </button>
    </div>
  );
}

export default function ReviewPage() {
  const [tenants, setTenants] = useState<Tenant[]>([]);
  const [samples, setSamples] = useState<Sample[]>([]);
  const [contractId, setContractId] = useState<string>();
  const [tenant, setTenant] = useState("huaxin");
  const [contract, setContract] = useState("");
  const [editing, setEditing] = useState(true);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [input, setInput] = useState("");
  const [open, setOpen] = useState<{ turnId: number; cid: string } | null>(null);
  const [activeClause, setActiveClause] = useState<string | null>(null);
  const [sessionId, setSessionId] = useState(""); // 服务端在首轮审查时签发
  const [decisions, setDecisions] = useState<Record<number, Decision>>({});
  const [title, setTitle] = useState("");
  const { health } = useHealth();
  const replay = health?.mode === "replay";
  const followup = samples.find((s) => s.id === contractId)?.followup;
  const bottom = useRef<HTMLDivElement>(null);
  const busy = turns.some((t) => !t.done);

  useEffect(() => {
    getJSON<Tenant[]>("/api/tenants").then(setTenants).catch(() => setTenants([]));
    getJSON<Sample[]>("/api/samples").then(setSamples).catch(() => setSamples([]));
  }, []);
  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [turns.length]);

  // 最近一次完整审查（首轮或换视角重审）的意见，用于合同高亮
  const lastReview = [...turns].reverse().find((t) => t.result?.kind === "review");
  const findings = lastReview?.verified?.findings.length ? lastReview.verified.findings : (lastReview?.result?.findings ?? []);

  // as：立场（我方公司）。点示例合同时 tenant 的 state 还没更新，直接传进来
  const run = (body: { contract?: string; question?: string; contract_id?: string }, question = "", as = tenant) => {
    const id = Date.now();
    setTurns((ts) => [...ts, { id, question, steps: [], done: false }]);
    const patch = (f: (t: Turn) => Turn) => setTurns((ts) => ts.map((t) => (t.id === id ? f(t) : t)));
    review({ ...body, tenant: as, session_id: body.question ? sessionId : undefined }, (e) => {
      if (e.event === "session") setSessionId(e.data.session_id);
      else if (e.event === "step") patch((t) => ({ ...t, steps: [...t.steps, e.data] }));
      else if (e.event === "review") patch((t) => ({ ...t, result: e.data }));
      else if (e.event === "verified") patch((t) => ({ ...t, verified: e.data }));
      else if (e.event === "error") patch((t) => ({ ...t, error: e.data.message }));
      else if (e.event === "done") patch((t) => ({ ...t, done: true }));
    });
  };

  const start = (text: string, name = "", as = tenant, contractId?: string) => {
    if (!text.trim() || busy) return;
    // 每份合同一个新会话，id 由服务端在 session 事件里下发
    setContract(text);
    setTitle(name);
    setContractId(contractId);
    setSessionId("");
    setTurns([]);
    setDecisions({});
    setOpen(null);
    setActiveClause(null);
    setEditing(false);
    run({ contract: text, contract_id: contractId }, "", as);
  };

  const reset = () => {
    setEditing(true);
    setTurns([]);
    setDecisions({});
    setOpen(null);
    setActiveClause(null);
    setSessionId("");
  };

  const ask = (q: string) => {
    const question = q.trim();
    if (!question || busy) return;
    setInput("");
    run({ question }, question);
  };

  const pickClause = (no: string) => {
    setActiveClause(no);
    document.getElementById(`clause-${no}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
  };

  const openTurn = turns.find((t) => t.id === open?.turnId);
  const citation = open && openTurn?.result?.citations[open.cid];
  const reviewFindings = lastReview ? (lastReview.verified?.findings.length ? lastReview.verified.findings : (lastReview.result?.findings ?? [])) : [];
  const adopted = reviewFindings.filter((_, i) => decisions[i] && decisions[i].decision !== "reject").length;
  const sample = samples.find((x) => x.text === contract);

  const exportReport = () => {
    if (!lastReview?.result) return;
    const r = lastReview.result;
    downloadReport({
      title: title || sample?.title || "采购合同",
      our_name: sample?.our_name || tenants.find((t) => t.id === tenant)?.name || "",
      counterparty: sample?.counterparty || "",
      our_side: r.our_side,
      summary: r.summary,
      findings: reviewFindings.flatMap((f, i) => (decisions[i] ? [{ ...f, ...decisions[i] }] : [])),
      citations: r.citations,
      quant: quantOf(r),
    }).catch((e: Error) => alert(e.message));
  };

  if (editing && turns.length === 0) {
    return (
      <AppShell key="start" title="合同审查">
        <StartScreen
          samples={samples}
          tenants={tenants}
          tenant={tenant}
          onTenant={setTenant}
          replay={replay}
          onPick={(x) => {
            setTenant(x.tenant);
            start(x.text, x.title, x.tenant, x.id);
          }}
          onStart={(text) => start(text)}
        />
      </AppShell>
    );
  }

  return (
    <AppShell
      key="review"
      defaultOpen={false}
      title={
        <span className="text-muted-foreground">
          <span className="text-foreground">{title || sample?.title || "合同审查"}</span>
          {lastReview?.result && <span className="ml-2 text-xs">我方是{lastReview.result.our_side}方</span>}
        </span>
      }
      actions={
        <div className="flex items-center gap-1">
          <Button variant="ghost" size="sm" onClick={exportReport} disabled={!lastReview?.result || adopted === 0} title={adopted === 0 ? "先在意见下面点“采纳”或“改写建议”" : undefined}>
            <FileDown />
            导出 Word{adopted ? `（${adopted} 条）` : ""}
          </Button>
          <Button variant="ghost" size="sm" onClick={reset} disabled={busy}>
            <Pencil />
            换一份合同
          </Button>
        </div>
      }
    >
      <div className={cn("grid min-h-0 flex-1 grid-cols-1", citation ? "xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_minmax(380px,32%)]" : "lg:grid-cols-2")}>
        {/* 左：合同原文，有意见的条款高亮 */}
        <section className="hidden min-h-0 flex-col border-r lg:flex" aria-label="合同原文">
          <div className="min-h-0 flex-1 overflow-y-auto p-4">
            {lastReview?.result && (
              <p className="text-muted-foreground mb-2 text-xs">
                高亮按“我方是{lastReview.result.our_side}方”的审查结果
                {turns.filter((t) => t.result?.kind === "review").length > 1 && "（已按追问重新审查）"}
              </p>
            )}
            <ContractView text={contract} findings={findings} active={activeClause} onPick={pickClause} />
          </div>
        </section>

        {/* 中：Agent 执行过程、金额汇总、逐条意见、追问 */}
        <main className="flex min-h-0 flex-col" aria-label="审查意见">
          <div className="min-h-0 flex-1 overflow-y-auto">
            <div className="space-y-5 px-4 py-5">
              {turns.map((t) => (
                <section key={t.id} className="space-y-3">
                  {t.question && (
                    <div className="flex justify-end">
                      <p className="bg-secondary max-w-[85%] rounded-lg px-4 py-2 text-sm">{t.question}</p>
                    </div>
                  )}
                  {(t.steps.length > 0 || !t.done) && t.result?.kind !== "followup" && (
                    <AgentTrace steps={t.steps} verified={t.verified} running={!t.done} hasResult={!!t.result} />
                  )}
                  {t.error && <p role="alert" className="text-destructive text-sm">出错了：{t.error}</p>}
                  {!t.done && t.result?.kind === "followup" && (
                    <p className="text-muted-foreground inline-flex items-center gap-2 text-sm">
                      <Loader2 className="size-4 animate-spin" />
                      正在回答追问…
                    </p>
                  )}
                  {t.result?.kind === "clarify" && (
                    <div className="bg-card space-y-3 rounded-xl border p-4">
                      <p className="text-sm">{t.result.clarification}</p>
                      <div className="flex gap-2">
                        {["甲", "乙"].map((x) => (
                          <Button
                            key={x}
                            variant="outline"
                            size="sm"
                            className="rounded-full"
                            onClick={() => ask(`我方是${x}方。`)}
                            disabled={busy || (replay && !!followup && !sameAnswer(`我方是${x}方。`, followup))}
                          >
                            我方是{x}方
                          </Button>
                        ))}
                      </div>
                      {replay && followup && <p className="text-muted-foreground text-xs">回放模式只录了回答“{followup}”的那一轮</p>}
                    </div>
                  )}
                  {t.result?.kind === "review" && (
                    <>
                      <div className="flex flex-wrap items-center gap-2 text-sm">
                        <span className="font-medium">{(t.verified?.findings ?? t.result.findings).length} 条意见</span>
                        {(["高", "中", "低"] as const).map((l) => {
                          const n = (t.verified?.findings ?? t.result!.findings).filter((f) => f.level === l).length;
                          return n ? <span key={l} className={cn("rounded px-1.5 py-0.5 text-xs", LEVEL[l].badge)}>{l} {n}</span> : null;
                        })}
                        {t.verified && t.verified.flagged > 0 && (
                          <span className="rounded bg-sky-500/15 px-1.5 py-0.5 text-xs text-sky-700 dark:text-sky-400">转法务复核 {t.verified.flagged}</span>
                        )}
                      </div>
                      {quantOf(t.result) && (
                        <QuantSummary quant={quantOf(t.result)!} findings={t.verified?.findings.length ? t.verified.findings : t.result.findings} onClause={pickClause} />
                      )}
                      <Summary text={t.result.summary} />
                      {(t.verified?.findings.length ? t.verified.findings : t.result.findings).map((f, i) => (
                        <FindingCard key={i} f={f} i={i} result={t.result!} active={open?.turnId === t.id ? open.cid : null}
                          onCite={(cid) => setOpen({ turnId: t.id, cid })} onClause={pickClause} sessionId={sessionId}
                          decision={t === lastReview ? decisions[i] : undefined}
                          onDecide={(d) => t === lastReview && setDecisions((ds) => {
                            const next = { ...ds };
                            if (d) next[i] = d;
                            else delete next[i];
                            return next;
                          })} />
                      ))}
                      {t.result.findings.length === 0 && <p className="text-sm">没有发现对我方明显不利的条款。</p>}
                    </>
                  )}
                  {t.result?.kind === "followup" && (
                    <div className="bg-card space-y-2 rounded-xl border p-4 text-sm">
                      {t.result.answer_clause && (
                        <button onClick={() => pickClause(t.result!.answer_clause!)} className="cursor-pointer font-medium underline-offset-4 hover:underline">{t.result.answer_clause}</button>
                      )}
                      <p className="leading-relaxed whitespace-pre-wrap">
                        {t.result.answer}
                        {t.result.answer_citations.map((c) => (
                          <CiteChip key={c} id={c} citation={t.result!.citations[c]} active={open?.turnId === t.id && open.cid === c}
                            onOpen={(cid) => setOpen({ turnId: t.id, cid })} />
                        ))}
                      </p>
                      {t.result.answer_needs_human && <p className="text-xs text-sky-700 dark:text-sky-400">建议转法务复核。</p>}
                    </div>
                  )}
                  {t.result?.kind === "fallback" && <p className="text-sm">这次没有得到完整的审查结果，请重试或转人工审查。</p>}
                  {t.done && t.result && (
                    <p className="font-mono text-xs text-muted-foreground tabular-nums">
                      {fmtMs(t.result.latency_ms + (t.verified?.latency_ms ?? 0))} · {fmtUsd(t.result.cost_usd + (t.verified?.cost_usd ?? 0))}
                      {replay && " · 回放"}
                    </p>
                  )}
                </section>
              ))}
              <div ref={bottom} />
            </div>
          </div>
          <form onSubmit={(e) => { e.preventDefault(); ask(input); }} className="border-t p-3">
            <div className="flex items-end gap-2 rounded-xl border bg-card px-3 py-2 focus-within:border-primary/40">
              <label className="sr-only" htmlFor="q">追问</label>
              <textarea id="q" value={input} maxLength={2000} rows={1}
                placeholder="追问，例如：第 2 条意见怎么改？ / 换成乙方视角再看一遍"
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); ask(input); }
                }}
                className="max-h-32 min-h-9 flex-1 resize-none bg-transparent py-1.5 text-sm outline-none" />
              <Button type="submit" size="icon" className="size-8" aria-label="发送"
                disabled={busy || !input.trim() || (!lastReview && !turns.some((t) => t.result?.kind === "clarify"))}>
                {busy ? <Loader2 className="animate-spin" /> : <SendHorizonal />}
              </Button>
            </div>
          </form>
        </main>

        {citation && open && (
          // 宽屏是第三栏；窄屏浮成底部抽屉，避免被挤成几行高
          <div className="bg-card fixed inset-x-0 bottom-0 z-20 h-[65vh] border-t shadow-2xl xl:static xl:z-auto xl:h-auto xl:min-h-0 xl:overflow-hidden xl:border-t-0 xl:shadow-none">
            {citation.kind === "doc" ? (
              <SourceViewer id={open.cid} citation={citation} onClose={() => setOpen(null)} />
            ) : (
              <TableCitationView id={open.cid} c={citation} onClose={() => setOpen(null)} />
            )}
          </div>
        )}
      </div>
    </AppShell>
  );
}
