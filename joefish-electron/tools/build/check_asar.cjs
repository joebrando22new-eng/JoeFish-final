'use strict';

/**
 * Golden ASAR file-list check. Usage:
 *   node tools/build/check_asar.cjs <app.asar> <expected-list.txt>
 * Fails (exit 1) when the packaged file set differs from the golden list.
 */
const fs = require('fs');
const asar = require('@electron/asar');

const [asarPath, expectedPath] = process.argv.slice(2);
if (!asarPath || !expectedPath) {
  console.error('Usage: node check_asar.cjs <app.asar> <expected-list.txt>');
  process.exit(2);
}
if (!fs.existsSync(asarPath)) {
  console.error('check_asar: asar not found:', asarPath);
  process.exit(1);
}
if (!fs.existsSync(expectedPath)) {
  console.error('check_asar: expected list not found:', expectedPath);
  process.exit(1);
}

const pkg = asar.listPackage(asarPath);
const actual = (pkg.files || pkg).map((f) => f.replace(/\\/g, '/')).sort();
const expected = fs
  .readFileSync(expectedPath, 'utf8')
  .split(/\r?\n/)
  .map((s) => s.trim().replace(/\\/g, '/'))
  .filter(Boolean)
  .sort();

const missing = expected.filter((f) => !actual.includes(f));
const unexpected = actual.filter((f) => !expected.includes(f));
if (missing.length || unexpected.length) {
  if (missing.length) console.error('check_asar MISSING from asar:\n' + missing.join('\n'));
  if (unexpected.length) console.error('check_asar UNEXPECTED in asar:\n' + unexpected.join('\n'));
  process.exit(1);
}
console.log(`check_asar OK: ${actual.length} entries match golden list`);
