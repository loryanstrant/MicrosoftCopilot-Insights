import { useEffect, useRef } from "react";
import { SunburstChart } from "echarts/charts";
import { TooltipComponent } from "echarts/components";
import { init, use } from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { copilotAppName } from "../lib/copilotApps";
import { useTheme } from "../theme/ThemeContext";
import { appStyleIndices, chartTheme, CHART_COLORS, styleColor } from "./chartTheme";
import type { LocationCount, LocationMeasure } from "./LocationCharts";

// The Reporter's click-to-drill sunburst is not a Recharts chart type.
use([SunburstChart, TooltipComponent, CanvasRenderer]);

export default function LocationSunburst({ rows, measure }: {
  rows: (LocationCount & { chat_type: string })[];
  measure: LocationMeasure;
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
    const names = [...apps.keys()].map(copilotAppName);
    const indices = appStyleIndices(names, names);
    const { surface, textStyle, grid } = chartTheme(node);
    chart.setOption({
      textStyle,
      darkMode: theme === "dark",
      tooltip: {
        trigger: "item",
        confine: true,
        textStyle,
        borderColor: grid,
        backgroundColor: surface,
        // Render app names as text, not interpolated HTML.
        renderMode: "richText",
        formatter: `{b}: {c} ${measure}`,
      },
      series: [{
        type: "sunburst",
        radius: [0, "92%"],
        data: [...apps].map(([id, children], i) => {
          const name = names[i];
          const slot = indices.get(name) ?? -1;
          return { id, name, children, itemStyle: { color: slot < 0 ? CHART_COLORS[i % CHART_COLORS.length] : styleColor(slot) } };
        }),
        label: { minAngle: 14, fontSize: 12, color: textStyle.color, backgroundColor: surface, padding: 2 },
        labelLayout: { hideOverlap: true },
        emphasis: { focus: "ancestor" },
        levels: [
          {},
          { r0: "0%", r: "55%", label: { rotate: "tangential" } },
          { r0: "55%", r: "90%" },
        ],
        itemStyle: { borderWidth: 2, borderColor: surface },
      }],
      animation: !window.matchMedia("(prefers-reduced-motion: reduce)").matches,
    });
    const observer = new ResizeObserver(() => chart.resize());
    observer.observe(node);
    return () => { observer.disconnect(); chart.dispose(); };
  }, [rows, measure, theme]);

  return <div aria-hidden="true" ref={ref} className="aspect-square max-h-80 w-full" />;
}
