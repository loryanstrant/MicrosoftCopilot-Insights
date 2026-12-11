// Friendly empty-state banner shown when a page has no data yet.
//
// `what` is what this page counts. It defaults to Cowork tasks because almost
// every page counts those; the Usage pages count every Copilot app, and on
// those "No Cowork tasks yet" would be wrong twice over — it names the wrong
// thing, and it would appear on a page that has data.
export default function EmptyState({
  show,
  className = "",
  what = "Cowork tasks",
}: {
  show: boolean;
  className?: string;
  what?: string;
}) {
  if (!show) return null;
  return (
    <div
      className={`rounded-lg bg-amber-50 px-4 py-3 text-sm text-amber-800 dark:bg-amber-900/20 dark:text-amber-400 ${className}`}
    >
      No {what} yet. Connect Microsoft Graph in{" "}
      <span className="font-semibold">Settings</span> and select{" "}
      <span className="font-semibold">Run now</span>, or load demo data.
    </div>
  );
}
