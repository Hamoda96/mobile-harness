import ar from './locales/ar.json';
import en from './locales/en.json';

const tables: Record<string, unknown> = { en, ar };

export type Language = 'en' | 'ar';

/** The text for a dotted key, like "notes.title"; the key itself when missing. */
export function t(key: string, language: Language = 'en'): string {
  let value: unknown = tables[language];
  for (const part of key.split('.')) {
    value = (value as Record<string, unknown> | undefined)?.[part];
  }
  return typeof value === 'string' ? value : key;
}
