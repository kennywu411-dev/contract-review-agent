import { AppShell } from "@/components/app-shell";
import { CostView } from "@/components/cost-view";

export default function CostPage() {
  return (
    <AppShell title="成本与延迟">
      <main className="mx-auto w-full max-w-6xl overflow-y-auto px-4 py-6">
        <CostView />
      </main>
    </AppShell>
  );
}
