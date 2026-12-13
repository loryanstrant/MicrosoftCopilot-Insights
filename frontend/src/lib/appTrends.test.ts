import assert from "node:assert/strict";
import test from "node:test";
import type { AppTrendReport } from "../api/types";
import { appTrendPanels } from "./appTrends.ts";

import { copilotAppName } from "./copilotApps.ts";

const coverage = (month: string, state: "complete" | "unverified", selection_partial = false) => ({
  month, state, selection_partial, people: 1, covered: Number(state === "complete"),
  partial: 0, unverified: Number(state === "unverified"),
});
const word = (month: string, prompts: number) => ({ month, app_name: "Word", prompts, conversations: 1 });

test("a conversation spanning two months counts once for the selection", () => {
  const report = {
    rows: [word("2026-01", 2), word("2026-02", 3)],
    apps: [{ app_name: "Word", prompts: 5, conversations: 1 }],
    monthly_coverage: [coverage("2026-01", "complete"), coverage("2026-02", "complete")],
  };
  const [panel] = appTrendPanels(report, "conversations", "usage");
  assert.equal(panel.total, 1);
  assert.deepEqual(panel.points.map(p => p.conversations), [1, 1]);
  assert.equal(appTrendPanels(report, "prompts", "usage")[0].total, 5);
});

test("friendly app names set the display order without changing the app values or totals", () => {
  assert.equal(copilotAppName("copilotcode"), "Copilot Code");
  assert.equal(copilotAppName("OfficeCopilotNotebook"), "Copilot Workspaces");
  assert.equal(copilotAppName("Copilot Notebooks"), "Copilot Workspaces");
  assert.equal(copilotAppName("M365App"), "Microsoft 365 Copilot app");
  assert.equal(copilotAppName("UnrecognisedApp"), "UnrecognisedApp");
  const report: AppTrendReport = {
    rows: ["M365App", "Loop", "OfficeCopilotNotebook", "copilotcode"].map((app_name) => ({
      app_name, month: "2026-11", prompts: 2, conversations: 1,
    })),
    monthly_coverage: [coverage("2026-11", "complete")],
  };
  const panels = appTrendPanels(report, "prompts", "name");
  assert.deepEqual(panels.map((p) => p.app), ["copilotcode", "OfficeCopilotNotebook", "Loop", "M365App"]);
  assert.deepEqual(panels.map((p) => p.total), [2, 2, 2, 2]);
});

test("isolated observations get a visible bar without filling unknown months", () => {
  const report: AppTrendReport = {
    rows: [word("2026-02", 5), word("2026-04", 8), word("2026-05", 9)],
    monthly_coverage: [1, 2, 3, 4, 5].map((m) => coverage(`2026-0${m}`, "unverified")),
  };
  const [panel] = appTrendPanels(report, "prompts", "usage");
  assert.deepEqual(panel.points.map((p) => p.prompts), [null, 5, null, 8, 9]);
  assert.deepEqual(panel.points.map((p) => p.isolatedPrompts), [null, 5, null, null, null]);
  assert.deepEqual(panel.points.map((p) => p.isolatedConversations), [null, 1, null, null, null]);
  assert.equal(panel.total, 22);
});

test("unknown and partial selections are not fitted; verified zero still counts", () => {
  const report: AppTrendReport = {
    rows: [word("2026-02", 40), word("2026-03", 8), word("2026-04", 40)],
    monthly_coverage: [coverage("2026-01", "complete"), coverage("2026-02", "unverified"),
      coverage("2026-03", "complete"), coverage("2026-04", "complete", true)],
  };
  const [panel] = appTrendPanels(report, "prompts", "usage");
  assert.deepEqual(panel.points.map((p) => p.prompts), [0, 40, 8, 40]);
  assert.deepEqual(panel.points.map((p) => p.trend), [0, null, 8, null]);
  assert.ok(panel.points.every((p) => p.isolatedPrompts === null));
});
