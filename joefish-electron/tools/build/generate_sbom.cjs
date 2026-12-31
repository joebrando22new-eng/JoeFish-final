'use strict';

/**
 * Minimal CycloneDX SBOM from package-lock.json + engine requirements.
 * Usage: node tools/build/generate_sbom.cjs <output.json> [rootDir]
 */
const fs = require('fs');
const path = require('path');

const outPath = process.argv[2];
const root = path.resolve(process.argv[3] || path.join(__dirname, '..', '..'));
if (!outPath) {
  console.error('Usage: node generate_sbom.cjs <output.json> [rootDir]');
  process.exit(2);
}

const components = [];
const lockPath = path.join(root, 'package-lock.json');
try {
  const lock = JSON.parse(fs.readFileSync(lockPath, 'utf8'));
  const packages = lock.packages || {};
  for (const [p, meta] of Object.entries(packages)) {
    if (!p.startsWith('node_modules/') || !meta || !meta.version) continue;
    const name = p.slice('node_modules/'.length).split('/node_modules/').pop();
    components.push({
      type: 'library',
      'bom-ref': `pkg:npm/${name}@${meta.version}`,
      name,
      version: meta.version,
      purl: `pkg:npm/${name}@${meta.version}`,
      scope: meta.dev ? 'optional' : 'required',
    });
  }
} catch (err) {
  console.error('generate_sbom: package-lock unreadable:', err && err.message ? err.message : err);
}

try {
  const reqText = fs.readFileSync(path.join(root, 'engine-daemon', 'requirements.txt'), 'utf8');
  for (const line of reqText.split(/\r?\n/)) {
    const m = /^\s*([A-Za-z0-9_.\-]+)==([^\s#]+)/.exec(line.trim());
    if (!m) continue;
    components.push({
      type: 'library',
      'bom-ref': `pkg:pypi/${m[1]}@${m[2]}`,
      name: m[1],
      version: m[2],
      purl: `pkg:pypi/${m[1]}@${m[2]}`,
      scope: 'optional',
    });
  }
} catch {}

components.sort((a, b) => a['bom-ref'].localeCompare(b['bom-ref']));
const sbom = {
  bomFormat: 'CycloneDX',
  specVersion: '1.5',
  version: 1,
  metadata: {
    timestamp: new Date().toISOString(),
    tools: [{ vendor: 'JoeFish Systems', name: 'generate_sbom.cjs', version: '1.0.0' }],
    component: { type: 'application', name: 'JoeFish 2.0', version: fs.readFileSync(path.join(root, 'VERSION'), 'utf8').trim() },
  },
  components,
};
fs.mkdirSync(path.dirname(path.resolve(outPath)), { recursive: true });
fs.writeFileSync(outPath, JSON.stringify(sbom, null, 2) + '\n');
console.log(`SBOM written: ${outPath} (${components.length} components)`);
