// Shared paint references. Every series is a solid colour; the gradients below
// stay available for the charts that want depth on a single filled series.
import { CHART_COLORS } from "../lib/chartStyles";

// Canvas needs resolved colours rather than the CSS variables SVG can inherit.
export function chartTheme(node: HTMLElement) {
  const css = getComputedStyle(node);
  const colour = (key: string) => css.getPropertyValue(`--chart-${key}`).trim();
  return {
    textStyle: { color: colour("text"), fontFamily: css.fontFamily, fontSize: 12 },
    surface: colour("surface"),
    grid: colour("grid"),
  };
}
export { CHART_COLORS, APP_STYLE_INDEX, OTHER_STYLE_INDEX, STYLE_SLOTS, appStyleIndices, seriesFill, styleColor } from "../lib/chartStyles";

// A gradient id for a series index (defs live in <SvgDefs/>, rendered once).
export function gradId(i: number): string {
  return `grad-${i % CHART_COLORS.length}`;
}

export function barGradId(i: number): string {
  return `bargrad-${i % CHART_COLORS.length}`;
}
