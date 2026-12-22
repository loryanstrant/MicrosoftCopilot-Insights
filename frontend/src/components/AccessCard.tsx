// Settings → Who can see what: the five access groups, and the one access
// number an administrator controls (docs/specs/access-model.md).
//
// The five group fields used to sit buried in the Microsoft Graph card, each
// explained by its own long hint. They are a table of roles, so they are shown
// as one: label, what the role sees, and the group that grants it, aligned down
// every row. The copy here is the spec's, as written — it is the copy, not a
// summary of it.
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { api, ApiError } from "../api/client";
import type { AppConfig, GroupTestRole, GroupTestRow, TestGroupsOut } from "../api/types";
import { isObjectIdOrBlank, OBJECT_ID_MESSAGE } from "../lib/objectId";

type Banner = { kind: "ok" | "info" | "error"; text: string };

function bannerClass(kind: Banner["kind"]): string {
  return kind === "ok"
    ? "bg-emerald-50 text-emerald-800 dark:bg-emerald-900/20 dark:text-emerald-300"
    : kind === "error"
      ? "bg-red-50 text-red-800 dark:bg-red-900/20 dark:text-red-300"
      : "bg-amber-50 text-amber-800 dark:bg-amber-900/20 dark:text-amber-300";
}

const MIN_GROUP_FLOOR = 3;
const MIN_GROUP_CEILING = 50;
const MIN_GROUP_DEFAULT = 5;
/** The spec's wording, refused in the field before the form is submitted. */
const RANGE_MESSAGE = "Enter a number between 3 and 50.";

type GroupField =
  | "report_access_group_id"
  | "exec_view_group_id"
  | "org_view_group_id"
  | "prompt_reader_group_id"
  | "admin_group_id";

interface Role {
  role: GroupTestRole;
  field: GroupField;
  label: string;
  sub: string;
  /** Report access is the one row where blank is a legitimate, common setting,
   *  so the field says so rather than just looking unset. */
  placeholder?: string;
  /** What a blank group means here. For the four restricting rows it is a true
   *  statement about access, not a failure. */
  blank: string;
  /** The newest and most sensitive of the five. Decoration only: the row still
   *  says what it does with the band and the chip removed. */
  highlight?: boolean;
  describe: (minGroup: number) => ReactNode;
}

/** The five roles in the spec's order, with the spec's descriptions. */
const ROLES: Role[] = [
  {
    role: "report_access",
    field: "report_access_group_id",
    label: "Report access",
    sub: "The front door",
    placeholder: "All employees (blank)",
    blank: "○ Blank — anyone can sign in",
    describe: () => (
      <>
        Can sign in and see <strong>Your coaching</strong>: their own conversations, scores
        and credits, and how they compare.
      </>
    ),
  },
  {
    role: "exec_view",
    field: "exec_view_group_id",
    label: "Executive view",
    sub: "Names nobody",
    blank: "○ Blank — admits nobody",
    // The number, not the words "the minimum group size": it is a setting on
    // this same card, so the row reads the live value.
    describe: (minGroup) => (
      <>
        Overview, adoption and cost summary. Departments under {minGroup} people are folded;
        no person filters.
      </>
    ),
  },
  {
    role: "org_view",
    field: "org_view_group_id",
    label: "Organisation view",
    sub: "Named people, no text",
    blank: "○ Blank — admits nobody",
    describe: () => (
      <>
        Every organisation page, by person: scores, use cases, classifications, coaching
        summaries. <strong>Not</strong> the prompts people typed.
      </>
    ),
  },
  {
    role: "prompt_reader",
    field: "prompt_reader_group_id",
    label: "Prompt reader",
    sub: "The most sensitive",
    blank: "○ Blank — admits nobody",
    highlight: true,
    describe: () => (
      <>
        Adds the prompts people typed on organisation pages, and searching their text.
        Needs organisation view as well. Keep this group small.
      </>
    ),
  },
  {
    role: "admin",
    field: "admin_group_id",
    label: "Administrator",
    sub: "Runs the app, sees no data",
    blank: "○ Blank — admits nobody",
    describe: () => (
      <>Settings, runs, backfill. No reporting data unless also in a group above.</>
    ),
  },
];

