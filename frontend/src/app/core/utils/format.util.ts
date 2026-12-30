import { AgentVoiceResponse, FeedbackType } from '@core/api';

export const FEEDBACK_TYPE_LABELS: Readonly<Record<FeedbackType, string>> = {
  inline: 'Inline',
  summary: 'Summary',
};

/** Format an ISO timestamp for table display, returning `N/A` when missing. */
export function formatDisplayDate(dateString: string | null | undefined): string {
  if (!dateString) return 'N/A';
  return new Date(dateString).toLocaleString();
}

/** Truncate long text with an ellipsis, returning `-` when empty or missing. */
export function truncateText(text: string | null | undefined, maxLength = 100): string {
  if (!text) return '-';
  return text.length > maxLength ? `${text.substring(0, maxLength)}...` : text;
}

/** Build an O(1) id-to-name lookup map for template rendering. */
export function buildNameLookup<T extends { id: number; name: string }>(
  items: readonly T[],
): ReadonlyMap<number, string> {
  return new Map(items.map((item) => [item.id, item.name]));
}

/** Return the human-friendly label for a prebuilt or custom agent voice. */
export function formatVoiceLabel(
  voice: Pick<AgentVoiceResponse, 'voice_name' | 'display_name' | 'voice_type'>,
): string {
  const label = voice.display_name?.trim() || voice.voice_name;
  return voice.voice_type === 'prompted' ? `${label} (Custom)` : label;
}

/** Build an O(1) voice_name-to-display-label lookup map for agent tables. */
export function buildVoiceLabelLookup(
  voices: readonly AgentVoiceResponse[],
): ReadonlyMap<string, string> {
  return new Map(
    voices.map((voice) => [voice.voice_name, voice.display_name?.trim() || voice.voice_name]),
  );
}
