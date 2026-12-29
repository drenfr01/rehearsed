import {
  buildNameLookup,
  FEEDBACK_TYPE_LABELS,
  formatDisplayDate,
  truncateText,
} from './format.util';

describe('format.util', () => {
  describe('FEEDBACK_TYPE_LABELS', () => {
    it('maps inline and summary feedback types to human labels', () => {
      expect(FEEDBACK_TYPE_LABELS.inline).toBe('Inline');
      expect(FEEDBACK_TYPE_LABELS.summary).toBe('Summary');
    });
  });

  describe('formatDisplayDate', () => {
    it('returns N/A for null, undefined, or empty string', () => {
      expect(formatDisplayDate(null)).toBe('N/A');
      expect(formatDisplayDate(undefined)).toBe('N/A');
      expect(formatDisplayDate('')).toBe('N/A');
    });

    it('formats valid ISO date strings via toLocaleString', () => {
      const iso = '2025-06-01T12:30:00Z';
      expect(formatDisplayDate(iso)).toBe(new Date(iso).toLocaleString());
    });
  });

  describe('truncateText', () => {
    it('returns dash for empty, null, or undefined text', () => {
      expect(truncateText('')).toBe('-');
      expect(truncateText(null)).toBe('-');
      expect(truncateText(undefined)).toBe('-');
    });

    it('returns text unchanged when within maxLength', () => {
      expect(truncateText('short')).toBe('short');
      expect(truncateText('12345', 5)).toBe('12345');
    });

    it('truncates text longer than maxLength with ellipsis', () => {
      const longText = 'a'.repeat(150);
      const result = truncateText(longText);
      expect(result.length).toBe(103);
      expect(result.endsWith('...')).toBeTrue();
      expect(truncateText('abcdefghij', 5)).toBe('abcde...');
    });
  });

  describe('buildNameLookup', () => {
    it('builds a ReadonlyMap from id to name', () => {
      const map = buildNameLookup([
        { id: 1, name: 'Fish Tank' },
        { id: 2, name: 'Linear Systems' },
      ]);
      expect(map.get(1)).toBe('Fish Tank');
      expect(map.get(2)).toBe('Linear Systems');
      expect(map.get(999)).toBeUndefined();
    });
  });
});
