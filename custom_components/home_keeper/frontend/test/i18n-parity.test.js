import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { DEFAULT_LOCALE, LOCALES } from '../src/locales/index.ts';
import unusedKeysBaseline from './unused-keys-baseline.json';

// Translation quality gates: locale key/placeholder parity, untranslated leaks,
// key usage and plural completeness. The key-usage gate reads `src/*.ts` off
// disk and analyses it as text, so this file is deliberately separate from the
// behavioural `i18n.test.js` and is excluded from the mutation run — under
// Stryker it would be reading *mutated* source and scoring bogus kills. See
// `vitest.stryker.config.js`.

// --- Shared helpers for source/value-level guardrails -----------------------

// Strings identical to English by design in every language. `app.title` is the
// product name, `due.none` is an em dash, and `managed.completionHint` is the
// bare `{prompt}` placeholder (no translatable text). Keep this tiny.
const INTENTIONALLY_IDENTICAL = new Set([
  'app.title',
  'due.none',
  'managed.completionHint',
  // Two placeholders and a comma: "every 2 months after completion, April 1–September 30".
  'recurrence.season',
  // A signed number: "+15,400 km". The value carries the digits and the unit, and the
  // sign reads the same in every language the panel ships.
  'completion.usageInterval',
  // Two placeholders and a comma: "Replace filter, 3 days overdue". Both halves are
  // already translated where they are built, so there is no word of its own here.
  'layout.cardAria',
  // Placeholders and punctuation only: "Profile: Chores" and "Maintenance spend, Last
  // 30 days: $325". Each placeholder is translated where it is built. French and
  // Chinese change the punctuation, so their values differ.
  'filter.chip',
  'spend.button',
]);

// Per-locale cognates / loanwords whose translation is genuinely identical to
// English in that language (reviewed individually): German "Name"/"Status",
// French "Stock"/"Date", Dutch "week"/"Label", universal "Model"/"Link"/"Type".
// Locale-specific, so the guard stays strict for every other locale.
// `detail.id` is likewise "ID" everywhere except Finnish and Polish.
// `field.doc_url` is "URL" in every language (a universal token); `field.doc_name`
// is a cognate ("Name") in the languages noted below. `notify.opt.normal` is the
// urgency ladder's middle rung, and "Normal" is the word for it unchanged in the
// Romance and Scandinavian languages listed (the others inflect it: "Normale",
// "Normaal", "Normalne", "Normální", "Normaali"). `notify.test` is "Test" in Danish
// and Norwegian, which take the English noun unchanged (the others inflect or
// translate it: "Testen", "Tester", "Probar", "Testaa", "Otestovat").
// `notify.triggers_heading` is "Triggers" in Dutch, which already keeps the English
// loanword for this concept elsewhere in the same table ("Trigger",
// "Triggermodus"); a native coinage here would disagree with the rest of the panel.
// The declarative.companions.* namespace adds several universal loanwords
// ("Preset:" appears literally in several Romance languages; the German panel
// keeps "Name"; French uses "Description" as a cognate; Dutch keeps "Trigger"
// where the German UI convention has established the English loanword).
// The More filters summary (#373) is a count and a noun: "Exclusions" is the French
// and Catalan word too (as `settings.exclusions` already is), and "filter" is the
// Dutch, Danish, Norwegian and Swedish word.
// `declarative.companions.chip_error` is "Error" in Catalan and Spanish, which take
// the Latin noun unchanged. Every other locale inflects or translates it ("Errore",
// "Erreur", "Fehler", "Chyba", "Virhe", "Fout", "Błąd", "Feil", "Fel", "Ошибка").
// `declarative.companions.platform.sensor` is "Sensor" in the Germanic, Polish and
// Ibero-Romance locales, and Home Assistant itself names the platform so there.
// `platform.update` is "Update" in Dutch, which takes the English word.
const DECLARATIVE_COGNATES = {
  ca: [
    'declarative.companions.chip_error',
    'declarative.companions.platform.sensor',
    'declarative.companions.section_exclusions',
    'declarative.companions.summary_exclusions.other',
    'transfer.documentLabel', 'field.interval'],
  da: ['declarative.companions.platform.sensor', 'declarative.companions.summary_filters.one', 'field.interval', 'field.skipWho', 'field.who', 'notify.status', 'transfer.importHeading'],
  de: ['declarative.companions.field_name', 'declarative.companions.platform.sensor', 'field.skipWho', 'field.who', 'notify.status', 'transfer.exportHeading', 'transfer.importHeading'],
  es: ['declarative.companions.chip_error', 'declarative.companions.platform.sensor'],
  fr: [
    'declarative.companions.field_description',
    'declarative.companions.section_exclusions',
    'declarative.companions.summary_exclusions.one',
    'declarative.companions.summary_exclusions.other',
    'field.skipNote',
    'transfer.documentLabel'],
  nb: ['declarative.companions.platform.sensor', 'declarative.companions.summary_filters.one', 'field.skipWho', 'field.who', 'notify.status', 'transfer.importHeading'],
  nl: [
    'declarative.companions.platform.sensor',
    'declarative.companions.platform.update',
    'declarative.companions.section_trigger',
    'declarative.companions.summary_filters.one',
    'declarative.companions.summary_filters.other',
    'defer.preset.1w',
    // "Filters" is the Dutch plural too, as the summary_filters keys above show.
    'filter.toggle',
    'transfer.documentLabel', 'field.interval', 'notify.status', 'transfer.exportHeading', 'transfer.importHeading'],
  sv: ['declarative.companions.platform.sensor', 'declarative.companions.summary_filters.one', 'field.skipWho', 'field.who', 'notify.status', 'transfer.exportHeading', 'transfer.importHeading'],
  pl: ['declarative.companions.platform.sensor', 'notify.status', 'transfer.importHeading'],
  'pt-BR': ['declarative.companions.platform.sensor', 'notify.status'],
};

