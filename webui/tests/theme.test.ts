import { describe, expect, test } from 'bun:test';
import { parseThemePreference, resolveTheme } from '../src/lib/theme';

describe('workspace theme preferences', () => {
  test('preserves explicit choices and normalizes missing or unknown values', () => {
    expect(parseThemePreference('light')).toBe('light');
    expect(parseThemePreference('dark')).toBe('dark');
    expect(parseThemePreference('system')).toBe('system');
    expect(parseThemePreference(null)).toBe('system');
    expect(parseThemePreference('invalid')).toBe('system');
  });

  test('only follows the system for the system preference', () => {
    expect(resolveTheme('system', true)).toBe('dark');
    expect(resolveTheme('system', false)).toBe('light');
    expect(resolveTheme('light', true)).toBe('light');
    expect(resolveTheme('dark', false)).toBe('dark');
  });
});
