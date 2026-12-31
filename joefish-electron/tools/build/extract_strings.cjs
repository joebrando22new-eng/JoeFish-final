'use strict';

/**
 * Extract a localizable-string inventory from the shipped renderer bundle.
 * Output: docs/i18n-string-inventory.json (candidate strings with frequencies).
 * This is the first step of i18n for the minified upstream bundle: strings are
 * inventoried here before any source-level extraction exists.
 */
const fs = require('fs');
const path = require('path');

const root = path.resolve(__dirname, '..', '..');
const bundlePath = path.join(root, 'app', 'dist', 'assets', 'index-pv-O3qIi.js');
const outPath = path.join(root, 'docs', 'i18n-string-inventory.json');

const src = fs.readFileSync(bundlePath, 'utf8');
const counts = new Map();
const re = /"([^"\\\n]{12,120})"|'([^'\\\n]{12,120})'/g;
let m;
while ((m = re.exec(src)) !== null) {
  const text = (m[1] || m[2] || '').trim();
  if (!/[A-Za-z]{3,}/.test(text)) continue;
  if (/^[a-z0-9_\-./]+$/.test(text) && !/\s/.test(text)) continue; // identifiers/paths
  if (text.includes('://')) continue;
  counts.set(text, (counts.get(text) || 0) + 1);
}
const strings = Array.from(counts.entries())
  .map(([text, count]) => ({ text, count }))
  .sort((a, b) => b.count - a.count || a.text.localeCompare(b.text))
  .slice(0, 800);

fs.mkdirSync(path.dirname(outPath), { recursive: true });
fs.writeFileSync(
  outPath,
  JSON.stringify({ generatedFrom: 'app/dist/assets/index-pv-O3qIi.js', totalUnique: counts.size, strings }, null, 2) + '\n'
);
console.log(`i18n inventory: ${counts.size} unique candidates -> ${outPath} (top ${strings.length} written)`);
