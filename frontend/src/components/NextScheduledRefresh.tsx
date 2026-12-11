import { useEffect, useState } from "react";
import { api } from "../api/client";
import { useEventTime } from "../auth/AuthContext";

type Schedule = { configured: boolean; next_refresh_at: string | null };

export default function NextScheduledRefresh() {
  const { fmtDateTime } = useEventTime();
  const [schedule, setSchedule] = useState<Schedule | "loading" | null>("loading");

  useEffect(() => {
    const controller = new AbortController();
    let timer: number;
    async function read() {
      let nextRun = NaN;
      let remaining = NaN;
      try {
        const result = await api<Schedule>("/admin/refresh-schedule", { signal: controller.signal });
        if (controller.signal.aborted) return;
        nextRun = result.next_refresh_at ? Date.parse(result.next_refresh_at) : NaN;
        remaining = nextRun - Date.now();
        setSchedule(remaining > 0 ? result : { ...result, next_refresh_at: null });
      } catch {
        if (!controller.signal.aborted) setSchedule(null);
      }
      if (controller.signal.aborted) return;
      timer = window.setTimeout(() => {
        if (nextRun <= Date.now()) {
          setSchedule((previous) => previous && previous !== "loading"
            ? { ...previous, next_refresh_at: null }
            : previous);
        }
        void read();
      }, remaining > 0 ? Math.min(60_000, remaining) : 60_000);
    }
    void read();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, []);

  let text;
  if (schedule === "loading") text = "◐ Checking…";
  else if (!schedule) text = "○ Schedule unavailable. Trying again shortly.";
  else if (!schedule.configured) text = "○ Save your Microsoft Graph connection to enable automatic refresh.";
  else if (schedule.next_refresh_at) {
    text = <time dateTime={schedule.next_refresh_at}>{fmtDateTime(schedule.next_refresh_at)}</time>;
  } else text = "○ Waiting for the worker to report a refresh time.";

  return (
    <p className="mt-2 text-sm text-slate-700 dark:text-slate-300" role="status">
      <strong className="font-semibold">Next scheduled refresh:</strong>{" "}{text}
    </p>
  );
}
