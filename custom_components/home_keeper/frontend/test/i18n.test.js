import { afterEach, describe, expect, it } from 'vitest';
import { getLanguage, setLanguage, t, tOpt, tlist, tn } from '../src/i18n.ts';
import { recurrenceSummary } from '../src/utils.ts';
import { DEFAULT_LOCALE, LOCALES } from '../src/locales/index.ts';

// Behavioural tests for the i18n module. The translation-quality gates (locale
// parity, untranslated leaks, key usage, plural completeness) live in
// `i18n-parity.test.js` — they analyse `src/*.ts` as *text* read off disk, which
// is a different kind of test, and one the mutation run has to skip (see
// `vitest.stryker.config.js`).

// The i18n module holds global state; reset to the default after every test.
afterEach(() => setLanguage(DEFAULT_LOCALE));

describe('t()', () => {
  it('looks up a key in the active locale', () => {
    setLanguage('en');
    expect(t('tab.tasks')).toBe('Tasks');
    setLanguage('de');
    expect(t('tab.tasks')).toBe(LOCALES.de['tab.tasks']);
  });

  it('interpolates {param} tokens', () => {
    setLanguage('en');
    expect(t('asset.warrantyTo', { date: '2030-01-01' })).toBe('warranty to 2030-01-01');
  });

  it('leaves unknown placeholders intact', () => {
    setLanguage('en');
    expect(t('asset.warrantyTo', {})).toBe('warranty to {date}');
  });

  it('falls back to English, then to the raw key', () => {
    // A key only present in English falls back when another locale lacks it.
    // Use a guaranteed-missing key to prove the raw-key fallback.
    expect(t('totally.missing.key')).toBe('totally.missing.key');
  });
});

describe('tn() pluralization', () => {
  it('selects one/other for English', () => {
    setLanguage('en');
    expect(tn('asset.parts', 1)).toBe('1 part');
    expect(tn('asset.parts', 3)).toBe('3 parts');
  });

  it('uses CLDR categories for Polish (few/many)', () => {
    setLanguage('pl');
    const few = new Intl.PluralRules('pl').select(3); // 'few'
    const many = new Intl.PluralRules('pl').select(5); // 'many'
    expect(few).toBe('few');
    expect(many).toBe('many');
    // pl provides .few/.many; tn should pick the matching category key and
    // interpolate {n}.
    expect(tn('asset.parts', 3)).toBe(LOCALES.pl['asset.parts.few'].replace('{n}', '3'));
    expect(tn('asset.parts', 5)).toBe(LOCALES.pl['asset.parts.many'].replace('{n}', '5'));
  });

  it('uses Ukrainian for a regional tag and keeps the count in the one form', () => {
    setLanguage('uk-UA');
    expect(getLanguage()).toBe('uk');
    expect(t('tab.tasks')).toBe('Завдання');
    expect(tn('due.in_days', 2)).toBe('через 2 дні');
    expect(tn('due.in_days', 5)).toBe('через 5 днів');
    expect(tn('due.in_days', 1.5)).toBe('через 1.5 дня');
    expect(tn('recurrence.yearly', 21)).toBe('раз на 21 рік');
  });

  it('gives an interval of exactly 1 its own Ukrainian text, and keeps 21 on the number form', () => {
    setLanguage('uk');
    const fixed = (freq, interval) =>
      recurrenceSummary({ recurrence_type: 'fixed', rrule: `FREQ=${freq};INTERVAL=${interval}`, interval });
    expect(fixed('DAILY', 1)).toBe('Щодня');
    expect(fixed('WEEKLY', 1)).toBe('Щотижня');
    expect(fixed('MONTHLY', 1)).toBe('Щомісяця');
    expect(fixed('YEARLY', 1)).toBe('Щороку');
    expect(fixed('DAILY', 2)).toBe('Раз на 2 дні');
    expect(fixed('YEARLY', 21)).toBe('Раз на 21 рік');
    const floating = (unit, interval) =>
      recurrenceSummary({ recurrence_type: 'floating', unit, interval });
    expect(floating('days', 1)).toBe('Через 1 день після виконання');
    expect(floating('weeks', 1)).toBe('Через 1 тиждень після виконання');
    expect(floating('months', 1)).toBe('Через 1 місяць після виконання');
    expect(floating('days', 21)).toBe('Раз на 21 день після виконання');
    expect(floating('days', 3)).toBe('Раз на 3 дні після виконання');
  });

  it('does not use the exact-count text in English', () => {
    setLanguage('en');
    expect(tOpt('recurrence.fixed.day.1')).toBeUndefined();
    expect(recurrenceSummary({ recurrence_type: 'fixed', rrule: 'FREQ=YEARLY;INTERVAL=1', interval: 1 })).toBe(
      'Every year',
    );
  });

  it('tOpt answers only for the active language and fills the parameters', () => {
    setLanguage('uk');
    expect(tOpt('recurrence.fixed.day.1')).toBe('щодня');
    expect(tOpt('no.such.key')).toBeUndefined();
    setLanguage('de');
    expect(tOpt('recurrence.fixed.day.1')).toBeUndefined();
  });

  it('falls back to .other when a category key is absent', () => {
    // Russian selects 'many' for 11; even if a niche key were missing the
    // template must never be undefined.
    setLanguage('ru');
    expect(typeof tn('asset.parts', 11)).toBe('string');
    expect(tn('asset.parts', 11)).not.toContain('undefined');
  });
});

describe('tlist()', () => {
  it('joins with the active language\'s own separator and conjunction', () => {
    setLanguage('en');
    // CLDR's `en` is en-US, which carries the serial comma. That is the locale's
    // own rule, and taking it from Intl rather than hand-joining is the point.
    expect(tlist(['Snooze', 'Skip', 'Due today'])).toBe('Snooze, Skip, and Due today');
  });

  it('follows the resolved locale, not the one the module started on', () => {
    // Load-bearing: this is what proves `setLanguage` rebuilds the formatter. Left
    // at its module-init English value, a German panel would read "A und B" as
    // "A and B".
    setLanguage('de');
    expect(tlist(['A', 'B', 'C'])).toBe('A, B und C');
  });

  it('handles the degenerate lists without a guard clause', () => {
    // Intl.ListFormat answers these on its own. Pinned so nobody adds an `if`
    // that only invents a mutant to kill.
    setLanguage('en');
    expect(tlist([])).toBe('');
    expect(tlist(['Skip'])).toBe('Skip');
  });
});

describe('setLanguage() locale resolution', () => {
  it('matches an exact tag, including region forms', () => {
    setLanguage('pt-BR');
    expect(getLanguage()).toBe('pt-BR');
    setLanguage('zh-Hans');
    expect(getLanguage()).toBe('zh-Hans');
  });

  it('matches case-insensitively and by base language', () => {
    setLanguage('EN-AU');
    expect(getLanguage()).toBe('en');
    setLanguage('de-AT');
    expect(getLanguage()).toBe('de');
  });

  it('en-GB gets its own British words and falls back to English per key', () => {
    setLanguage('en-gb');
    expect(getLanguage()).toBe('en-GB');
    expect(t('help.stock_unit')).toContain('metres');
    // A key that en-GB does not hold reads from the English table.
    expect(t('app.title')).toBe(LOCALES.en['app.title']);
    setLanguage('en');
    expect(t('help.stock_unit')).toContain('meters');
  });

  it('falls back to the default for unknown or empty languages', () => {
    setLanguage('xx');
    expect(getLanguage()).toBe(DEFAULT_LOCALE);
    setLanguage(undefined);
    expect(getLanguage()).toBe(DEFAULT_LOCALE);
  });
});
