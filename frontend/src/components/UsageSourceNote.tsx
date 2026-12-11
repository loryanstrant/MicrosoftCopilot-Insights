import { Link } from "react-router-dom";
import type { SourceReporting } from "../api/sourceComparison";
import SourceNote from "./SourceNote";

export default function UsageSourceNote({ source }: { source?: SourceReporting }) {
  if (!source) return null;
  return (
    <SourceNote tone={source.mode === "active" ? "info" : "preview"}>
      <strong>{source.mode === "active" ? "Two-source reporting." : "Validation only."}</strong>{" "}
      {source.note} Prompt text availability is separate from permission to read the wording.{" "}
      <Link to="/source-comparison" className="font-medium text-brand-600 hover:underline dark:text-brand-500">Open Source comparison</Link>.
    </SourceNote>
  );
}
