// 后端接口与 SSE 客户端。EventSource 只支持 GET，这里用 fetch + ReadableStream 解析 SSE（同 MetricLens）。

// cra serve 时前后端同源，用相对路径；开发时 `npm run dev` 设 NEXT_PUBLIC_API_BASE 指向 8000 端口
export const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "";
// 静态站点模式（GitHub Pages 在线演示）：没有后端，GET 读 scripts/export_static_site.py 导出的 JSON，
// 审查在浏览器里重放录制。和本地回放模式（CRA_MODE=replay）是同一份录制、同一套界面。
export const STATIC = process.env.NEXT_PUBLIC_STATIC === "1";
const BASE_PATH = process.env.NEXT_PUBLIC_BASE_PATH ?? "";
export const STATIC_HINT = "在线演示不支持这个操作；本地运行 make demo（回放）或 make live（实时）可以使用";
const IDLE_TIMEOUT_MS = 60_000; // 后端每 15 秒发心跳，60 秒没有任何数据视为断线

export type Tenant = { id: string; name: string };

export type DocCitation = {
  kind: "doc";
  chunk_id: string;
  doc_id: string;
  tenant: string;
  title: string;
  section_path: string[];
  pages: number[];
  articles: string[];
  text: string;
  score: number;
};
export type TableCitation = { kind: "table"; sql: string; columns: string[]; rows: unknown[][] };
export type Citation = DocCitation | TableCitation;

export type Sentence = { kind: "fact" | "note"; text: string; citations: string[]; index?: number };

export type ToolCall = {
  name: string;
  input: Record<string, unknown>;
  output?: string;
  is_error?: boolean;
  citations?: string[];
  ms?: number;
};
export type Step = {
  step: number;
  stop_reason: string;
  usage: Record<string, number>;
  cost_usd: number;
  llm_ms: number;
  assistant: { type: string; text?: string; name?: string; input?: unknown; chars?: number }[];
  tool_calls: ToolCall[];
};

export type AgentAnswer = {
  question: string;
  tenant: string;
  kind: string;
  sentences: Sentence[];
  refuse_reason: string;
  unanswered: string;
  clarification: string;
  invalid_citations: string[];
  citations: Record<string, Citation>;
  quant?: Quant | Record<string, never>;
  steps: number;
  cost_usd: number;
  latency_ms: number;
  trace: { trace_id: string };
};

export type Verified = {
  kind: "answer" | "partial" | "refuse" | "clarify";
  kept: Sentence[];
  dropped: { sentence: Sentence; reason: string }[];
  refuse_reason: string;
  unanswered: string;
  clarification: string;
  verifier_error: string;
  repaired: number;
  cost_usd: number;
  latency_ms: number;
};

export type AskEvent =
  | { event: "step"; data: Step }
  | { event: "answer"; data: AgentAnswer }
  | { event: "verified"; data: Verified }
  | { event: "error"; data: { message: string } }
  | { event: "done"; data: Record<string, never> };

export type Highlight = {
  doc_id: string;
  kind: "pdf" | "html" | "docx";
  pages: number[];
  block_seqs: number[];
  articles: string[];
  boxes: { seq: number; page: number; bbox: [number, number, number, number]; page_width: number; page_height: number }[];
};

export type HtmlDoc = {
  doc_id: string;
  title: string;
  url: string;
  blocks: { seq: number; kind: string; level: number | null; text: string }[];
};

export type RunInfo = {
  run: string;
  kind: "retrieval" | "agent" | "d4" | "dialog" | "review" | "review_d4" | "review_dialog" | "review_longdialog" | "contract_retrieval";
  n: number | null;
};
export type RunDetail = {
  run: string;
  kind: RunInfo["kind"];
  summary: Record<string, unknown>;
  rows: Record<string, unknown>[];
};
export type StageRow = {
  trace_id: string;
  question: string;
  tenant: string;
  steps: number;
  llm_ms: number;
  search_ms: number;
  sql_ms: number;
  verify_ms: number;
  latency_ms: number;
  cost_usd: number;
  cache_read: number;
  cache_write: number;
  input: number;
  output: number;
};
export type Trace = {
  trace_id: string;
  model: string;
  question: string;
  tenant: string;
  steps: Step[];
  end: string;
  result: Record<string, unknown>;
  citations: Record<string, Citation>;
  cost_usd: number;
  latency_ms: number;
  verify?: Verified;
  judge?: Record<string, unknown>;
};