/** The three columns, as one template so they line up down every row. Below
 *  `lg` the row stacks: label, description, then the full-width input. */
const ROW_GRID = "grid gap-x-6 gap-y-2 lg:grid-cols-[13rem_minmax(0,1fr)_18rem] lg:items-start";

const EMPTY_GROUPS: Record<GroupField, string> = {
  report_access_group_id: "",
  exec_view_group_id: "",
  org_view_group_id: "",
  prompt_reader_group_id: "",
  admin_group_id: "",
};

/** Field names as this card labels them, so a server-side rejection can say
 *  which row it was about. */
const FIELD_LABELS: Record<string, string> = {
  report_access_group_id: "Report access",
  exec_view_group_id: "Executive view",
  org_view_group_id: "Organisation view",
  prompt_reader_group_id: "Prompt reader",
  admin_group_id: "Administrator",
  min_group_size: "Smallest group we'll report on",
};

/** The server's failure as one line, naming the field where the server named
 *  one. A 422 carries a list of `{loc, msg}`, which `api` hands over as JSON
 *  inside the error message; anything else is already a sentence. */
function saveFailure(err: unknown): string {
  const raw = err instanceof ApiError ? err.message : "try again.";
  try {
    const parsed = JSON.parse(raw);
    if (Array.isArray(parsed)) {
      const named = parsed
        .map((e) => {
          const loc = Array.isArray(e?.loc) ? String(e.loc[e.loc.length - 1]) : null;
          const label = loc ? FIELD_LABELS[loc] ?? loc : null;
          return label ? `${label}: ${e?.msg ?? "not accepted"}` : e?.msg;
        })
        .filter(Boolean);
      if (named.length) return named.join("; ");
    }
  } catch {
    /* a plain sentence, which is the common case */
  }
  return raw;
}

type Saved = { groups: Record<GroupField, string>; minGroup: number };

/** Whether the form says something different from what the server has. Both
 *  sides are trimmed: a save sends trimmed values, so trailing space in a
 *  stored group is not a difference the reader can act on — and comparing one
 *  trimmed side against one untrimmed one would report a pristine form as
 *  edited for ever. */
function isDirty(groups: Record<GroupField, string>, minGroup: string, saved: Saved): boolean {
  return (
    minGroup.trim() !== String(saved.minGroup) ||
    ROLES.some((r) => groups[r.field].trim() !== saved.groups[r.field].trim())
  );
}

/** A plain-English line for a failed check, for the states where the server
 *  sent none. Never a raw error code on its own. */
const FALLBACK_DETAIL: Record<string, string> = {
  not_found: "We couldn't find a group with that object ID.",
  no_permission: "We don't have permission to read groups. Check the directory permission in setup.",
  error: "The check couldn't run. Try again.",
};

