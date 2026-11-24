"use client";

import { FileUp, Loader2, ShieldCheck } from "lucide-react";
import { useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { extractText, type Sample, type Tenant } from "@/lib/api";
import { cn } from "@/lib/utils";

const ACCEPT = ".docx,.pdf,.txt";

/**
 * 审查页的起点：录制过的示例合同一键开审（回放模式只能审这些），或者上传 / 粘贴自己的合同。
 * 每张卡片写清楚它演示什么能力，演示时直接挑。
 */
export function StartScreen({
  samples,
  tenants,
  tenant,
  onTenant,
  onPick,
  onStart,
  replay,
}: {
  samples: Sample[];
  tenants: Tenant[];
  tenant: string;
  onTenant: (t: string) => void;
  onPick: (s: Sample) => void;
  onStart: (text: string) => void;
  replay: boolean;
}) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [warnings, setWarnings] = useState<string[]>([]);
  const [drag, setDrag] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const featured = samples.filter((s) => s.recorded || s.label).slice(0, 6);
  const tenantName = tenants.find((t) => t.id === tenant)?.name ?? tenant;

  const upload = async (f: File | undefined) => {
    if (!f) return;
    setBusy(true);
    setError("");
    setWarnings([]);
    try {
      const r = await extractText(f);
      setText(r.text);
      setWarnings([`${r.filename}：${r.chars} 字，识别到 ${r.clauses} 个条款`, ...r.warnings]);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto w-full max-w-4xl space-y-10 px-4 py-10 md:px-8">
        <div className="space-y-2">
          <h1 className="text-2xl font-medium tracking-tight text-balance">签之前，先知道这份合同最坏多花多少钱</h1>
          <p className="max-w-[65ch] text-sm leading-relaxed text-muted-foreground">
            站在我方立场逐条找不利条款，每条意见挂法条或公司规范的原文；能算的风险由规则代码换算成金额，排出谈判优先级。依据核实不了的意见不删，标“转法务复核”。
          </p>
          {replay && (
            <p className="text-xs text-muted-foreground">回放模式：播放录制的真实审查（界面上的耗时和花费是录制时的原值，播放默认 2 倍速），不调用模型，只能审下面这几份。</p>
          )}
        </div>

        {featured.length > 0 && (
          <section className="space-y-3">
            <h2 className="text-xs text-muted-foreground">示例合同（构造）</h2>
            <ul className="grid gap-2 sm:grid-cols-2">
              {featured.map((s) => (
                <li key={s.id}>
                  <button
                    onClick={() => onPick(s)}
                    className="flex h-full w-full flex-col gap-1 rounded-lg border px-4 py-3 text-left transition-colors hover:border-primary/40 hover:bg-accent/50 active:scale-[0.99]"
                  >
                    <span className="text-sm leading-snug">{s.label ?? s.title}</span>
                    <span className="text-xs text-muted-foreground">
                      {s.tag && <span className="text-primary/90">{s.tag} · </span>}
                      我方：{s.our_name || "待确认"}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </section>
        )}

        <section className={cn("space-y-3", replay && "opacity-60")}>
          <h2 className="text-xs text-muted-foreground">用自己的合同{replay && "（需要配置 API key）"}</h2>
          <div
            onDragOver={(e) => {
              e.preventDefault();
              setDrag(true);
            }}
            onDragLeave={() => setDrag(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDrag(false);
              upload(e.dataTransfer.files[0]);
            }}
            className={cn("space-y-3 rounded-lg border border-dashed p-4 transition-colors", drag && "border-primary/60 bg-accent/40")}
          >
            <div className="flex flex-wrap items-center gap-2">
              <Button variant="outline" size="sm" onClick={() => input.current?.click()} disabled={busy}>
                {busy ? <Loader2 className="animate-spin" /> : <FileUp />}
                上传 Word / PDF
              </Button>
              <span className="text-xs text-muted-foreground">或拖进来，或直接粘贴全文（条款以“第一条”“第二条”开头）</span>
              <input ref={input} type="file" accept={ACCEPT} hidden onChange={(e) => upload(e.target.files?.[0])} />
            </div>
            <label className="sr-only" htmlFor="contract">
              合同全文
            </label>
            <textarea
              id="contract"
              value={text}
              maxLength={20000}
              onChange={(e) => setText(e.target.value)}
              placeholder="粘贴合同全文"
              className="h-40 w-full resize-y rounded-md border bg-background p-3 text-sm leading-7 outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/40"
            />
            {error && <p className="text-xs text-destructive">{error}</p>}
            {warnings.map((w) => (
              <p key={w} className="text-xs text-muted-foreground">
                {w}
              </p>
            ))}
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs text-muted-foreground">审查立场</span>
              <Select items={tenants.map((t) => ({ value: t.id, label: t.name }))} value={tenant} onValueChange={(v) => v && onTenant(String(v))}>
                <SelectTrigger size="sm" aria-label="我方公司" className="min-w-56">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {tenants.map((t) => (
                    <SelectItem key={t.id} value={t.id}>
                      {t.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <Button className="ml-auto" size="sm" disabled={!text.trim() || busy} onClick={() => onStart(text)}>
                <ShieldCheck />
                站在{tenantName.replace("（构造）", "")}的立场审查
              </Button>
            </div>
          </div>
        </section>
      </div>
    </div>
  );
}
