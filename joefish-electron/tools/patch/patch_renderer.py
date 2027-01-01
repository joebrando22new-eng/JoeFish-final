#!/usr/bin/env python3
"""Deterministic Section 3 renderer surgery.

Reads the pinned pristine v2.0.2 Vite bundle from tools/pristine/, applies the
Section 3 integration edits, and writes app/dist/index.html and
app/dist/assets/index-pv-O3qIi.js. Pristine hashes and exact-match replacement
counts are enforced so drift fails loudly instead of being half-applied.

Usage:
  python tools/patch/patch_renderer.py           # regenerate patched outputs
  python tools/patch/patch_renderer.py --check   # verify app/dist matches expected output
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "app" / "dist"
PRISTINE = ROOT / "tools" / "pristine"
JS_OUT = APP / "assets" / "index-pv-O3qIi.js"
HTML_OUT = APP / "index.html"
JS_SRC = PRISTINE / "index-pv-O3qIi.js"
HTML_SRC = PRISTINE / "index.html"

PRISTINE_SHA256 = {
    JS_SRC.name: "3418f3275731869e96cef37bf8eef456288b7a959d30ecd8fc5425bc78bbf40a",
    HTML_SRC.name: "b434b91130357482326230dec76ebc4f0d7e11ac2c7855a4092fc22b3807c9e5",
}


# Pinned outputs: any change to the replacement patterns must update these
# deliberately (and will fail --check until app/dist is regenerated + re-pinned).
EXPECTED_OUTPUT_SHA256 = {
    HTML_OUT.name: "c4528f6fa713c2c25bab2ccb7b3e7804240f081b2e55db03b15eacf0593cb8b2",
    JS_OUT.name: "c4826daede3065f8d44f3de6d610de0b0d5d4c336f963660ef56ae408b2fb0b2",
}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def apply_replacements(text: str, replacements, label: str) -> str:
    for i, (old, new) in enumerate(replacements, 1):
        count = text.count(old)
        if count != 1:
            raise SystemExit(
                f"[{label}] replacement #{i} expected 1 match, found {count}:\nOLD: {old[:200]}"
            )
        text = text.replace(old, new, 1)
    return text


def build_outputs() -> tuple[bytes, bytes]:
    js_raw = JS_SRC.read_bytes()
    html_raw = HTML_SRC.read_bytes()
    for name, raw in ((JS_SRC.name, js_raw), (HTML_SRC.name, html_raw)):
        actual = sha256_bytes(raw)
        expected = PRISTINE_SHA256[name]
        if actual != expected:
            raise SystemExit(
                f"Pristine source hash mismatch for {name}: {actual} != {expected}"
            )

    html = html_raw.decode("utf-8")
    html_repls = [
        # Accessibility: visually-hidden h1 so the document has a heading outline.
        (
            '<div id="root"></div>',
            '<h1 style="position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap">JoeFi$h 2.0 - Tactical Fish Table Command</h1><div id="root"></div>',
        ),
        (
            '<script type="module" crossorigin src="/assets/index-pv-O3qIi.js"></script>',
            '<script src="/assets/section3-bridge.js"></script>\n    <script type="module" crossorigin src="/assets/index-pv-O3qIi.js"></script>',
        ),
        # Self-hosted fonts: drop Google Fonts preconnects + remote stylesheet.
        ('<link rel="preconnect" href="https://fonts.googleapis.com" />', ""),
        ('<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />', ""),
        (
            'href="https://fonts.googleapis.com/css2?family=DM+Sans:ital,opsz,wght@0,9..40,400;0,9..40,500;0,9..40,600;0,9..40,700&family=JetBrains+Mono:wght@400;500;600;700&family=Plus+Jakarta+Sans:wght@600;700;800&display=swap"',
            'href="/fonts/fonts.css"',
        ),
    ]
    html_new = apply_replacements(html, html_repls, "index.html")

    s = js_raw.decode("utf-8")
    js_repls = [
        # 1. kl signature: add s3 flag and chainN counter
        (
            "function kl(t,s,a,n,r,i=Date.now()){const o=Ht[t],l=Number((n*o.costMultiplier).toFixed(2));",
            "function kl(t,s,a,n,r,i=Date.now(),s3=false){const o=Ht[t];let chainN=1;const l=Number((n*o.costMultiplier).toFixed(2));",
        ),
        # 2. kl primary damage: Section 3 uses 25 * costMultiplier HP per hit (no Drill boss bonus)
        (
            'const m=s.payoutOdds>=80&&!s.isBlocker,p=t==="DRILL"&&m?Math.round(o.baseDamage*1.25):o.baseDamage',
            'const m=s.payoutOdds>=80&&!s.isBlocker,p=s3?Number((25*o.costMultiplier).toFixed(2)):t==="DRILL"&&m?Math.round(o.baseDamage*1.25):o.baseDamage',
        ),
        # 3. kl chain lightning: primary + up to El-1 chain targets = count (3) Section 3 volley targets
        (
            ".slice(0,El),E=new Set(h.map(T=>T.target.id));",
            ".slice(0,s3?El-1:El),E=new Set(h.map(T=>T.target.id));s3&&(chainN=1+h.length);",
        ),
        # 4. kl chain damage: 25 * costMultiplier HP when s3
        (
            "const v=Math.max(0,T.hitPoints-Al);",
            "const v=Math.max(0,T.hitPoints-(s3?Number((25*o.costMultiplier).toFixed(2)):Al));",
        ),
        # 5. kl freeze splash skipped under s3 + chain volley effectiveBet
        (
            'return t==="FREEZE_BOMB"&&(f=i+wl,A=A.map(h=>{if(h.id===s.id||h.hitPoints<=0||h.isBlocker)return h;const E=Math.max(0,h.hitPoints-12);return E===0&&(d+=1,c+=Number((h.payoutOdds*n).toFixed(2))),{...h,hitPoints:E,shotsAbsorbed:h.shotsAbsorbed+1}})),{executed:!0,effectiveBet:l,',
            'return t==="FREEZE_BOMB"&&(f=i+wl,s3||(A=A.map(h=>{if(h.id===s.id||h.hitPoints<=0||h.isBlocker)return h;const E=Math.max(0,h.hitPoints-12);return E===0&&(d+=1,c+=Number((h.payoutOdds*n).toFixed(2))),{...h,hitPoints:E,shotsAbsorbed:h.shotsAbsorbed+1}}))),{executed:!0,effectiveBet:s3&&t==="CHAIN_LIGHTNING"?Number((n*o.costMultiplier*chainN).toFixed(2)):l,',
        ),
        # 6. q header: wId param and s3 flag into kl
        (
            "const q=(x,j)=>{const k=j??S.currentBet,$=Date.now(),Y=kl(ue,x,I,k,F,$);if(!Y.executed){",
            "const q=(x,j,wId)=>{const wEff=wId||ue,k=j??S.currentBet,$=Date.now(),Y=kl(wEff,x,I,k,F,$,L);if(!Y.executed){",
        ),
        # 7. q Golden Toad block: onOwnShot posterior/flash/kill/cooldown tracking, no frenzy 2x on se
        (
            'let se=Y.payout,Te=Y.updatedTargets,Ye=0;if(L){const Re=vl(H,x,le,Y.hitResult);if(U(Re.nextState),Y.payout>0&&Re.frenzyMultiplier>1&&(se=Number((Y.payout*Re.frenzyMultiplier).toFixed(2))),Y.hitResult==="DESTROYED"&&Zi(x)){',
            'let se=Y.payout,Te=Y.updatedTargets,Ye=0;if(L){wId&&ce(wEff),window.JoeFishS3&&window.JoeFishS3.onOwnShot({weaponId:wEff,primary:x,updatedTargets:Te,hitResult:Y.hitResult,primaryKilled:Y.hitResult==="DESTROYED",chainIds:(Y.chainArcPoints||[]).map(pt=>{const cf=Te.find(h=>h.id!==x.id&&h.x===pt.x&&h.y===pt.y);return cf?cf.id:null}).filter(v=>v!==null),chainKills:Y.chainKills});const Re=vl(H,x,le,Y.hitResult);if(U(Re.nextState),Y.hitResult==="DESTROYED"&&Zi(x)){',
        ),
        # 8. q shot record weaponId: wEff
        (
            "splashRadius:Ye>0?Ye:void 0,weaponId:ue,chainArcPoints:Y.chainArcPoints",
            "splashRadius:Ye>0?Ye:void 0,weaponId:wEff,chainArcPoints:Y.chainArcPoints",
        ),
        # 9. q history label: wEff shortLabel
        (
            'targetName:`${x.name}${ue!=="STANDARD"?` [${Ht[ue].shortLabel}]`:""}`',
            'targetName:`${x.name}${wEff!=="STANDARD"?` [${Ht[wEff].shortLabel}]`:""}`',
        ),
        # 10. Lt memo: Section 3 rankTargets without eo pool flat addition
        (
            "const Lt=b.useMemo(()=>{const x=Wn(I,S.turret,S.currentBet);return L?x.map(j=>{if(j.isOccluded||j.target.isBlocker)return j;const k=eo(j.target,H);if(k<=0)return j;const $=Number((j.ev+k).toFixed(2));return{...j,ev:$,target:{...j.target,ev:$}}}).sort((j,k)=>k.ev-j.ev):x},[I,S.turret,S.currentBet,L,H])",
            "const Lt=b.useMemo(()=>{const x=Wn(I,S.turret,S.currentBet);return L&&window.JoeFishS3?window.JoeFishS3.rankTargets(I,S.currentBet,F,ue,S.turret,x):x},[I,S.turret,S.currentBet,L,H,F,ue])",
        ),
        # 11. hc seat EV map: Section 3 evalTarget without eo pool flat addition
        (
            ".map(C=>{if(!n||C.isOccluded||C.target.isBlocker)return C;const I=eo(C.target,n);return I>0?{...C,ev:Number((C.ev+I).toFixed(2))}:C}).filter(C=>!C.target.isBlocker&&C.target.hitPoints>0)",
            '.map(C=>{if(!n||C.isOccluded||C.target.isBlocker)return C;if(window.JoeFishS3){const r3=window.JoeFishS3.evalTarget(C.target,s,1,null,"STANDARD");return{...C,ev:Number(r3.ev.toFixed(2)),ratio:r3.ratio}}return C}).filter(C=>!C.target.isBlocker&&C.target.hitPoints>0)',
        ),
        # 12. us auto-fire: Section 3 autoGate before legacy Wn/minEV logic
        (
            'if(Ie.phase==="TAKE_IN"&&We.getConfig().autoLeaveOnTakeIn){R("SPECTATING"),ls("Take-In phase active; holding fire to protect bankroll");return}const x=Ht[ue].piercesBlockers,',
            'if(Ie.phase==="TAKE_IN"&&We.getConfig().autoLeaveOnTakeIn){R("SPECTATING"),ls("Take-In phase active; holding fire to protect bankroll");return}if(L&&window.JoeFishS3){window.JoeFishS3.updateContext({chips:F,bet:S.currentBet,minBankroll:S.minBankroll,startChipsDollars:G,hooked:Ne==="LIVE_DISPLAY"&&Fe!==null});const g=window.JoeFishS3.autoGate({targets:I,chips:F,bet:S.currentBet,minBankroll:S.minBankroll,isHooked:Ne==="LIVE_DISPLAY"&&Fe!==null,startChipsDollars:G});if(!g.allow||!g.target){R("SCANNING");return}R("FIRING"),q(g.target,g.bet,g.weaponId);return}const x=Ht[ue].piercesBlockers,',
        ),
        # 13. ka ref + Section 3 500ms tick engine effect
        (
            "const ka=b.useRef({targets:I,turret:S.turret,currentBet:S.currentBet});ka.current={targets:I,turret:S.turret,currentBet:S.currentBet},b.useEffect(()=>{",
            'const ka=b.useRef({targets:I,turret:S.turret,currentBet:S.currentBet,isGoldenToad:L,bankroll:F,sessionStart:G,minBankroll:S.minBankroll,hooked:Ne==="LIVE_DISPLAY"&&Fe!==null,profitTarget:ie});ka.current={targets:I,turret:S.turret,currentBet:S.currentBet,isGoldenToad:L,bankroll:F,sessionStart:G,minBankroll:S.minBankroll,hooked:Ne==="LIVE_DISPLAY"&&Fe!==null,profitTarget:ie},b.useEffect(()=>{if(!L)return;const S3=window.JoeFishS3;if(!S3)return;S3.setEnabled(true),S3.updateContext({chips:F,bet:S.currentBet,minBankroll:S.minBankroll,hooked:Ne==="LIVE_DISPLAY"&&Fe!==null}),S3.resetEngine({startChips:G,clearLogs:false});const id=setInterval(()=>{const c=ka.current,S3b=window.JoeFishS3;if(!S3b)return;const snap=nt.current.getSnapshot(),cb=snap&&snap.confirmedBalance,chipsNow=(c.hooked&&typeof cb==="number"&&cb>0)?cb:c.bankroll;S3b.tickStep({targets:c.targets,chips:chipsNow,bet:c.currentBet,minBankroll:c.minBankroll,hooked:c.hooked,startChipsDollars:c.sessionStart,profitTarget:c.profitTarget})},500);return()=>{clearInterval(id),S3.setEnabled(false)}},[L]),b.useEffect(()=>{',
        ),
        # 14. rival shot hook into Section 3 (flash + DMG_CUT damage + kills)
        (
            "const{targets:j,turret:k,currentBet:$}=ka.current,Y=Ml(j,k,$);if(!Y.fired||!Y.target)return;if(O(Y.updatedTargets),",
            "const{targets:j,turret:k,currentBet:$}=ka.current,Y=Ml(j,k,$);if(!Y.fired||!Y.target)return;if(ka.current.isGoldenToad&&window.JoeFishS3){window.JoeFishS3.onRivalShot(Y)}if(O(Y.updatedTargets),",
        ),
        # 15. go live CV fire gate (canLiveFire fail-closed + noteLiveShot)
        (
            'go=(x,j)=>{const k=Ne==="LIVE_DISPLAY"&&Fe!==null,$=k||ne.forceFireOverride!==!1;if(F<S.currentBet&&!$){at("SAFETY_STOP");return}',
            'go=(x,j)=>{const k=Ne==="LIVE_DISPLAY"&&Fe!==null,S3=window.JoeFishS3;if(L&&S3){const cb=nt.current.getSnapshot().confirmedBalance,chipsD=(k&&typeof cb==="number"&&cb>0)?cb:F,betD=S.currentBet;if(!(j&&j.isSweepProbe)&&!S3.canLiveFire(x,chipsD,betD,k)){R("SCANNING");return}S3.noteLiveShot(x,ue,chipsD,betD,(j==null?void 0:j.aimX)??x.x,(j==null?void 0:j.aimY)??x.y)}const $=k||ne.forceFireOverride!==!1;if(F<S.currentBet&&!$){at("SAFETY_STOP");return}',
        ),
        # 16. Vc destructure: add onCvEntitiesChange
        (
            "Vc=({config:t,botState:s,bankroll:a,isAutoFireActive:n=!1,onUpdateConfig:r,onTogglePower:i,onFireShot:o,onBestTargetChange:l,onShotEvaluationCheckpoint:c,onBalanceRoiPulse:d,onEvalProgressChange:u,onCvMetricsChange:f,onGlyphScanReport:m,",
            "Vc=({config:t,botState:s,bankroll:a,isAutoFireActive:n=!1,onUpdateConfig:r,onTogglePower:i,onFireShot:o,onBestTargetChange:l,onShotEvaluationCheckpoint:c,onBalanceRoiPulse:d,onEvalProgressChange:u,onCvMetricsChange:f,onCvEntitiesChange:cvCb,onGlyphScanReport:m,",
        ),
        # 17. Vc er.current ref: add onCvEntitiesChange
        (
            "er.current={onFireShot:o,onBestTargetChange:l,onShotEvaluationCheckpoint:c,onBalanceRoiPulse:d,onEvalProgressChange:u,onCvMetricsChange:f,",
            "er.current={onFireShot:o,onBestTargetChange:l,onShotEvaluationCheckpoint:c,onBalanceRoiPulse:d,onEvalProgressChange:u,onCvMetricsChange:f,onCvEntitiesChange:cvCb,",
        ),
        # 18. Vc loop: emit Je.entities to onCvEntitiesChange
        (
            "(ir=q.onBestTargetChange)==null||ir.call(q,Je.bestTarget)",
            "(ir=q.onBestTargetChange)==null||ir.call(q,Je.bestTarget),q.onCvEntitiesChange&&q.onCvEntitiesChange(Je.entities)",
        ),
        # 19. Hd JSX passing onCvEntitiesChange -> JoeFishS3.setLiveTargets
        (
            "onCvMetricsChange:Gr,onGlyphScanReport:Da,",
            "onCvMetricsChange:Gr,onCvEntitiesChange:x=>{window.JoeFishS3&&window.JoeFishS3.setLiveTargets(x)},onGlyphScanReport:Da,",
        ),
        # 20. Remove the dedicated sonar sound hook entirely (empty stub, no callers)
        ("playWindowsSonarSound(s,a){}", ""),
        # 21. Silence the whole WebAudio alert engine at the source; visual notify() alerts retained
        (
            'getAudioContext(){if(typeof window>"u")return null;try{if(!this.ctx){const s=window.AudioContext||window.webkitAudioContext;s&&(this.ctx=new s)}return this.ctx&&this.ctx.state==="suspended"&&this.ctx.resume().catch(()=>{}),this.ctx}catch{return null}}',
            "getAudioContext(){return null}",
        ),
        # 22. Silence the reticle lock beeper
        (
            "if(Dt)try{const Ae=window.AudioContext",
            "if(Dt)return;try{const Ae=window.AudioContext",
        ),
        # 23. Silence the settings square-wave beeper
        (
            "M=(L=440,F=100)=>{if(c)try{",
            "M=(L=440,F=100)=>{if(c)return;try{",
        ),
        # 24. Silence the settings chime helper
        (
            "S=()=>{if(c)try{const L=B();",
            "S=()=>{if(c)return;try{const L=B();",
        ),
        # 25-27. Retire sonar UI labels
        ('children:"Win32 WASAPI Sonar Sound"', 'children:"Win32 WASAPI Audio Alerts"'),
        ('children:"Sonar Sound"', 'children:"Audio Alerts"'),
        ('children:"ZERO SONAR"', 'children:"SOUND OFF"'),
        # 29. Offline mode: jf-offline-mode=1 (feature flag) skips the Gemini call entirely
        (
            'f=await fetch("https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent",{method:"POST",headers:{"Content-Type":"application/json","x-goog-api-key":n},body:JSON.stringify({contents:[{parts:[{text:u}]}]})});',
            'f=await(window.localStorage&&window.localStorage.getItem("jf-offline-mode")==="1"?Promise.resolve({ok:false,json:async()=>({})}):fetch("https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent",{method:"POST",headers:{"Content-Type":"application/json","x-goog-api-key":n},body:JSON.stringify({contents:[{parts:[{text:u}]}]})}));',
        ),
        # 30. Carry target/weapon identity on every fire IPC for the main-process dedupe guard
        (
            "Le.fireWin32Shot({normX:_t.normX",
            "Le.fireWin32Shot({targetId:x.id,weaponId:wEff,normX:_t.normX",
        ),
        # 31. getDisplayMedia: drop displaySurface:"browser" (invalid capture constraints under setDisplayMediaRequestHandler)
        (
            'getDisplayMedia({video:{displaySurface:"browser",frameRate:{ideal:60}},audio:!1})',
            'getDisplayMedia({video:{frameRate:{ideal:30}},audio:!1})',
        ),
    ]
    s_new = apply_replacements(s, js_repls, "bundle")
    # 28. Scrub every remaining "sonar" reference (strings, comments, embedded
    # downloadable-source blobs) so no sonar naming survives anywhere in the bundle.
    s_new = s_new.replace("SONAR", "SOUND").replace("Sonar", "Sound").replace("sonar", "sound")
    for name, text in ((HTML_OUT.name, html_new), (JS_OUT.name, s_new)):
        actual = sha256_bytes(text.encode("utf-8"))
        expected = EXPECTED_OUTPUT_SHA256[name]
        if actual != expected:
            raise SystemExit(
                f"Patched output hash drift for {name}: {actual} != pinned {expected}. "
                "If the 19 replacement patterns changed intentionally, regenerate and re-pin EXPECTED_OUTPUT_SHA256."
            )
    return html_new.encode("utf-8"), s_new.encode("utf-8")


def main() -> int:
    check = "--check" in sys.argv[1:]
    html_new, js_new = build_outputs()
    if check:
        mismatches = []
        for path, expected in ((HTML_OUT, html_new), (JS_OUT, js_new)):
            actual = path.read_bytes() if path.exists() else b""
            if actual != expected:
                mismatches.append(f"{path.relative_to(ROOT)} (sha256 {sha256_bytes(actual)} != {sha256_bytes(expected)})")
        if mismatches:
            print("Renderer patch drift: " + "; ".join(mismatches), file=sys.stderr)
            print("Run: python tools/patch/patch_renderer.py", file=sys.stderr)
            return 1
        print(
            "renderer patch OK: index.html=%s index-pv-O3qIi.js=%s"
            % (sha256_bytes(html_new)[:16], sha256_bytes(js_new)[:16])
        )
        return 0

    HTML_OUT.write_bytes(html_new)
    JS_OUT.write_bytes(js_new)
    print(
        "renderer patched: index.html=%s index-pv-O3qIi.js=%s"
        % (sha256_bytes(html_new), sha256_bytes(js_new))
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
