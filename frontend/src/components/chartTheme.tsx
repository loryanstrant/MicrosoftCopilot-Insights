// Shared paint references. Every series is a solid colour; the gradients below
// stay available for the charts that want depth on a single filled series.
import { CHART_COLORS } from "../lib/chartStyles";
export { CHART_COLORS, APP_STYLE_INDEX, OTHER_STYLE_INDEX, STYLE_SLOTS, appStyleIndices, seriesFill, styleColor } from "../lib/chartStyles";

// A gradient id for a series index (defs live in <SvgDefs/>, rendered once).
export function gradId(i: number): string {
  return `grad-${i % CHART_COLORS.length}`;
}

export function barGradId(i: number): string {
  return `bargrad-${i % CHART_COLORS.length}`;
}
