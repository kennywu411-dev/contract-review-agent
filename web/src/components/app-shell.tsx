"use client";

import { ChartColumn, FileCheck2, MessageSquareText, Moon, Sun } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Separator } from "@/components/ui/separator";
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupContent,
  SidebarHeader,
  SidebarInset,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarProvider,
  SidebarRail,
  SidebarTrigger,
  useSidebar,
} from "@/components/ui/sidebar";
import { getJSON } from "@/lib/api";

const NAV = [
  { href: "/", label: "合同审查", icon: FileCheck2 },
  { href: "/ask/", label: "法规问答", icon: MessageSquareText },
  { href: "/eval/", label: "评测", icon: ChartColumn },
];

export type Health = { mode: "replay" | "live"; api_key: boolean };

/** 后端模式：回放（播放录制的真实审查，不调模型）还是实时。 */
export function useHealth() {
  const [h, setH] = useState<Health | null>(null);
  const [down, setDown] = useState(false);
  useEffect(() => {
    getJSON<Health>("/api/health").then(setH).catch(() => setDown(true));
  }, []);
  return { health: h, down };
}

function ThemeToggle() {
  const [dark, setDark] = useState(true);
  useEffect(() => setDark(document.documentElement.classList.contains("dark")), []);
  return (
    <button
      onClick={() => {
        const next = !dark;
        document.documentElement.classList.toggle("dark", next);
        try {
          localStorage.setItem("cra-theme", next ? "dark" : "light");
        } catch {}
        setDark(next);
      }}
      aria-label={dark ? "切换到浅色" : "切换到深色"}
      className="rounded-md p-2 text-sidebar-foreground/70 hover:bg-sidebar-accent hover:text-sidebar-foreground"
    >
      {dark ? <Sun className="size-4" /> : <Moon className="size-4" />}
    </button>
  );
}

function AppSidebar() {
  const path = usePathname();
  const { health, down } = useHealth();
  const { setOpenMobile } = useSidebar();
  const active = (href: string) => path === href || path === href.replace(/\/$/, "");
  return (
    <Sidebar collapsible="icon">
      <SidebarHeader className="h-14 flex-row items-center gap-2 px-4 group-data-[collapsible=icon]:px-2">
        <span className="truncate font-medium tracking-tight group-data-[collapsible=icon]:hidden">合同审查 Agent</span>
        {down ? (
          <Badge variant="destructive" className="group-data-[collapsible=icon]:hidden">
            后端未连接
          </Badge>
        ) : health?.mode === "replay" ? (
          <Badge variant="outline" className="border-primary/40 text-primary group-data-[collapsible=icon]:hidden">
            回放
          </Badge>
        ) : null}
      </SidebarHeader>
      <SidebarContent>
        <SidebarGroup>
          <SidebarGroupContent>
            <SidebarMenu>
              {NAV.map((n) => (
                <SidebarMenuItem key={n.href}>
                  <SidebarMenuButton
                    tooltip={n.label}
                    isActive={active(n.href)}
                    render={<Link href={n.href} onClick={() => setOpenMobile(false)} />}
                  >
                    <n.icon />
                    <span>{n.label}</span>
                  </SidebarMenuButton>
                </SidebarMenuItem>
              ))}
            </SidebarMenu>
          </SidebarGroupContent>
        </SidebarGroup>
      </SidebarContent>
      <SidebarFooter className="flex-row items-center justify-end px-2">
        <ThemeToggle />
      </SidebarFooter>
      <SidebarRail />
    </Sidebar>
  );
}

/**
 * 全站外壳：左侧导航（可收成图标栏，手机上是抽屉），右侧页面。
 * 审查页是三栏工作区，默认收起导航把宽度让给合同和意见。
 */
export function AppShell({
  title,
  actions,
  children,
  defaultOpen = true,
}: {
  title: React.ReactNode;
  actions?: React.ReactNode;
  children: React.ReactNode;
  defaultOpen?: boolean;
}) {
  return (
    <SidebarProvider defaultOpen={defaultOpen}>
      <AppSidebar />
      <SidebarInset className="h-dvh min-w-0 overflow-hidden">
        <header className="flex h-14 shrink-0 items-center gap-2 border-b px-3 md:px-4">
          <SidebarTrigger aria-label="展开或收起侧栏" />
          <Separator orientation="vertical" className="mx-1 h-4" />
          <div className="min-w-0 flex-1 truncate text-sm">{title}</div>
          {actions}
        </header>
        <div className="flex min-h-0 flex-1 flex-col">{children}</div>
      </SidebarInset>
    </SidebarProvider>
  );
}
