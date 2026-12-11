import { useEffect, useRef } from "react";
import { SunburstChart } from "echarts/charts";
import { TooltipComponent } from "echarts/components";
import { init, use } from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { copilotAppName } from "../lib/copilotApps";
import { useTheme } from "../theme/ThemeContext";
import type { LocationCount, LocationMeasure } from "./LocationCharts";

// The Reporter's click-to-drill sunburst is not a Recharts chart type.
use([SunburstChart, TooltipComponent, CanvasRenderer]);

export default function LocationSunburst({ rows, measure, colors }: {
  rows: (LocationCount & { chat_type: string })[];
  measure: LocationMeasure;
  colors: readonly string[];
}) {
  const ref = useRef<HTMLDivElement>(null);
  const { theme } = useTheme();

  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    const chart = init(node);
    const apps = new Map<string, { name: string; value: number }[]>();
    for (const row of rows) {
      let children = apps.get(row.name);
      if (!children) apps.set(row.name, children = []);
      children.push({ name: row.chat_type, value: row[measure] });
    }
    chart.setOption({
      textStyle: { color: theme === "dark" ? "#94a3b8" : "#475569", fontFamily: "inherit" },
      tooltip: {
        trigger: "item",
        // Render app names as text, not interpolated HTML.
        renderMode: "richText",
        formatter: "{b}: {c}",
      },
      series: [{
        type: "sunburst",
        radius: [0, "92%"],
        data: [...apps].map(([name, children], i) => ({ id: name, name: copilotAppName(name), children, itemStyle: { color: colors[i % colors.length] } })),
        emphasis: { focus: "ancestor" },
        levels: [
          {},
          { r0: "0%", r: "55%", label: { rotate: "tangential", fontSize: 11 } },
          { r0: "55%", r: "80%", label: { fontSize: 10 } },
        ],
        itemStyle: { borderWidth: 2, borderColor: "rgba(255,255,255,0.25)" },
      }],
      animation: !window.matchMedia("(prefers-reduced-motion: reduce)").matches,
    });
    const observer = new ResizeObserver(() => chart.resize());
    observer.observe(node);
    return () => { observer.disconnect(); chart.dispose(); };
  }, [rows, measure, colors, theme]);

  return <div aria-hidden="true" ref={ref} style={{ width: "100%", height: 340 }} />;
}
