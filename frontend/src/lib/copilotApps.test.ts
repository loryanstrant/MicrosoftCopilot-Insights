import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { test } from "node:test";
import { copilotAppLogo, copilotAppName, copilotAppOptions } from "./copilotApps.ts";

test("the shared display keeps raw filter values and sorts by the visible name", () => {
  const apps = copilotAppOptions(["M365App", "OfficeCopilotNotebook", "copilotcode", "codechat"]);
  assert.deepEqual(apps.map(({ value, label }) => [value, label]), [
    ["codechat", "Copilot Code"],
    ["copilotcode", "Copilot Code"],
    ["OfficeCopilotNotebook", "Copilot Workspaces"],
    ["M365App", "Microsoft 365 Copilot app"],
  ]);
  assert.equal(copilotAppName("CodeChat"), "Copilot Code");
  assert.equal(copilotAppLogo("CodeChat"), "/logos/copilot.png");
  assert.equal(copilotAppName("Microsoft 365 Copilot"), "Microsoft 365 Copilot app");
  assert.equal(copilotAppName("NewApp"), "NewApp");
  assert.equal(copilotAppLogo("NewApp"), undefined);
});

test("old and new labels use the same bundled icon", () => {
  const aliases = [
    ["OfficeCopilotNotebook", "Copilot Notebooks", "Copilot Workspaces"],
    ["M365App", "Microsoft 365 Copilot", "Microsoft 365 Copilot app"],
    ["copilotcode", "codechat", "Copilot Code"],
    ["Planner", "planner"],
    ["M365AdminCenter", "Microsoft 365 admin center", "Microsoft 365 admin centre"],
    ["Whiteboard", "whiteboard"],
    ["Stream", "stream"],
  ];
  for (const [app, ...others] of aliases) {
    const logo = copilotAppLogo(app);
    assert.ok(logo && existsSync(new URL(`../../public${logo}`, import.meta.url)), app);
    for (const other of others) assert.equal(copilotAppLogo(other), logo);
  }
});


test("admin-centre aliases have friendly names without changing filter values", () => {
  const [option] = copilotAppOptions(["M365AdminCenter"]);
  assert.equal(option.value, "M365AdminCenter");
  assert.equal(option.label, "Microsoft 365 admin centre");
  assert.equal(option.icon, "/logos/microsoft-365-admin.png");
  assert.equal(copilotAppLogo(" codechat "), copilotAppLogo("Copilot Code"));
});


test("Office and Outlook aliases use the canonical names and Edge uses its own logo", () => {
  for (const app of ["Office", "M365App", "M365 Copilot App", "Microsoft 365 Copilot", "Microsoft 365 Copilot app"]) {
    assert.equal(copilotAppName(app), "Microsoft 365 Copilot app");
    assert.equal(copilotAppLogo(app), "/logos/microsoft-365-copilot.svg");
  }
  for (const app of ["OutlookSidePane", "Outlook side pane"]) {
    assert.equal(copilotAppName(app), "Outlook");
    assert.equal(copilotAppLogo(app), copilotAppLogo("Outlook"));
  }
  assert.equal(copilotAppLogo("Edge"), "/logos/edge.png");
  assert.ok(existsSync(new URL("../../public/logos/edge.png", import.meta.url)));
});


test("Researcher is a normal app option with its genuine bundled logo", () => {
  for (const app of ["Researcher", "researcher", "RESEARCHER"]) {
    assert.equal(copilotAppName(app), "Researcher");
    assert.equal(copilotAppLogo(app), "/logos/researcher.png");
  }
  const [option] = copilotAppOptions(["researcher"]);
  assert.deepEqual(option, { value: "researcher", label: "Researcher", icon: "/logos/researcher.png" });
  assert.ok(existsSync(new URL("../../public/logos/researcher.png", import.meta.url)));
});
