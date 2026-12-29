import { FeedbackType } from '@core/api';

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
