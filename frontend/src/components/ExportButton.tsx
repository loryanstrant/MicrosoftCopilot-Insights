import { useState } from "react";
import { download } from "../api/client";

/** Saves a CSV, and says so when it could not.
 *
 *  A failed download is otherwise completely silent — the browser simply does
 *  not save a file, which looks exactly the same as a slow one. Shared by every
 *  table that exports, so the failure is reported the same way everywhere. */
export default function ExportButton({
  path,
  filename,
  label = "Export to CSV",
}: {
  path: string;
  filename: string;
  label?: string;
}) {
  const [state, setState] = useState<"idle" | "busy" | "failed">("idle");
  return (
    <div className="text-right">
      <button
        type="button"
        disabled={state === "busy"}
        onClick={async () => {
          setState("busy");
          try {
            await download(path, filename);
            setState("idle");
          } catch {
            setState("failed");
          }
        }}
        className="btn-secondary whitespace-nowrap px-3 py-1.5 text-xs"
      >
        {state === "busy" ? "Exporting…" : label}
      </button>
      {state === "failed" && (
        <p className="mt-1 text-xs text-amber-700 dark:text-amber-500">
          ○ The export did not download. Try again.
        </p>
      )}
    </div>
  );
}
