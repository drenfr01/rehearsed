export interface AgentDisplayColorOption {
  readonly value: string;
  readonly label: string;
}

export const AGENT_DISPLAY_COLORS: readonly AgentDisplayColorOption[] = [
  { value: 'teal', label: 'Teal' },
  { value: 'light purple', label: 'Light Purple' },
  { value: 'dark purple', label: 'Dark Purple' },
  { value: 'mustard', label: 'Mustard' },
  { value: 'light blue', label: 'Light Blue' },
  { value: 'coral', label: 'Coral' },
];

const AGENT_COLOR_SLUGS: Readonly<Record<string, string>> = Object.fromEntries(
  AGENT_DISPLAY_COLORS.map((option) => [option.value, option.value.replace(/\s+/g, '-')]),
);

/**
 * Map a display color name (case-insensitive) to a prefixed CSS class,
 * falling back to `<prefix>-teal` for missing or unknown values.
 */
export function getAgentColorClass(
  color: string | null | undefined,
  prefix: 'agent' | 'student',
): string {
  const slug = color ? (AGENT_COLOR_SLUGS[color.toLowerCase()] ?? 'teal') : 'teal';
  return `${prefix}-${slug}`;
}