export default function AccessCard() {
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [groups, setGroups] = useState<Record<GroupField, string>>(EMPTY_GROUPS);
  const [minGroup, setMinGroup] = useState(String(MIN_GROUP_DEFAULT));
  // What the server last told us, so the card can tell "typed here" from
  // "saved" — the group test reads the saved configuration, not this form.
  const [saved, setSaved] = useState<Saved>({
    groups: EMPTY_GROUPS,
    minGroup: MIN_GROUP_DEFAULT,
  });
  const [note, setNote] = useState<Banner | null>(null);
  const [results, setResults] = useState<Partial<Record<GroupTestRole, GroupTestRow>> | null>(null);

  function apply(cfg: AppConfig) {
    const next: Record<GroupField, string> = {
      report_access_group_id: cfg.report_access_group_id ?? "",
      exec_view_group_id: cfg.exec_view_group_id ?? "",
      org_view_group_id: cfg.org_view_group_id ?? "",
      prompt_reader_group_id: cfg.prompt_reader_group_id ?? "",
      admin_group_id: cfg.admin_group_id ?? "",
    };
    const min = cfg.min_group_size ?? MIN_GROUP_DEFAULT;
    setGroups(next);
    setMinGroup(String(min));
    setSaved({ groups: next, minGroup: min });
  }

  function setGroup(field: GroupField, value: string) {
    setGroups((cur) => {
      const next = { ...cur };
      next[field] = value;
      return next;
    });
  }

  async function load() {
    setLoading(true);
    setLoadError(null);
    try {
      apply(await api<AppConfig>("/admin/config"));
    } catch (err) {
      setLoadError(err instanceof ApiError ? err.message : "the settings could not be read.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    load();
  }, []);

  const trimmed = minGroup.trim();
  const minGroupValid =
    /^\d+$/.test(trimmed) &&
    Number(trimmed) >= MIN_GROUP_FLOOR &&
    Number(trimmed) <= MIN_GROUP_CEILING;
  // The executive row names the live number. While the field is being edited
  // into a value it doesn't accept, that is still the saved one.
  const liveMinGroup = minGroupValid ? Number(trimmed) : saved.minGroup;
  const dirty = isDirty(groups, minGroup, saved);
  // The group check takes seconds against a real directory, and the form stays
  // editable while it runs. Whether the results describe what is on screen is
  // therefore a question about the form as it is when the answer lands, not as
  // it was when the button was pressed.
  const dirtyNow = useRef(dirty);
  dirtyNow.current = dirty;

  const badGroups = ROLES.filter((r) => !isObjectIdOrBlank(groups[r.field]));

  async function onSave(e: FormEvent) {
    e.preventDefault();
    if (badGroups.length) {
      // The five are saved together, so one bad box holds back the rest: say
      // which. A name saved by an older version lands here too.
      const names = badGroups.map((r) => r.label).join(", ");
      setNote({
        kind: "error",
        text: `○ Not saved — ${names}: enter the group's object ID, not its name.`,
      });
      return;
    }
    if (!minGroupValid) {
      // Refused in the field; the message is already beside it, so the note
      // only says why nothing was sent.
      setNote({ kind: "error", text: `○ Not saved — ${RANGE_MESSAGE}` });
      return;
    }
    setSaving(true);
    setNote(null);
    try {
      const cfg = await api<AppConfig>("/admin/config", {
        method: "PUT",
        body: JSON.stringify({
          report_access_group_id: groups.report_access_group_id.trim(),
          exec_view_group_id: groups.exec_view_group_id.trim(),
          org_view_group_id: groups.org_view_group_id.trim(),
          prompt_reader_group_id: groups.prompt_reader_group_id.trim(),
          admin_group_id: groups.admin_group_id.trim(),
          min_group_size: Number(trimmed),
        }),
      });
      apply(cfg);
      // Any earlier results described the groups as they were saved before
      // this, so they are no longer about what is on screen.
      setResults(null);
      setNote({ kind: "ok", text: "● Saved. Membership is checked on the next request." });
    } catch (err) {
      // Nothing is cleared: what was typed stays on screen to be corrected.
      setNote({ kind: "error", text: `○ Not saved — ${saveFailure(err)}` });
    } finally {
      setSaving(false);
    }
  }

  async function onTest() {
    setTesting(true);
    setResults(null);
    setNote(null);
    try {
      const res = await api<TestGroupsOut>("/admin/test-groups", { method: "POST" });
      const byRole: Partial<Record<GroupTestRole, GroupTestRow>> = {};
      for (const row of res.rows) byRole[row.role] = row;
      setResults(byRole);
      setNote(
        dirtyNow.current
          ? {
              kind: "info",
              text:
                "◐ Checked the groups as they are saved. What you have typed here since was " +
                "not tested — save first to test that.",
            }
          : { kind: "ok", text: "● Checked. Each group's result is beside its own field." },
      );
    } catch (err) {
      setNote({
        kind: "error",
        text: `○ The check couldn't run — ${err instanceof ApiError ? err.message : "try again."}`,
      });
    } finally {
      setTesting(false);
    }
  }

  if (loading) return <AccessCardSkeleton />;

  if (loadError) {
    return (
      <div className="card space-y-3 p-6">
        <h2 className="text-lg font-semibold">Who can see what</h2>
        <p className="text-sm text-slate-600 dark:text-slate-300">
          ○ We couldn&rsquo;t read the access settings — {loadError} Nobody&rsquo;s access has
          changed. Try again; if it keeps failing, check the app can reach its database and
          look at Run history.
        </p>
        <button type="button" className="btn-secondary" onClick={load}>
          Try again
        </button>
      </div>
    );
  }

  return (
    <form onSubmit={onSave} className="card space-y-5 p-6">
      <div>
        <h2 className="text-lg font-semibold">Who can see what</h2>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          Each group only adds access. A blank group admits nobody, except{" "}
          <strong>Report access</strong>, where blank means anyone in your organisation can
          sign in. Membership is checked on every request.
        </p>
        <p className="mt-2 text-sm text-slate-500 dark:text-slate-400">
          Every box needs the group&rsquo;s <strong>object ID</strong>, not its name. To find it,
          open the Microsoft Entra admin centre, choose Groups, open the group, and copy{" "}
          <strong>Object ID</strong> from its Overview page.
        </p>
      </div>

      <div>
        {ROLES.map((r, i) => {
          // The band separates the highlighted row by itself; a rule against it
          // would read as a second, competing divider.
          const rule = i > 0 && !r.highlight && !ROLES[i - 1].highlight;
          const inputId = `access-${r.role}`;
          const valid = isObjectIdOrBlank(groups[r.field]);
          return (
            <div
              key={r.role}
              className={`${ROW_GRID} ${rule ? "border-t border-slate-100 dark:border-slate-700/60" : ""} ${
                r.highlight
                  ? "my-1 rounded-lg bg-amber-50 px-4 py-5 dark:bg-amber-900/20"
                  : "px-4 py-4"
              }`}
            >
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <label
                    htmlFor={inputId}
                    className="text-sm font-semibold text-slate-800 dark:text-slate-100"
                  >
                    {r.label}
                  </label>
                  {r.highlight && (
                    <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-semibold tracking-wide text-amber-800 dark:bg-amber-900/40 dark:text-amber-200">
                      NEW
                    </span>
                  )}
                </div>
                <p className="mt-0.5 text-xs text-slate-400 dark:text-slate-500">{r.sub}</p>
              </div>

              <p className="text-sm text-slate-600 dark:text-slate-300">
                {r.describe(liveMinGroup)}
              </p>

              <div>
                <input
                  id={inputId}
                  value={groups[r.field]}
                  onChange={(e) => setGroup(r.field, e.target.value)}
                  placeholder={r.placeholder ?? "Object ID"}
                  disabled={saving}
                  aria-invalid={!valid}
                  aria-describedby={valid ? undefined : `${inputId}-error`}
                  className="input"
                />
                {valid ? (
                  <ResultLine role={r} result={results?.[r.role]} testing={testing} />
                ) : (
                  <p
                    id={`${inputId}-error`}
                    role="alert"
                    className="mt-1 text-xs font-medium text-red-700 dark:text-red-400"
                  >
                    ○ {OBJECT_ID_MESSAGE}
                  </p>
                )}
              </div>
            </div>
          );
        })}
      </div>

      <div className={`${ROW_GRID} border-t border-slate-100 px-4 pt-5 dark:border-slate-700/60`}>
        <label
          htmlFor="min-group-size"
          className="text-sm font-semibold text-slate-800 dark:text-slate-100"
        >
          Smallest group we&rsquo;ll report on
        </label>
        <p className="text-sm text-slate-600 dark:text-slate-300">
          Departments smaller than this are grouped together, so one person&rsquo;s figures
          can&rsquo;t be picked out. It also decides when we can show you how your team
          compares.
        </p>
        <div>
          <input
            id="min-group-size"
            type="number"
            min={MIN_GROUP_FLOOR}
            max={MIN_GROUP_CEILING}
            step={1}
            value={minGroup}
            onChange={(e) => setMinGroup(e.target.value)}
            disabled={saving}
            aria-invalid={!minGroupValid}
            aria-describedby={minGroupValid ? undefined : "min-group-size-error"}
            className="input w-28"
          />
          {!minGroupValid && (
            <p
              id="min-group-size-error"
              role="alert"
              className="mt-1 text-xs font-medium text-red-700 dark:text-red-400"
            >
              {RANGE_MESSAGE}
            </p>
          )}
        </div>
      </div>

      {/* Stacked and full-width where they don't fit side by side, so neither
          button is ever off the edge of a narrow screen. */}
      <div className="flex flex-col gap-3 px-4 sm:flex-row sm:flex-wrap">
        <button type="submit" disabled={saving} className="btn-primary">
          {saving ? "Saving…" : "Save"}
        </button>
        <button type="button" onClick={onTest} disabled={testing} className="btn-secondary">
          {testing ? "◐ Checking…" : "Test groups"}
        </button>
      </div>

      {note && (
        <div role="status" className={`mx-4 rounded-lg px-4 py-3 text-sm ${bannerClass(note.kind)}`}>
          {note.text}
        </div>
      )}

      <p className="px-4 text-xs text-slate-400 dark:text-slate-500">
        <span className="font-semibold">Test groups</span> looks each saved group up in the
        directory and counts its members. It reads; it never changes a setting.
      </p>
    </form>
  );
}

/** One row's result, in place beside its own input: a shape and a word. */
function ResultLine({
  role,
  result,
  testing,
}: {
  role: Role;
  result: GroupTestRow | undefined;
  testing: boolean;
}) {
  if (testing) {
    return <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">◐ Checking</p>;
  }
  if (!result) return null;
  if (result.state === "found") {
    return (
      <p className="mt-1 text-xs text-emerald-700 dark:text-emerald-400">
        ● Found
        {result.member_count != null &&
          ` — ${result.member_count} member${result.member_count === 1 ? "" : "s"}`}
      </p>
    );
  }
  if (result.state === "blank") {
    // A true statement about access, so it is not styled as a failure.
    return <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">{role.blank}</p>;
  }
  return (
    <p className="mt-1 text-xs text-red-700 dark:text-red-400">
      ○ {result.detail ?? FALLBACK_DETAIL[result.state] ?? FALLBACK_DETAIL.error}
    </p>
  );
}

/** Loading: the heading and five rows, with nothing that could be read as a
 *  group being unset — an empty field here would say "admits nobody". */
function AccessCardSkeleton() {
  return (
    <div className="card space-y-5 p-6">
      <div>
        <h2 className="text-lg font-semibold">Who can see what</h2>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          ◐ Loading the access groups…
        </p>
      </div>
      <div>
        {ROLES.map((r, i) => (
          <div
            key={r.role}
            className={`${ROW_GRID} px-4 py-4 ${
              i > 0 ? "border-t border-slate-100 dark:border-slate-700/60" : ""
            }`}
            aria-hidden
          >
            <div className="space-y-2">
              <div className="h-4 w-32 animate-pulse rounded bg-slate-100 dark:bg-slate-700" />
              <div className="h-3 w-24 animate-pulse rounded bg-slate-100 dark:bg-slate-700" />
            </div>
            <div className="space-y-2">
              <div className="h-3 w-full animate-pulse rounded bg-slate-100 dark:bg-slate-700" />
              <div className="h-3 w-4/5 animate-pulse rounded bg-slate-100 dark:bg-slate-700" />
            </div>
            <div className="h-9 w-full animate-pulse rounded-lg bg-slate-100 dark:bg-slate-700" />
          </div>
        ))}
      </div>
    </div>
  );
}
