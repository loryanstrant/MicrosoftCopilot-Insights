import { useEffect, useState } from "react";
import { api } from "../api/client";

/** Never render an earlier selection's figures or exports under new filters. */
export function useSpecialistReport<T>(path: string, name: string) {
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<{ path: string; attempt: number; data: T | null }>();
  useEffect(() => {
    const request = new AbortController();
    function finish(data: T | null) {
      if (!request.signal.aborted) setResult({ path, attempt, data });
    }
    api<T>(path, { signal: request.signal }).then(finish, () => finish(null));
    return () => request.abort();
  }, [path, attempt]);

  const data = result?.path === path && result.attempt === attempt ? result.data : undefined;
  const retry = () => setAttempt(n => n + 1);
  const status = data === undefined ? (
    <p role="status" className="card p-4 text-sm muted">Loading {name}…</p>
  ) : data === null ? (
    <div role="alert" className="card flex flex-wrap items-center justify-between gap-3 p-4 text-sm">
      <span>Could not load {name} for this selection.</span>
      <button type="button" className="btn-secondary" onClick={retry}>Try again</button>
    </div>
  ) : null;
  return { data, status, retry };
}
