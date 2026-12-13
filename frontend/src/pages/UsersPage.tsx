import { useEffect, useId, useMemo, useState } from "react";
import { api } from "../api/client";
import type { DirectoryUser } from "../api/types";
import ChartCard from "../components/ChartCard";
import DataTable, { type Column } from "../components/DataTable";
import ExportButton from "../components/ExportButton";
import { fmtDate } from "../lib/format";
import { eventOnlyActivity } from "../lib/contentAvailability";
import { useReportState } from "../filters/FiltersContext";
import { ReportNavigation, ReportLink } from "../filters/ReportNavigation";

/**
 * The imported tenant directory.
 *
 * Deliberately the whole list in one fetch, filtered in the browser: the
 * question people bring here is "who has a licence and never touches it",
 * which means scanning and filtering rather than paging.
 */
export default function UsersPage() {
  const [users, setUsers] = useState<DirectoryUser[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [licensedOnly, setLicensedOnly] = useReportState("licensed", false);
  const [upnExpanded, setUpnExpanded] = useReportState("expanded", false);
  const tableId = useId();

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const rows = await api<DirectoryUser[]>("/metrics/users");
        if (active) setUsers(rows);
      } catch {
        if (active) setError("We couldn't load the tenant users just now.");
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  const rows = useMemo(
    () => (licensedOnly ? users.filter((u) => u.has_copilot_license) : users),
    [users, licensedOnly],
  );

  const licensed = useMemo(
    () => users.filter((u) => u.has_copilot_license).length,
    [users],
  );

  // Everybody with at least one conversation in any Copilot app. Counted off
  // the whole directory, not the filtered rows, so ticking "Licensed only"
  // does not quietly change what the subtitle is counting.
  const active = useMemo(() => users.filter((u) => u.conversations > 0).length, [users]);
  const eventOnly = users.filter(eventOnlyActivity).length;

  // Company is deliberately not a column: it is the same on every row in a
  // single-tenant directory, and with it the table overflowed at 1600px and
  // pushed Tasks — the thing this page exists to show — off the right edge.
  const columns: Column<DirectoryUser>[] = [
    {
      key: "display_name",
      header: "Name",
      accessor: (u) => u.display_name,
      // Names wrap between words if they must (never mid-word).
      render: (u) => <span className="block min-w-[7rem]">{u.conversations && u.display_name
        ? <ReportLink to="/people-coaching" person={u.user_id}>{u.display_name}</ReportLink>
        : u.display_name || "—"}</span>,
    },
    {
      key: "user_principal_name",
      header: "UPN",
      accessor: (u) => u.user_principal_name,
      render: (u) => (
        <span
          className={upnExpanded ? "block w-96 [overflow-wrap:anywhere]" : "block truncate"}
          title={upnExpanded ? undefined : u.user_principal_name ?? undefined}
        >
          {u.user_principal_name || "—"}
        </span>
      ),
      // Compact mode keeps the original share; expanded mode lets the wider
      // cells size the column inside the table's existing scroll container.
      fill: !upnExpanded,
      fillShare: "w-[16%]",
    },
    {
      key: "job_title",
      header: "Job title",
      accessor: (u) => u.job_title,
      render: (u) => (
        <span className="block truncate" title={u.job_title ?? undefined}>
          {u.job_title || "—"}
        </span>
      ),
      fill: true,
      fillShare: "w-[14%]",
      filter: "select",
    },
    { key: "department", header: "Department", accessor: (u) => u.department, filter: "select" },
    { key: "office_location", header: "Office", accessor: (u) => u.office_location, filter: "select" },
    { key: "country", header: "Country", accessor: (u) => u.country, filter: "select" },
    { key: "manager_name", header: "Manager", accessor: (u) => u.manager_name, filter: "select" },
    {
      key: "has_copilot_license",
      header: "Licence",
      accessor: (u) => (u.has_copilot_license ? "Licensed" : "Not licensed"),
      filter: "select",
      // Shape and word, never colour alone.
      render: (u) => (
        <span className="whitespace-nowrap">
          <span aria-hidden>{u.has_copilot_license ? "● " : "○ "}</span>
          {u.has_copilot_license ? "Licensed" : "Not licensed"}
        </span>
      ),
    },
    {
      key: "conversations",
      header: "Copilot conversations",
      type: "number",
      align: "right",
      accessor: (u) => eventOnlyActivity(u) ? null : u.conversations,
      // The date and the Cowork share sit under the count rather than in
      // columns of their own: two more columns pushed the table past the edge,
      // and these are read with the count anyway, never on their own.
      render: (u) => (
        <span className="block whitespace-nowrap">
          <span className="tabular-nums">{eventOnlyActivity(u) ? "Unavailable" : u.conversations.toLocaleString()}</span>
          {u.last_used_at && (
            <span className="block text-xs text-slate-400 dark:text-slate-500">
              last {fmtDate(u.last_used_at)}
            </span>
          )}
          {u.tasks > 0 && (
            <span className="block text-xs text-slate-400 dark:text-slate-500">
              {u.tasks.toLocaleString()} Cowork
            </span>
          )}
        </span>
      ),
      // A free-text filter on a count helps nobody.
      filterable: false,
    },
    {
      key: "prompts",
      header: "Prompts",
      type: "number",
      align: "right",
      accessor: (u) => eventOnlyActivity(u) ? null : u.prompts,
      render: (u) => (
        <span className="block whitespace-nowrap tabular-nums">
          {eventOnlyActivity(u) ? "Unavailable" : u.prompts.toLocaleString()}
          {eventOnlyActivity(u) && <span className="block whitespace-normal text-xs muted">Activity recorded; prompt count unavailable</span>}
          {u.activity_status === "Observed prompts" && u.content_available_prompts === 0 && <span className="block whitespace-normal text-xs muted">Prompt text not available</span>}
        </span>
      ),
      filterable: false,
    },
  ];

  if (loading) {
    return <div className="text-slate-500 dark:text-slate-400">Loading…</div>;
  }

  return (
    <div>
      <h1 className="text-2xl font-bold text-slate-900 dark:text-slate-100">
        Tenant users
      </h1>
      <p className="mb-5 mt-1 text-sm text-slate-500 dark:text-slate-400">
        Everyone imported from your directory, with how much each person has used
        Copilot. This counts <span className="font-medium">every</span> Copilot app, the
        same as Usage; the Cowork figure is shown under the count so the two pages can be
        read against each other. Filter any column to narrow the list.
      </p>

      <ReportNavigation />
      {error && (
        <div className="card mb-5 p-5 text-sm text-amber-700 dark:text-amber-300">
          {error}
        </div>
      )}

      <ChartCard
        title={`${rows.length.toLocaleString()} users`} info="Everyone in the directory, with whether they hold a Copilot licence and how much they have used Copilot — every app, not Cowork alone. Activity an administrator has marked as a test is left out. Useful for finding licences nobody uses."
        subtitle={`${licensed.toLocaleString()} with a Copilot licence · ${active.toLocaleString()} with verified conversations${eventOnly ? ` · ${eventOnly.toLocaleString()} with activity but no verified prompt count` : ""}`}
        action={
          <div className="flex items-center gap-4">
            <button
              type="button"
              aria-expanded={upnExpanded}
              aria-controls={tableId}
              onClick={() => setUpnExpanded((expanded) => !expanded)}
              className="btn-secondary text-xs focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand-600 dark:focus-visible:outline-brand-400"
            >
              {upnExpanded ? "Collapse UPN column" : "Expand UPN column"}
            </button>
            <label className="flex cursor-pointer items-center gap-2 text-xs text-slate-600 dark:text-slate-300">
              <input
                type="checkbox"
                checked={licensedOnly}
                onChange={(e) => setLicensedOnly(e.target.checked)}
                className="rounded border-slate-300 dark:border-slate-600"
              />
              Licensed only
            </label>
            <ExportButton path="/metrics/users.csv" filename="copilot-tenant-users.csv" />
          </div>
        }
        flush
      >
        <div id={tableId}>
          <DataTable
            columns={columns}
            rows={rows}
            getRowKey={(u) => u.user_id}
            initialSort={{ key: "display_name", dir: "asc" }}
            filterable
            // A directory is long enough that the filter boxes would scroll off
            // the top, which is the difference between the filter row working and
            // being a decoration.
            maxBodyHeight="max(240px, calc(100vh - 20rem))"
            emptyMessage="No users imported yet. Configure the app registration in Settings, then run a collection."
          />
        </div>
      </ChartCard>
    </div>
  );
}