const COGNATE_IDENTICAL = {
  ca: ['detail.id', 'field.cost', 'field.doc_url', 'field.model', 'field.notes', 'field.sensor_entity_id', 'meta.seed.notes', 'notify.opt.normal', 'opt.meta.text', 'section.notes', 'settings.exclusions', 'settings.general_heading', 'tab.documents'],
  cs: ['detail.id', 'field.doc_url', 'field.model', 'opt.meta.text', 'field.interval', 'transfer.exportHeading', 'transfer.importHeading'],
  da: ['chip.note', 'chip.orphaned', 'detail.id', 'field.doc_url', 'field.kind', 'field.model', 'field.note', 'field.sensor_entity_id', 'field.skipNote', 'field.type', 'group.integration', 'group.status', 'notify.opt.normal', 'notify.test', 'opt.meta.link', 'opt.month.11', 'opt.month.12', 'opt.month.4', 'opt.month.8', 'opt.month.9'],
  de: ['chip.orphaned', 'detail.about', 'detail.id', 'due.in_units', 'field.doc_name', 'field.doc_url', 'field.name', 'field.sensor_entity_id', 'group.integration', 'group.status', 'notify.opt.normal', 'opt.meta.link', 'opt.meta.text', 'opt.month.11', 'opt.month.4', 'opt.month.8', 'opt.month.9'],
  es: ['detail.id', 'field.doc_url', 'field.sensor_entity_id', 'notify.opt.normal', 'settings.general_heading'],
  fi: ['field.doc_url'],
  fr: ['chip.note', 'completion.photo', 'detail.id', 'field.doc_url', 'field.kind', 'field.note', 'field.notes', 'field.stock', 'field.type', 'meta.seed.notes', 'notify.defaultName', 'notify.heading', 'notify.style', 'opt.meta.date', 'photos.title', 'section.notes', 'settings.exclusions', 'tab.documents'],
  it: ['detail.id', 'field.area_id', 'field.doc_url', 'group.area', 'opt.meta.link'],
  // `part.taskName.service` is "Service {part} ({asset})" in Norwegian, which takes
  // the English verb unchanged ("service bilen"). Danish and Swedish inflect it
  // ("Servicer", "Serva"), so the guard stays strict for them. The value is copied
  // from `const.ACTION_TASK_NAME_TEMPLATES`, which is where that choice was made —
  // see `tests/unit/test_part_preview_parity.py`.
  nb: ['detail.id', 'field.doc_url', 'field.kind', 'field.sensor_entity_id', 'field.type', 'group.status', 'notify.opt.normal', 'notify.test', 'opt.month.11', 'opt.month.4', 'opt.month.8', 'opt.month.9', 'part.taskName.service'],
  nl: ['detail.about', 'detail.id', 'field.doc_url', 'field.kind', 'field.label', 'field.model', 'field.sensor_entity_id', 'field.type', 'group.status', 'notify.triggers_heading', 'opt.meta.link', 'opt.month.11', 'opt.month.12', 'opt.month.4', 'opt.month.9', 'recurrence.unit.week.one', 'section.later'],
  pl: ['field.doc_url', 'field.model', 'group.status', 'opt.meta.link'],
  'pt-BR': ['detail.id', 'field.doc_url', 'field.sensor_entity_id', 'group.status', 'notify.opt.normal', 'opt.meta.link'],
  ru: ['detail.id', 'field.doc_url'],
  sv: ['chip.orphaned', 'detail.id', 'field.doc_url', 'field.sensor_entity_id', 'group.integration', 'group.status', 'notify.opt.normal', 'opt.meta.text', 'opt.month.11', 'opt.month.12', 'opt.month.4', 'opt.month.9'],
  uk: ['detail.id', 'field.doc_url'],
  'zh-Hans': ['detail.id', 'field.doc_url'],
};

