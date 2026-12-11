import { fmtBuildStamp } from "./format";

/** Build metadata uses the same UTC formatting as the reporting pages.
 *  Legacy clocks without a zone are explicitly labelled as unknown. */
export function buildStamp(date: string | null, time: string | null): string {
  return fmtBuildStamp(date, time);
}
