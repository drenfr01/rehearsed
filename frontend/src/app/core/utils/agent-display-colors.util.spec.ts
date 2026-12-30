import { AGENT_DISPLAY_COLORS, getAgentColorClass } from './agent-display-colors.util';

describe('getAgentColorClass', () => {
  it('maps all palette colors with agent and student prefixes', () => {
    for (const option of AGENT_DISPLAY_COLORS) {
      const expectedSlug = option.value.replace(/\s+/g, '-');
      expect(getAgentColorClass(option.value, 'agent')).toBe(`agent-${expectedSlug}`);
      expect(getAgentColorClass(option.value, 'student')).toBe(`student-${expectedSlug}`);
    }
  });

  it('matches colors case-insensitively', () => {
    expect(getAgentColorClass('TEAL', 'student')).toBe('student-teal');
    expect(getAgentColorClass('Light Blue', 'student')).toBe('student-light-blue');
    expect(getAgentColorClass('Light Purple', 'agent')).toBe('agent-light-purple');
  });

  it('falls back to teal for undefined, null, or unknown colors', () => {
    expect(getAgentColorClass(undefined, 'agent')).toBe('agent-teal');
    expect(getAgentColorClass(null, 'student')).toBe('student-teal');
    expect(getAgentColorClass('rainbow', 'agent')).toBe('agent-teal');
    expect(getAgentColorClass('pink', 'student')).toBe('student-teal');
  });
});