// Fold the declarative cognates into the per-locale allowlist. They stay in their own
// map above so each one carries its reason, instead of disappearing into these lists.
for (const [lang, keys] of Object.entries(DECLARATIVE_COGNATES)) {
  COGNATE_IDENTICAL[lang] = [...(COGNATE_IDENTICAL[lang] ?? []), ...keys];
}

// The one partial locale. `en-GB` holds only the keys whose British spelling differs from
// the American English in `en.json`; `t()` falls back to English for every other key.
// Every other locale must stay complete, so this set names `en-GB` and nothing else.
export const PARTIAL_LOCALES = new Set(['en-GB']);

// Concatenate all panel TypeScript sources once for static key analysis.
const SRC = (() => {
  // CI runs vitest from the repo root; fall back to the frontend dir if invoked
  // from there directly.
  const rel = 'custom_components/home_keeper/frontend/src';
  const dir = existsSync(resolve(process.cwd(), rel)) ? resolve(process.cwd(), rel) : resolve(process.cwd(), 'src');
  return readdirSync(dir)
    .filter((f) => f.endsWith('.ts'))
    .map((f) => readFileSync(`${dir}/${f}`, 'utf8'))
    .join('\n');
})();

// Literal keys passed to t()/tn(): `fn('key')`, `fn('key', …)` — quote then ) or ,
const literalKeys = (fn) =>
  [...SRC.matchAll(new RegExp(`\\b${fn}\\(\\s*['"]([^'"]+)['"]\\s*[),]`, 'g'))].map((m) => m[1]);
const T_KEYS = literalKeys('t');
const TN_KEYS = literalKeys('tn');

