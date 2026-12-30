export interface AgentDisplayColorOption {
  readonly value: string;
  readonly label: string;
  readonly hex: string;
}

export const AGENT_DISPLAY_COLORS: readonly AgentDisplayColorOption[] = [
  { value: 'teal', label: 'Teal', hex: '#0d9488' },
  { value: 'light purple', label: 'Light Purple', hex: '#8b5cf6' },
  { value: 'dark purple', label: 'Dark Purple', hex: '#6d28d9' },
  { value: 'mustard', label: 'Mustard', hex: '#ca8a04' },
  { value: 'light blue', label: 'Light Blue', hex: '#0284c7' },
  { value: 'coral', label: 'Coral', hex: '#e11d48' },
];

const AGENT_COLOR_SLUGS: Readonly<Record<string, string>> = Object.fromEntries(
  AGENT_DISPLAY_COLORS.map((option) => [option.value, option.value.replace(/\s+/g, '-')]),
);

const AGENT_COLOR_HEX: Readonly<Record<string, string>> = Object.fromEntries(
  AGENT_DISPLAY_COLORS.map((option) => [option.value, option.hex]),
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

/**
 * Map a display color name (case-insensitive) to its hex value, passing through raw hex/CSS values.
 */
export function getAgentColorHex(color: string | null | undefined, fallback = '#0d9488'): string {
  if (!color) {
    return fallback;
  }
  return AGENT_COLOR_HEX[color.toLowerCase()] ?? color;
}
