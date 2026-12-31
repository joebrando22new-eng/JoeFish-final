#!/usr/bin/env bash
# Field-state overlay, validateFields passthrough, and the tuner A/B harness.
set -euo pipefail
cd "$(dirname "$0")/.."
die() { printf '\nFAILED: %s\n' "$1" >&2; exit 1; }
[[ -f joefish-electron/app/electron/main.cjs ]] || die "run from the repo root"
[[ -f joefish-electron/app/dist/assets/section3-bridge.js ]] || die "bridge missing"
command -v python3 >/dev/null || die "python3 required"

echo "== main.cjs: validateFields passthrough =="
python3 - <<'PYEOF'
import pathlib, sys
p = pathlib.Path("joefish-electron/app/electron/main.cjs")
s = p.read_text(encoding="utf-8")
if "validateFields: p.validateFields === true" in s:
    print("  = already patched")
else:
    anchor = "        cmd: 'step',\n        ...p,\n"
    if s.count(anchor) != 1:
        print(f"  ! anchor matched {s.count(anchor)}x"); raise SystemExit(1)
    p.write_text(s.replace(anchor, anchor + "        validateFields: p.validateFields === true,\n", 1), encoding="utf-8")
    print("  ~ patched")
PYEOF

echo "== bridge: append field panel =="
BR=joefish-electron/app/dist/assets/section3-bridge.js
if grep -qF 'JF_FIELD_PANEL' "$BR"; then
  echo "  = already appended"
else
  cat >> "$BR" <<'JSEOF'

/* ---- JF_FIELD_PANEL: field-state overlay + validateFields flag (appended) ---- */
(function () {
  'use strict';
  var root = typeof window !== 'undefined' ? window : null;
  if (!root || root.__jfFieldPanel) return;
  root.__jfFieldPanel = true;

  var HOLD_MS = 8000;
  var panel = null, holdTimer = 0;
  var state = { buckets: [], tuning: {}, sigma: null, valid: null };

  function flag(key) {
    try { return root.localStorage.getItem(key) === '1'; } catch (e) { return false; }
  }
  function setFlag(key, on) {
    try { on ? root.localStorage.setItem(key, '1') : root.localStorage.removeItem(key); } catch (e) {}
  }

  function ensure() {
    if (panel && panel.isConnected) return panel;
    if (!document.body) return null;
    panel = document.createElement('div');
    panel.id = 'jf-field-panel';
    panel.style.cssText = [
      'position:fixed', 'left:12px', 'bottom:12px', 'z-index:2147483000',
      'font:11px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace',
      'color:#cfe8d8', 'background:rgba(8,14,12,.9)', 'border:1px solid #2a4a3c',
      'border-radius:6px', 'padding:8px 10px', 'min-width:240px', 'max-width:340px',
      'white-space:pre-wrap', 'pointer-events:auto', 'box-shadow:0 6px 24px rgba(0,0,0,.5)'
    ].join(';');
    document.body.appendChild(panel);
    return panel;
  }

  function pct(v) { return (v * 100).toFixed(1) + '%'; }

  function render() {
    var el = ensure();
    if (!el) return;
    var lines = ['FIELD STATE  ctrl+shift+F hides', ''];
    if (state.valid) {
      lines.push(state.valid.ok ? 'validation: pass' : 'validation: REFUSED - ' + state.valid.reason);
      lines.push('');
    }
    lines.push('validation flag: ' + (flag('jf-validate-fields') ? 'on  (ctrl+shift+V)' : 'off (ctrl+shift+V)'));
    lines.push('');
    if (state.buckets.length) {
      lines.push('top buckets (roi / n)');
      state.buckets.forEach(function (b) {
        lines.push('  ' + b.key + '  ' + pct(b.roi) + '  n=' + b.n + (b.known ? '' : ' (thin)'));
      });
    } else {
      lines.push('no buckets recorded yet');
    }
    lines.push('');
    var ks = Object.keys(state.tuning || {});
    lines.push(ks.length ? 'knobs: ' + ks.map(function (k) {
      return k + '=' + (typeof state.tuning[k] === 'number' ? state.tuning[k].toFixed(3) : state.tuning[k]);
    }).join(' ') : 'knobs: (engine not reset)');
    if (state.sigma != null) lines.push('sigma: ' + state.sigma);
    el.textContent = lines.join('\n');
  }

  function show(ms) {
    render();
    var el = ensure();
    if (!el) return;
    el.style.display = 'block';
    clearTimeout(holdTimer);
    if (ms) holdTimer = setTimeout(function () {
      if (!flag('jf-field-panel')) el.style.display = 'none';
    }, ms);
  }

  function hide() {
    if (panel) panel.style.display = 'none';
  }

  function onResponse(r) {
    if (!r || typeof r !== 'object') return;
    if (r.fieldState) {
      state.buckets = Array.isArray(r.fieldState.memory) ? r.fieldState.memory : [];
      state.tuning = r.fieldState.tuning || {};
      state.sigma = r.fieldState.sigma == null ? null : r.fieldState.sigma;
    }
    if (r.fieldValid) state.valid = r.fieldValid;
    if (flag('jf-field-panel')) show(0);
    else if (r.fieldValid && r.fieldValid.ok === false) show(HOLD_MS);
    else if (r.fieldState) render();
  }

  function wrap() {
    var b = root.JoeFishS3;
    if (!b || b.__jfWrapped) return !!b;
    var proto = Object.getPrototypeOf(b);
    var orig = proto && proto._enqueueDaemonStep;
    if (typeof orig !== 'function') return false;
    proto._enqueueDaemonStep = function (msg) {
      try {
        if (msg && typeof msg === 'object') msg.validateFields = flag('jf-validate-fields');
      } catch (e) {}
      var out = orig.apply(this, arguments);
      if (out && typeof out.then === 'function') {
        return out.then(function (r) { try { onResponse(r); } catch (e) {} return r; });
      }
      return out;
    };
    b.__jfWrapped = true;
    return true;
  }

  if (typeof root.addEventListener === 'function') root.addEventListener('keydown', function (e) {
    if (!e.ctrlKey || !e.shiftKey) return;
    var k = (e.key || '').toLowerCase();
    if (k === 'f') {
      var on = !flag('jf-field-panel');
      setFlag('jf-field-panel', on);
      on ? show(0) : hide();
      e.preventDefault();
    } else if (k === 'v') {
      var von = !flag('jf-validate-fields');
      setFlag('jf-validate-fields', von);
      if (flag('jf-field-panel')) render();
      e.preventDefault();
    }
  });

  root.JoeFishS3 && (root.JoeFishS3.showFieldPanel = function (on) {
    setFlag('jf-field-panel', on !== false);
    on === false ? hide() : show(0);
  });

  var tries = 0;
  (function boot() {
    if (wrap() || ++tries > 40) return;
    setTimeout(boot, 250);
  })();

  if (flag('jf-field-panel')) show(0);
})();
JSEOF
  echo "  + appended"
fi

echo "== A/B harness =="
if [[ -f joefish-electron/tools/verify/tuner_ab.py ]]; then
  echo "  = present"
else
  die "tuner_ab.py missing - copy it from the previous message first"
fi

echo "== selfcheck =="
python3 joefish-electron/tools/verify/tuner_ab.py --selfcheck --ticks 1500

echo "== renderer pin check (bridge is unpinned, so this must still pass) =="
python3 joefish-electron/tools/patch/patch_renderer.py --check
echo "OK"