// Dynamic key prefixes: `fn('p.' + …)` concat or `fn(\`p.${…}\`)` template.
const DYN_PREFIXES = [
  ...new Set([
    ...[...SRC.matchAll(/\b(?:t|tn)\(\s*['"]([^'"]*)['"]\s*\+/g)].map((m) => m[1]),
    ...[...SRC.matchAll(/\b(?:t|tn)\(\s*`([^`$]*)\$\{/g)].map((m) => m[1]),
  ]),
].filter((p) => p.includes('.'));

// Dotted keys appearing as bare quoted literals (e.g. labelKey lookup tables).
const QUOTED_KEYS = new Set(
  [...SRC.matchAll(/['"]([a-z][\w]*(?:\.[\w]+)+)['"]/g)].map((m) => m[1]),
);

const PLURAL_SUFFIX = /^(.*)\.(one|two|few|many|zero|other)$/;

describe('locale key parity', () => {
  const enKeys = Object.keys(LOCALES[DEFAULT_LOCALE]).sort();
  for (const [lang, table] of Object.entries(LOCALES)) {
    if (lang === DEFAULT_LOCALE) continue;
    it(`${lang} contains every English key`, () => {
      const keys = new Set(Object.keys(table));
      const missing = enKeys.filter((k) => !keys.has(k));
      if (PARTIAL_LOCALES.has(lang)) {
        // Partial by design: it may omit keys, but never add one English lacks.
        expect(Object.keys(table).filter((k) => LOCALES[DEFAULT_LOCALE][k] === undefined)).toEqual([]);
        expect(missing.length).toBeGreaterThan(0);
        return;
      }
      expect(missing).toEqual([]);
    });
    it(`${lang} preserves placeholder tokens for shared keys`, () => {
      const tokens = (s) => [...new Set(s.match(/\{\w+\}/g) || [])].sort();
      for (const key of enKeys) {
        if (table[key] === undefined) continue;
        const expected = tokens(LOCALES[DEFAULT_LOCALE][key]);
        const actual = tokens(table[key]);
        // tn() supplies {n} even if English omits it, as in "every year".
        // Ukrainian uses .one for counts such as 21 and needs the number.
        if (PLURAL_SUFFIX.test(key) && !expected.includes('{n}') && actual.includes('{n}')) {
          expect(actual).toEqual([...expected, '{n}'].sort());
        } else {
          expect(actual).toEqual(expected);
        }
      }
    });
  }
});

describe('partial locale exemption', () => {
  it('covers en-GB and no other locale', () => {
    expect([...PARTIAL_LOCALES]).toEqual(['en-GB']);
    for (const [lang, table] of Object.entries(LOCALES)) {
      if (PARTIAL_LOCALES.has(lang)) continue;
      const missing = Object.keys(LOCALES[DEFAULT_LOCALE]).filter((k) => table[k] === undefined);
      expect({ lang, missing: lang === DEFAULT_LOCALE ? [] : missing }).toEqual({ lang, missing: [] });
    }
  });

  it('en-GB differs from English in every key it holds', () => {
    const gb = LOCALES['en-GB'];
    expect(Object.keys(gb).length).toBeGreaterThan(0);
    for (const [k, v] of Object.entries(gb)) expect(v).not.toBe(LOCALES[DEFAULT_LOCALE][k]);
  });
});

describe('untranslated-string guard', () => {
  // A locale value equal to its English source is almost always an untranslated
  // leak. The only escape hatch is INTENTIONALLY_IDENTICAL (identical by design).
  const en = LOCALES[DEFAULT_LOCALE];
  for (const [lang, table] of Object.entries(LOCALES)) {
    if (lang === DEFAULT_LOCALE || PARTIAL_LOCALES.has(lang)) continue;
    it(`${lang} ships no English-identical strings`, () => {
      const allowed = new Set([...INTENTIONALLY_IDENTICAL, ...(COGNATE_IDENTICAL[lang] || [])]);
      const leaks = Object.keys(en)
        .filter((k) => table[k] === en[k] && !allowed.has(k))
        .sort();
      // Translate these, or (if identical by design) add to the allowlist above.
      expect(leaks).toEqual([]);
    });
  }
});

describe('key usage', () => {
  const enKeys = Object.keys(LOCALES[DEFAULT_LOCALE]);

  it('every literal t() key exists in the English table', () => {
    const missing = T_KEYS.filter((k) => LOCALES[DEFAULT_LOCALE][k] === undefined);
    expect(missing).toEqual([]);
  });

  it('every literal tn() base key has at least an .other category', () => {
    const missing = TN_KEYS.filter((k) => LOCALES[DEFAULT_LOCALE][`${k}.other`] === undefined);
    expect(missing).toEqual([]);
  });

  it('no new unused English keys (heuristic; baseline may only shrink)', () => {
    const tnBase = new Set(TN_KEYS);
    const isUsed = (key) => {
      if (T_KEYS.includes(key) || TN_KEYS.includes(key) || QUOTED_KEYS.has(key)) return true;
      const m = key.match(PLURAL_SUFFIX);
      if (m && (tnBase.has(m[1]) || QUOTED_KEYS.has(m[1]))) return true;
      return DYN_PREFIXES.some((p) => key.startsWith(p));
    };
    const unused = enKeys.filter((k) => !isUsed(k)).sort();
    const baseline = new Set(unusedKeysBaseline);
    const newlyUnused = unused.filter((k) => !baseline.has(k));
    const nowUsed = [...baseline].filter((k) => !unused.includes(k)).sort();
    // newlyUnused: wire the key up in the panel, or delete it from en.json.
    // nowUsed: a baselined key is referenced now — remove it from the baseline.
    expect({ newlyUnused, nowUsed }).toEqual({ newlyUnused: [], nowUsed: [] });
  });
});

describe('plural-category completeness', () => {
  // tn() falls back to `.other`, but Slavic/Romance grammar needs few/many. For
  // each locale, every plural base key must define every CLDR category the
  // locale uses.
  const en = LOCALES[DEFAULT_LOCALE];
  const pluralBases = new Set();
  for (const k of Object.keys(en)) {
    const m = k.match(PLURAL_SUFFIX);
    if (m) pluralBases.add(m[1]);
  }
  for (const [lang, table] of Object.entries(LOCALES)) {
    if (lang === DEFAULT_LOCALE || PARTIAL_LOCALES.has(lang)) continue;
    it(`${lang} defines every plural category it uses`, () => {
      const cats = new Intl.PluralRules(lang).resolvedOptions().pluralCategories;
      const missing = [];
      for (const base of pluralBases) {
        if (en[`${base}.other`] === undefined) continue;
        for (const c of cats) if (table[`${base}.${c}`] === undefined) missing.push(`${base}.${c}`);
      }
      // Add the missing plural form(s) to the locale.
      expect(missing.sort()).toEqual([]);
    });
  }
});
