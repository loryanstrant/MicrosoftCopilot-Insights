// Table columns shared by the pages that count every Copilot app — Usage,
// Where it's used and Leaderboards. One shape for a group and one for a person,
// so the same figure cannot be headed two different things on two pages.
import { type Column } from "../components/DataTable";
import type { RollupRow, UsagePeople } from "../api/types";
import { fmtDate, num1, sharePct } from "./format";

/** The table for a group rollup — one shape, used by every page that has one.
 *
 *  Where it's used shows offices and countries this way, and Leaderboards shows
 *  departments, offices and managers. They are the same question asked of a
 *  different directory field (`api/usage.py::rollup`), so they get the same
 *  columns in the same order rather than five tables that nearly agree. The CSV
 *  export matches, column for column (`api/leaderboards.py::rollup_csv`).
 *
 *  `key` is the field holding the group's name, which differs per table, and
 *  `header` is what that first column is called. */
export function rollupColumns<Key extends string>(
  key: Key,
  header: string,
): Column<RollupRow<Key>>[] {
  return [
    { key, header, fill: true, accessor: (r) => r[key] },
    {
      key: "people",
      header: "People",
      type: "number",
      align: "right",
      accessor: (r) => r.people,
      filterable: false,
    },
    {
      key: "licensed",
      header: "Licence holders",
      type: "number",
      align: "right",
      accessor: (r) => r.licensed,
      filterable: false,
    },
    {
      key: "adoption_pct",
      header: "Adoption",
      type: "number",
      // Sorted on the figure, shown as a percentage. A group holding no
      // licence has no adoption to show, and -1 keeps it below 0% rather than
      // sorting it alongside a group that has licences nobody used.
      align: "right",
      accessor: (r) => r.adoption_pct ?? -1,
      render: (r) => sharePct(r.adoption_pct),
      filterable: false,
    },
    {
      key: "conversations",
      header: "Conversations",
      type: "number",
      align: "right",
      accessor: (r) => r.conversations,
      filterable: false,
    },
    {
      key: "conversations_per_person",
      header: "Per person",
      type: "number",
      align: "right",
      accessor: (r) => r.conversations_per_person ?? 0,
      render: (r) => num1(r.conversations_per_person),
      filterable: false,
    },
    {
      key: "prompts",
      header: "Prompts",
      type: "number",
      align: "right",
      accessor: (r) => r.prompts,
      filterable: false,
    },
    {
      key: "apps_used",
      header: "Apps used",
      type: "number",
      align: "right",
      accessor: (r) => r.apps_used,
      filterable: false,
    },
    {
      key: "last_used_at",
      header: "Last used",
      type: "date",
      align: "right",
      accessor: (r) => r.last_used_at ?? "",
      // The day, not the minute, and on one line: with the time in it the
      // column wraps and makes every row three rows tall.
      render: (r) => <span className="whitespace-nowrap">{fmtDate(r.last_used_at)}</span>,
      filterable: false,
    },
  ];
}

/** What a rollup table says under its heading, in the same words everywhere. */
export const ROLLUP_SUBTITLE =
  "Busiest first. A group holding licences that used nothing is still a row, with zeros in it — " +
  "that is the row worth finding. Adoption is the share of that group's licence holders who used any Copilot app.";

type PersonRow = UsagePeople["rows"][number];

/** One person's use across every Copilot app.
 *
 *  The Usage page's own table and the Leaderboards people board are the same
 *  rows from the same reader (`api/usage.py::usage_people`), so they are the
 *  same columns. */
export const personColumns: Column<PersonRow>[] = [
  { key: "name", header: "Person", fill: true, accessor: (r) => r.name },
  { key: "department", header: "Department", accessor: (r) => r.department ?? "", filter: "select" },
  { key: "country", header: "Country", accessor: (r) => r.country ?? "", filter: "select" },
  { key: "conversations", header: "Conversations", type: "number", align: "right", accessor: (r) => r.conversations, filterable: false },
  { key: "prompts", header: "Prompts", type: "number", align: "right", accessor: (r) => r.prompts, filterable: false },
  { key: "apps_used", header: "Apps used", type: "number", align: "right", accessor: (r) => r.apps_used, filterable: false },
  { key: "active_days", header: "Active days", type: "number", align: "right", accessor: (r) => r.active_days, filterable: false },
  {
    key: "cowork_conversations",
    header: "Cowork tasks",
    type: "number",
    align: "right",
    accessor: (r) => r.cowork_conversations,
    filterable: false,
  },
  {
    key: "last_used_at",
    header: "Last used",
    type: "date",
    align: "right",
    accessor: (r) => r.last_used_at ?? "",
    // The day, not the minute, and kept on one line. With the time in it the
    // column wrapped onto four lines and made every row three rows tall — and
    // nobody reads a Copilot adoption table to find out it was 5:42 pm.
    render: (r) => <span className="whitespace-nowrap">{fmtDate(r.last_used_at)}</span>,
    filterable: false,
  },
];
