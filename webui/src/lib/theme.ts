export type ThemePreference = 'light' | 'dark' | 'system';
export type ResolvedTheme = 'light' | 'dark';

export const themeStorageKey = 'aw-webui-theme';
export const themeContextKey = Symbol('workspace-theme');

export interface ThemeSettings {
  readonly preference: ThemePreference;
  readonly effective: ResolvedTheme;
  setPreference(preference: ThemePreference): void;
}

export function parseThemePreference(value: string | null): ThemePreference {
  return value === 'light' || value === 'dark' ? value : 'system';
}

export function resolveTheme(preference: ThemePreference, systemDark: boolean): ResolvedTheme {
  if (preference !== 'system') return preference;
  return systemDark ? 'dark' : 'light';
}
