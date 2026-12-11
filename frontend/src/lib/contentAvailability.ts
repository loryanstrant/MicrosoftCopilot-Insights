/** Only explicit source metadata establishes absent content, never blank text. */
export function promptTextUnavailable(value: {
  content_available?: boolean;
  content_available_prompts?: number;
  content_status?: string;
}): boolean {
  return value.content_available === false || value.content_available_prompts === 0 || value.content_status === "Prompt text not available";
}

export function eventOnlyActivity(value: { activity_recorded?: boolean; prompts: number }): boolean {
  return value.activity_recorded === true && value.prompts === 0;
}