export async function getJSON<T>(path: string): Promise<T> {
  if (STATIC) {
    const name = path.split("?")[0].replace(/^\/api\//, "");
    if (!["health", "tenants", "samples"].includes(name)) throw new Error(STATIC_HINT);
    const r = await fetch(`${BASE_PATH}/static-api/${name}.json`);
    if (!r.ok) throw new Error(`${r.status}`);
    return r.json();
  }
  const r = await fetch(`${API_BASE}${path}`);
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.json();
}

export const pdfUrl = (docId: string) => `${API_BASE}/api/docs/${encodeURIComponent(docId)}/pdf`;

// ---------------- 合同审查 ----------------

export type FeedbackLabel = "useful" | "not_useful" | "not_risk" | "unclear";

export const FEEDBACK_LABELS: { value: FeedbackLabel; text: string }[] = [
  { value: "useful", text: "有用" },
  { value: "not_useful", text: "没用" },
  { value: "not_risk", text: "不是风险" },
  { value: "unclear", text: "看不懂" },
];

/** 试用反馈：对一条意见打标，同一条可以改标，汇总时以最后一次为准。 */
export async function sendFeedback(body: {
  session_id: string;
  review_id: string;
  finding_index: number;
  label: FeedbackLabel;
  finding: { clause: string | null; risk_type: string; level: "高" | "中" | "低" };
}): Promise<void> {
  if (STATIC) return; // 在线演示没有后端：决定只留在页面里
  const r = await fetch(`${API_BASE}/api/feedback`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) {
    const detail = await r.json().then((j) => j.detail).catch(() => "");
    throw new Error(typeof detail === "string" && detail ? detail : `反馈没有保存（${r.status}）`);
  }
}

export type Finding = {
  clause: string | null;
  clause_raw?: string;
  quote: string;
  quote_found: boolean;
  risk_type: string;
  level: "高" | "中" | "低";
  reason: string;
  suggestion: string;
  citations: string[];
  needs_human_review: boolean;
  verify_flags?: string[];
  revised_from?: string;
  quant?: FindingQuant;
};

// 金额测算（ADR 014）：模型只抄数字，金额、算式和假设由规则代码给出
export type FindingQuant = {
  status: "quantified" | "within_standard" | "unquantifiable" | "needs_check";
  keys: string[];
  amount: number | null;
  reason: string;
};
export type QuantInput = { field: string; label: string; value: number | string; quote: string; clause: string | null };
export type QuantItem = {
  key: string;
  topic: string;
  title: string;
  nature: "sure" | "exposure";
  status: FindingQuant["status"];
  amount: number | null;
  counted: boolean;
  group: string;
  formula: string;
  inputs: QuantInput[];
  assumptions: string[];
  note: string;
  clause: string | null;
};
export type Quant = {
  status: "ok" | "error";
  error: string;
  items: QuantItem[];
  warnings: string[];
  summary: {
    sure_total: number;
    exposure_total: number;
    worst_total: number;
    priorities: { rank: number; key: string; title: string; clause: string | null; nature: string; amount: number }[];
    unquantifiable: number;
    needs_check: number;
  };
  cost_usd: number;
  latency_ms: number;
};
export const fmtYuan = (x: number) =>
  `¥${x.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

export type ReviewResult = {
  tenant: string;
  kind: "review" | "clarify" | "followup" | "fallback";
  our_side: string;
  summary: string;
  findings: Finding[];
  clarification: string;
  answer: string;
  answer_clause: string | null;
  answer_citations: string[];
  answer_needs_human: boolean;
  invalid_citations: string[];
  citations: Record<string, Citation>;
  quant?: Quant | Record<string, never>;
  steps: number;
  cost_usd: number;
  latency_ms: number;
  trace: { trace_id: string };
};

export type VerifiedReview = {
  findings: Finding[];
  flagged: number;
  revised: number;
  repaired: number;
  verifier_error: string;
  cost_usd: number;
  latency_ms: number;
};

export type ReviewEvent =
  | { event: "session"; data: { session_id: string } }
  | { event: "step"; data: Step }
  | { event: "review"; data: ReviewResult }
  | { event: "verified"; data: VerifiedReview }
  | { event: "error"; data: { message: string } }
  | { event: "done"; data: Record<string, never> };

export type Sample = {
  id: string;
  title: string;
  tenant: string;
  our_name: string;
  counterparty: string;
  text: string;
  constructed: boolean;
  label?: string; // 人话名称，比如"4 行标的采购合同：算出最坏多花 ¥38 万"（数字来自录制结果）
  tag?: string; // 演示什么能力：金额测算 / 反问补全立场 / 台账比价 / 跨条款风险 / 我方是乙方 / 干净合同不误报
  recorded?: boolean; // 有录制记录（回放模式只能审查这些）
  followup?: string; // 反问那份录制的回答（比如"我方是甲方。"）；回放模式只能这样回答
};

/** 用户对一条意见的决定（人在回路）：只有采纳和改写的意见进导出的 Word 报告。 */
export type Decision = { decision: "accept" | "reject" | "edit"; edited_suggestion?: string };

/** 上传 Word / PDF / txt，后端用 python-docx / pypdf 转成纯文本。 */
export async function extractText(
  file: File,
): Promise<{ text: string; filename: string; chars: number; clauses: number; warnings: string[] }> {
  if (STATIC) throw new Error(STATIC_HINT);
  const form = new FormData();
  form.append("file", file);
  const r = await fetch(`${API_BASE}/api/extract`, { method: "POST", body: form });
  if (!r.ok) {
    const detail = await r.json().then((j: { detail?: unknown }) => (typeof j.detail === "string" ? j.detail : "")).catch(() => "");
    throw new Error(detail || `转换失败：${r.status}`);
  }
  return r.json();
}

/** 导出 Word 审查报告：只含采纳和改写的意见。 */
export async function downloadReport(body: {
  title: string;
  our_name: string;
  counterparty: string;
  our_side: string;
  summary: string;
  findings: (Finding & Decision)[]; // 驳回的也带上：报告里注明另有几条已驳回
  citations: Record<string, Citation>;
  quant?: Quant | null;
}): Promise<void> {
  if (STATIC) throw new Error(STATIC_HINT);
  const r = await fetch(`${API_BASE}/api/report.docx`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) throw new Error(`导出失败：${r.status}`);
  const url = URL.createObjectURL(await r.blob());
  const a = Object.assign(document.createElement("a"), { href: url, download: `${body.title || "合同"}-审查报告.docx` });
  a.click();
  URL.revokeObjectURL(url);
}

export const RISK_TYPES: Record<string, string> = {
  penalty: "违约金过高或只约束一方",
  liability: "免责或责任无上限",
  termination: "单方解除权",
  inspection: "检验期过短或视为合格",
  payment: "付款周期过长或背靠背",
  confidentiality: "保密缺失或不对等",
  ip: "知识产权归属不利",
  jurisdiction: "管辖不利或或裁或诉",
  auto_renew: "自动续约",
  deposit: "定金超过 20%",
  unit_price: "单价高于台账历史价",
  other: "其他",
};

// ---------- 静态站点：浏览器端重放审查 ----------

type StaticReview = { contract_id: string; tenant: string; turns: { t: number; event: string; data: unknown }[][] };
const staticCache = new Map<string, Promise<StaticReview>>();
/** 追问和录制的回答是否同义（与后端 replay.same_answer 一致）：去掉空白标点后相同，或提到的甲乙方完全一致。 */
export function sameAnswer(question: string, recorded: string): boolean {
  const strip = (t: string) => t.replace(/[\s，。,.！!？?：:；;、]+/g, "");
  if (strip(question) === strip(recorded)) return true;
  const sides = (t: string) => [...new Set(t.match(/[甲乙]方/g) ?? [])].sort().join();
  return sides(recorded) !== "" && sides(question) === sides(recorded);
}

let staticSession: { id: string; next: number } | null = null; // 当前会话放到第几轮
// 在线演示 2 倍速播放：多 Agent 审查录制时要 40–60 秒；界面上显示的耗时、花费仍是录制时的原值
const STATIC_SPEED = 2;

function staticReview(
  body: { contract?: string; question?: string; tenant: string; session_id?: string; contract_id?: string },
  onEvent: (e: ReviewEvent) => void,
): () => void {
  let cancelled = false;
  const emit = (e: { event: string; data: unknown }) => !cancelled && onEvent(e as ReviewEvent);
  const fail = (message: string) => {
    emit({ event: "error", data: { message } });
    emit({ event: "done", data: {} });
  };
  (async () => {
    let id = staticSession?.id ?? "";
    let idx = 0;
    if (!body.question) {
      const samples = await getJSON<Sample[]>("/api/samples");
      const norm = (t: string) => t.replace(/\s+/g, "");
      const hit = samples.find((x) => x.id === body.contract_id) ?? samples.find((x) => norm(x.text) === norm(body.contract ?? ""));
      if (!hit) return fail("在线演示只能审查录制过的示例合同；本地配置 API key 后可以审查任意合同。");
      id = hit.id;
      emit({ event: "session", data: { session_id: `static-${id}` } });
    } else {
      idx = staticSession?.next ?? 99;
      const followup = (await getJSON<Sample[]>("/api/samples")).find((x) => x.id === id)?.followup;
      if (idx === 1 && followup && !sameAnswer(body.question, followup))
        return fail(`在线演示只录了回答“${followup}”的那一轮；回答其他内容请在本地实时模式下使用。`);
    }
    if (!staticCache.has(id)) staticCache.set(id, fetch(`${BASE_PATH}/static-api/review/${id}.json`).then((r) => r.json()));
    const rec = await staticCache.get(id)!;
    const turn = rec.turns[idx];
    // 录制里只有"反问后补全立场"这一种追问；其他追问需要实时模式
    if (!turn) return fail("在线演示只录了首轮审查（反问的合同多录了补全立场那一轮）；追问请在本地实时模式下使用。");
    staticSession = { id, next: idx + 1 };
    let last = 0;
    for (const e of turn) {
      const wait = (e.t - last) / STATIC_SPEED;
      if (wait > 0) await new Promise((r) => setTimeout(r, wait * 1000));
      if (cancelled) return;
      last = e.t;
      emit(e);
    }
  })().catch((e: Error) => fail(`在线演示数据加载失败：${e.message}`));
  return () => {
    cancelled = true;
  };
}

/** 合同审查或追问：首轮传 contract，追问传 question（同一 sessionId）。 */
export function review(
  body: { contract?: string; question?: string; tenant: string; session_id?: string; contract_id?: string },
  onEvent: (e: ReviewEvent) => void,
): () => void {
  if (STATIC) return staticReview(body, onEvent);
  return streamPost("/api/review", body, onEvent as (e: { event: string; data: unknown }) => void);
}

/** 提交问题并逐个回调 SSE 事件；返回取消函数。 */
export function ask(
  question: string,
  tenant: string,
  onEvent: (e: AskEvent) => void,
  sessionId?: string,
): () => void {
  if (STATIC) {
    const e = onEvent as (x: { event: string; data: unknown }) => void;
    setTimeout(() => {
      e({ event: "error", data: { message: "在线演示没有录制法规问答；本地配置 API key 后用 make live 体验。" } });
      e({ event: "done", data: {} });
    }, 0);
    return () => {};
  }
  return streamPost(
    "/api/ask",
    { question, tenant, session_id: sessionId },
    onEvent as (e: { event: string; data: unknown }) => void,
  );
}

function streamPost(
  path: string,
  body: unknown,
  onEvent: (e: { event: string; data: unknown }) => void,
): () => void {
  const ctrl = new AbortController();
  (async () => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const arm = () => {
      clearTimeout(timer);
      timer = setTimeout(() => ctrl.abort(), IDLE_TIMEOUT_MS);
    };
    try {
      arm();
      const r = await fetch(`${API_BASE}${path}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
        signal: ctrl.signal,
      });
      if (!r.ok || !r.body) throw new Error(`${r.status} ${await r.text()}`);
      const reader = r.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        arm();
        buf += decoder.decode(value, { stream: true });
        let idx;
        while ((idx = buf.search(/\r?\n\r?\n/)) >= 0) {
          const raw = buf.slice(0, idx);
          buf = buf.slice(idx).replace(/^\r?\n\r?\n/, "");
          let name = "message";
          const data: string[] = [];
          for (const line of raw.split(/\r?\n/)) {
            if (line.startsWith("event:")) name = line.slice(6).trim();
            else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
          }
          if (!data.length) continue; // 心跳（注释行）
          onEvent({ event: name, data: JSON.parse(data.join("\n")) });
        }
      }
    } catch (e) {
      if (!ctrl.signal.aborted || timer) {
        onEvent({ event: "error", data: { message: e instanceof Error ? e.message : String(e) } });
        onEvent({ event: "done", data: {} });
      }
    } finally {
      clearTimeout(timer);
    }
  })();
  return () => ctrl.abort();
}

export const fmtMs = (ms: number) => (ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${Math.round(ms)}ms`);
export const fmtUsd = (x: number) => `$${x.toFixed(x < 0.01 ? 5 : 3)}`;
export const pct = (x: unknown) => (typeof x === "number" ? `${(x * 100).toFixed(1)}%` : "-");
