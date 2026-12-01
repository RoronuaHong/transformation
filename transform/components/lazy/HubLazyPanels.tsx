"use client";

import dynamic from "next/dynamic";

/** 轻量骨架屏：只用内联样式，避免触碰正在改动的 globals.css。 */
function PanelSkeleton({ rows, className }: { rows: number; className?: string }) {
  return (
    <div
      className={className}
      aria-busy="true"
      aria-label="加载中"
      style={{
        width: "100%",
        minHeight: 360,
        padding: 24,
        boxSizing: "border-box",
        display: "flex",
        flexDirection: "column",
        gap: 12,
      }}
    >
      <div
        style={{
          height: 28,
          width: "32%",
          borderRadius: 8,
          background: "rgba(127,127,127,0.18)",
        }}
      />
      <div
        style={{
          height: 14,
          width: "56%",
          borderRadius: 6,
          background: "rgba(127,127,127,0.12)",
        }}
      />
      {Array.from({ length: rows }, (_, i) => (
        <div
          key={i}
          style={{
            height: 64,
            borderRadius: 10,
            background: "rgba(127,127,127,0.10)",
          }}
        />
      ))}
    </div>
  );
}

/** App Router 的 page 是 server component，ssr:false 的 dynamic 必须放在 'use client' 文件里。 */
export const LazyMaterialsHub = dynamic(
  () => import("@/components/MaterialsHub").then((m) => m.MaterialsHub),
  { ssr: false, loading: () => <PanelSkeleton rows={8} className="hub-page" /> },
);

export const LazyHubAgentPanel = dynamic(
  () => import("@/components/HubAgentPanel").then((m) => m.HubAgentPanel),
  { ssr: false, loading: () => <PanelSkeleton rows={5} className="hub-agent-page" /> },
);

export const LazyCrawlerConsole = dynamic(() => import("@/components/CrawlerConsole"), {
  ssr: false,
  loading: () => <PanelSkeleton rows={6} />,
});
