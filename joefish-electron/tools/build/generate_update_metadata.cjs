'use strict';

/**
 * Build release/update.json consumed by future auto-update channel checks.
 * Usage: node tools/build/generate_update_metadata.cjs <manifest.json> <out.json>
 * Set JOEFISH_UPDATE_FEED_URL to a base URL to fill installer.url; otherwise
 * the download URL is null (updates disabled, the default).
 */
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');

const [manifestPath, outPath] = process.argv.slice(2);
if (!manifestPath || !outPath) {
  console.error('Usage: node generate_update_metadata.cjs <manifest.json> <out.json>');
  process.exit(2);
}

const manifest = JSON.parse(fs.readFileSync(manifestPath, 'utf8').replace(/^\uFEFF/, ''));
const root = path.resolve(path.dirname(manifestPath), '..');
const installerAbs = path.join(root, 'release', 'JoeFish-2.0.7-Setup-x64.exe');
let sha256 = null;
let bytes = null;
try {
  const data = fs.readFileSync(installerAbs);
  sha256 = crypto.createHash('sha256').update(data).digest('hex');
  bytes = data.length;
} catch {}

const feed = (process.env.JOEFISH_UPDATE_FEED_URL || '').replace(/\/+$/, '');
const metadata = {
  version: manifest.version || null,
  generatedAt: new Date().toISOString(),
  channel: feed ? 'custom' : 'none',
  installer: {
    fileName: 'JoeFish-2.0.7-Setup-x64.exe',
    url: feed ? `${feed}/JoeFish-2.0.7-Setup-x64.exe` : null,
    sha256,
    bytes,
  },
};
fs.mkdirSync(path.dirname(path.resolve(outPath)), { recursive: true });
fs.writeFileSync(outPath, JSON.stringify(metadata, null, 2) + '\n');
console.log(`update metadata written: ${outPath} (channel=${metadata.channel})`);

