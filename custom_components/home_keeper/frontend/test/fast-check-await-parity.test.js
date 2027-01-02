import { readdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, it } from 'vitest';

// `fc.assert` gives a promise. Without `await`, a model test passes and its error comes
// after the end of the test.
const DIRS = [__dirname, resolve(__dirname, '../../../../tests/frontend')];

it('each fc.assert has an await or a return', () => {
  const calls = DIRS.flatMap((dir) =>
    readdirSync(dir, { recursive: true })
      .filter((f) => f.endsWith('.test.js') && f !== 'fast-check-await-parity.test.js')
      .flatMap((f) =>
        readFileSync(resolve(dir, f), 'utf8')
          .split('\n')
          .filter((line) => line.includes('fc.assert('))
          .map((line) => `${f}: ${line.trim()}`),
      ),
  );
  expect(calls.length).toBeGreaterThan(10);
  expect(calls.filter((c) => !/(await|return) fc\.assert\(/.test(c))).toEqual([]);
});
