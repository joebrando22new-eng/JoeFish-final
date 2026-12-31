'use strict';

/**
 * Flip Electron fuses on the packaged executable to their hardened values.
 * Run after electron-builder + rcedit stamping, before optional signing.
 *
 *  RunAsNode                        false
 *  EnableCookieEncryption           true
 *  EnableNodeOptionsEnvironmentVar  false
 *  EnableNodeCliInspectArguments    false
 *  EnableEmbeddedAsarIntegrity      true
 *  OnlyLoadAppFromAsar              true
 *  LoadBrowserProcessSpecificV8...  false
 *  GrantFileProtocolExtraPrivileges false
 */
const fs = require('fs');
const path = require('path');

let flipFuses;
let getCurrentFuseWire;
let FuseV1Options;
let FuseVersion;
try {
  ({ flipFuses, getCurrentFuseWire, FuseV1Options, FuseVersion } = require('@electron/fuses'));
} catch (err) {
  console.error('flip_fuses: @electron/fuses is not installed:', err && err.message ? err.message : err);
  process.exit(1);
}

const exePath =
  process.argv[2] || path.resolve(__dirname, '..', '..', 'out', 'win-unpacked', 'JoeFish.exe');
if (!fs.existsSync(exePath)) {
  console.error('flip_fuses: executable not found:', exePath);
  process.exit(1);
}

// FuseState values from @electron/fuses constants (not re-exported by index).
const FuseState = { DISABLE: 48, ENABLE: 49 };

const EXPECTED = {
  [FuseV1Options.RunAsNode]: FuseState.DISABLE,
  [FuseV1Options.EnableCookieEncryption]: FuseState.ENABLE,
  [FuseV1Options.EnableNodeOptionsEnvironmentVariable]: FuseState.DISABLE,
  [FuseV1Options.EnableNodeCliInspectArguments]: FuseState.DISABLE,
  [FuseV1Options.EnableEmbeddedAsarIntegrityValidation]: FuseState.ENABLE,
  [FuseV1Options.OnlyLoadAppFromAsar]: FuseState.ENABLE,
  [FuseV1Options.LoadBrowserProcessSpecificV8Snapshot]: FuseState.DISABLE,
  [FuseV1Options.GrantFileProtocolExtraPrivileges]: FuseState.DISABLE,
};

(async () => {
  // Electron 45 ships a 9th fuse that @electron/fuses 1.8 does not model;
  // flip the 8 known fuses and leave the unknown one at its Electron default,
  // then read the wire back and verify every known fuse.
  await flipFuses(exePath, {
    version: FuseVersion.V1,
    strictlyRequireAllFuses: false,
    [FuseV1Options.RunAsNode]: false,
    [FuseV1Options.EnableCookieEncryption]: true,
    [FuseV1Options.EnableNodeOptionsEnvironmentVariable]: false,
    [FuseV1Options.EnableNodeCliInspectArguments]: false,
    [FuseV1Options.EnableEmbeddedAsarIntegrityValidation]: true,
    [FuseV1Options.OnlyLoadAppFromAsar]: true,
    [FuseV1Options.LoadBrowserProcessSpecificV8Snapshot]: false,
    [FuseV1Options.GrantFileProtocolExtraPrivileges]: false,
  });
  const wire = await getCurrentFuseWire(exePath);
  for (const [idx, want] of Object.entries(EXPECTED)) {
    if (wire[idx] !== want) {
      throw new Error(`fuse ${idx} read-back mismatch: got ${wire[idx]}, want ${want} (wire=${JSON.stringify(wire)})`);
    }
  }
  console.log('fuses flipped + verified (hardened):', exePath, 'wire=', JSON.stringify(wire));
})().catch((err) => {
  console.error('flip_fuses failed:', err && err.stack ? err.stack : err);
  process.exit(1);
});
