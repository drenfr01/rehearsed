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
