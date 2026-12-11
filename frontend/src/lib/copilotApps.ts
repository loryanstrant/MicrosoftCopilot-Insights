// Change the display only; keep the recorded app value for grouping and filters.
const DISPLAY_NAMES = new Map([
  ["researcher", "Researcher"],
  ["codechat", "Copilot Code"],
  ["copilotcode", "Copilot Code"],
  ["officecopilotnotebook", "Copilot Workspaces"],
  ["copilot notebooks", "Copilot Workspaces"],
  ["office", "Microsoft 365 Copilot app"],
  ["m365app", "Microsoft 365 Copilot app"],
  ["m365 copilot app", "Microsoft 365 Copilot app"],
  ["microsoft 365 copilot", "Microsoft 365 Copilot app"],
  ["microsoft 365 copilot app", "Microsoft 365 Copilot app"],
  ["outlooksidepane", "Outlook"],
  ["outlook side pane", "Outlook"],
  ["m365admincenter", "Microsoft 365 admin centre"],
  ["microsoft 365 admin center", "Microsoft 365 admin centre"],
]);

export function copilotAppName(app: string): string {
  return DISPLAY_NAMES.get(app.trim().toLowerCase()) ?? app;
}

const LOGOS = new Map([
  ["researcher", "researcher.png"],
  ["copilot code", "copilot.png"], ["copilot chat", "copilot.png"], ["copilot chat (web)", "copilot.png"], ["copilot tasks", "copilot.png"],
  ["copilot workspaces", "copilot-notebooks.svg"], ["microsoft 365 copilot app", "microsoft-365-copilot.svg"], ["edge", "edge.png"],
  ["cowork", "cowork.png"], ["excel", "excel.png"], ["forms", "forms.png"], ["loop", "loop.png"],
  ["onedrive", "onedrive.png"], ["onenote", "onenote.png"], ["outlook", "outlook.png"],
  ["planner", "planner.png"], ["microsoft 365 admin centre", "microsoft-365-admin.png"],
  ["powerpoint", "powerpoint.png"], ["sharepoint", "sharepoint.png"], ["stream", "stream.png"],
  ["teams", "teams.png"], ["viva engage", "vivaengage.png"], ["whiteboard", "whiteboard.png"], ["word", "word.png"],
]);

export function copilotAppLogo(app: string): string | undefined {
  const logo = LOGOS.get(copilotAppName(app).toLowerCase());
  return logo ? `/logos/${logo}` : undefined;
}

export function copilotAppOptions(apps: readonly string[]) {
  return apps.map((value) => ({ value, label: copilotAppName(value), icon: copilotAppLogo(value) }))
    .sort((a, b) => a.label.localeCompare(b.label) || a.value.localeCompare(b.value));
}
