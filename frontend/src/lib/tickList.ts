/**
 * Selection rules for the tick-list filters.
 *
 * An empty `selected` array means "All" throughout the app and API, so a list
 * with nothing ticked cannot be sent as a filter. `cleared` holds that state
 * inside the open list only: the report keeps its last filter until a tick.
 */
export interface TickState {
  selected: readonly string[];
  cleared: boolean;
}

/** `selected` is present only when the report's filter should change. */
export interface TickChange {
  cleared: boolean;
  selected?: string[];
}

export const CLEARED_MESSAGE = "Nothing ticked. The report stays as it is until you tick a choice.";

/** A link can select every choice by name, which looks the same as "All". */
const everythingTicked = ({ selected, cleared }: TickState, all: readonly string[]) =>
  !cleared && (selected.length === 0 || all.every((v) => selected.includes(v)));

export function isTicked(state: TickState, value: string): boolean {
  return !state.cleared && (state.selected.length === 0 || state.selected.includes(value));
}

export function bulkLabel(state: TickState, all: readonly string[]): "Unselect all" | "Select all" {
  return everythingTicked(state, all) ? "Unselect all" : "Select all";
}

export function bulkChange(state: TickState, all: readonly string[]): TickChange {
  return everythingTicked(state, all) ? { cleared: true } : { cleared: false, selected: [] };
}

export function toggleChange(state: TickState, value: string, all: readonly string[]): TickChange {
  let next: string[];
  if (state.cleared) next = [value];
  else if (everythingTicked(state, all)) next = all.filter((v) => v !== value);
  else if (state.selected.includes(value)) next = state.selected.filter((v) => v !== value);
  else next = [...state.selected, value];

  // Unticking the last choice must not turn into "All".
  if (next.length === 0) return { cleared: true };
  // Everything ticked again collapses to "All".
  return { cleared: false, selected: all.every((v) => next.includes(v)) ? [] : next };
}
