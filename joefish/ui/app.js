const $ = s => document.querySelector(s);
const api = (p, m = "GET", b) => fetch(p, { method: m, headers: { "Content-Type": "application/json" },
  body: b ? JSON.stringify(b) : undefined }).then(r => r.json()).catch(() => ({}));
const SLUG = "golden_toad";
const SPEC = { url: "https://dragonfury.club" };

document.querySelectorAll("nav button").forEach(b => b.onclick = () => {
  document.querySelectorAll("nav button").forEach(x => x.classList.toggle("on", x === b));
  ["run","cal","tune","learn","notes"].forEach(t => $("#" + t).hidden = t !== b.dataset.tab);
  if (b.dataset.tab === "cal") loadProfileCal();
  if (b.dataset.tab === "notes") loadNotes();
  if (b.dataset.tab === "learn") { loadLearn(); loadReturns(); }
});

$("#feed").src = "/api/stream?" + Date.now();
$("#go").onclick = () => api("/api/start", "POST", { dry: false, adapter: "browser", spec: SPEC, slug: SLUG });
$("#dry").onclick = () => api("/api/start", "POST", { dry: true, adapter: "browser", spec: SPEC, slug: SLUG });
$("#halt").onclick = () => api("/api/stop", "POST");
$("#runAttempts").onclick = () => api("/api/attempts/start", "POST", { adapter: "browser", spec: SPEC, slug: SLUG });
$("#stopAttempts").onclick = () => api("/api/attempts/stop", "POST");
document.addEventListener("keydown", (e) => {
  if (e.key === "F8") { e.preventDefault(); api("/api/panic", "POST"); }
});

setInterval(async () => {
  const s = await api("/api/status");
  $("#pill").textContent = s.paused ? "paused" : (s.state || "idle");
  $("#pill").className = s.state || "idle";
  $("#balance").textContent = s.balance ?? "—";
  $("#wager").textContent = s.wager ?? 1;
  $("#spm").textContent = s.spm ?? 0;
  $("#rtp").textContent = s.rtp ? (s.rtp * 100).toFixed(1) + "%" : "—";
  $("#err").textContent = s.error || "";
  $("#note").textContent = s.note || "";
  if (s.log) $("#log").textContent = s.log.concat(($("#log").textContent || "").split("\n")).slice(0, 80).join("\n");
  $("#acc").textContent = `${s.others ?? 0} other seats · ${s.shots ?? 0} shots`;
  const vr = typeof s.veto_rate === "number" ? s.veto_rate : null;
  const vb = $("#veto");
  vb.textContent = vr === null ? "—" : (vr * 100).toFixed(0) + "%";
  vb.style.color = vr === null ? "" : vr >= 0.25 ? "#f85149" : vr >= 0.10 ? "#f0a63c" : "";
  vb.title = vr === null ? "" : `${s.veto ?? 0} of the last 200 decisions suppressed by field memory`;
}, 900);

const TUNE = { fps: 1, bullet_speed_px_s: 10, hysteresis: .01, still_px: 1, reaction_ms: 1,
  "tremor.sigma_px": .1, "tremor.saccade_p": .01, "goal.fraction": .01, "goal.target": 10,
  "goal.max_attempts": 1, "goal.max_spend": 10, "coach.every_s": 1, "jackpot.chase_ratio": .1 };
(async () => {
  const c = await api("/api/config");
  $("#tuneGrid").innerHTML = Object.keys(TUNE).map(k => {
    const [a, b] = k.split("."); const v = b ? c[a]?.[b] : c[a];
    return `<div><label>${k}</label><input data-k="${k}" type="number" step="${TUNE[k]}" value="${v ?? ""}"></div>`;
  }).join("");
})();
$("#saveTune").onclick = () => {
  const patch = {};
  document.querySelectorAll("#tuneGrid input").forEach(i => {
    const [a, b] = i.dataset.k.split("."); const v = parseFloat(i.value);
    if (isNaN(v)) return;
    if (b) (patch[a] ||= {})[b] = v; else patch[a] = v;
  });
  api("/api/config", "PUT", patch);
};

const ROLE_COLORS = { table: "#f0a63c", balance: "#3fb950", wager: "#58a6ff", cannon: "#f85149" };
let cal = { img: null, scale: 900 / 1366, boxes: [], drag: null, rect: null };

function boxesFromProfile(prof) {
  const rect = prof.rect || [0, 115, 1366, 625];
  const [ox, oy] = [rect[0], rect[1]];
  const boxes = [];
  if (prof.hud_fields?.balance) {
    const [x, y, w, h] = prof.hud_fields.balance;
    boxes.push({ x: ox + x, y: oy + y, w, h, role: "balance" });
  }
  if (prof.hud_fields?.wager) {
    const [x, y, w, h] = prof.hud_fields.wager;
    boxes.push({ x: ox + x, y: oy + y, w, h, role: "wager" });
  }
  if (prof.cannon_anchor) {
    const [cx, cy] = prof.cannon_anchor;
    boxes.push({ x: ox + cx - 18, y: oy + cy - 18, w: 36, h: 36, role: "cannon" });
  }
  return { rect, boxes };
}

async function loadProfileCal(keepImg = true) {
  const prof = await api("/api/profile/" + SLUG);
  if (!prof || !prof.rect) return;
  const { rect, boxes } = boxesFromProfile(prof);
  cal.rect = rect;
  cal.boxes = boxes;
  const cv = $("#cv");
  if (!keepImg || !cal.img) {
    const w = 1366, h = 768;
    cal.scale = Math.min(1, 900 / w);
    cv.width = Math.round(w * cal.scale);
    cv.height = Math.round(h * cal.scale);
  }
  draw();
}

$("#cap").onclick = async () => {
  const s = await api("/api/capture", "POST");
  if (!s.image) return $("#calOut").textContent = s.error || "capture failed";
  const prof = await api("/api/profile/" + SLUG);
  const pre = prof && prof.rect ? boxesFromProfile(prof) : { rect: s.rect, boxes: [] };
  const im = new Image();
  im.onload = () => {
    const cv = $("#cv"), scale = Math.min(1, 900 / im.width);
    cal = { img: im, scale, boxes: pre.boxes, drag: null, rect: s.rect || pre.rect };
    cv.width = Math.round(im.width * scale);
    cv.height = Math.round(im.height * scale);
    draw();
  };
  im.src = "data:image/png;base64," + s.image;
};

function draw() {
  const cv = $("#cv"), x = cv.getContext("2d");
  x.clearRect(0, 0, cv.width, cv.height);
  if (cal.img) {
    x.drawImage(cal.img, 0, 0, cv.width, cv.height);
  } else {
    x.fillStyle = "#0b0f14";
    x.fillRect(0, 0, cv.width, cv.height);
  }
  const paint = (r, color, label) => {
    const sx = r.x * cal.scale, sy = r.y * cal.scale, sw = r.w * cal.scale, sh = r.h * cal.scale;
    x.strokeStyle = color; x.lineWidth = 2;
    x.strokeRect(sx, sy, sw, sh);
    if (label) {
      x.fillStyle = color; x.font = "11px ui-sans-serif, system-ui, sans-serif";
      x.fillText(label, sx + 3, Math.max(12, sy - 4));
    }
  };
  if (cal.rect) paint({ x: cal.rect[0], y: cal.rect[1], w: cal.rect[2], h: cal.rect[3] }, ROLE_COLORS.table, "table");
  cal.boxes.forEach(b => paint(b, ROLE_COLORS[b.role] || "#58a6ff", b.role));
  if (cal.drag) paint(cal.drag, "#fff", cal.drag.role);
}

const pos = e => { const r = $("#cv").getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; };
$("#cv").onpointerdown = e => { const p = pos(e);
  cal.drag = { x: p.x / cal.scale, y: p.y / cal.scale, w: 0, h: 0, role: $("#role").value }; };
$("#cv").onpointermove = e => { if (!cal.drag) return; const p = pos(e);
  cal.drag.w = p.x / cal.scale - cal.drag.x; cal.drag.h = p.y / cal.scale - cal.drag.y; draw(); };
$("#cv").onpointerup = () => { if (!cal.drag) return; const d = cal.drag; cal.drag = null;
  if (Math.abs(d.w) < 6 || Math.abs(d.h) < 6) return draw();
  if (d.w < 0) { d.x += d.w; d.w = -d.w; } if (d.h < 0) { d.y += d.h; d.h = -d.h; }
  const box = { x: Math.round(d.x), y: Math.round(d.y), w: Math.round(d.w), h: Math.round(d.h), role: d.role };
  if (box.role === "table") {
    cal.rect = [box.x, box.y, box.w, box.h];
  } else {
    cal.boxes = cal.boxes.filter(b => b.role !== box.role);
    cal.boxes.push(box);
  }
  draw(); };
$("#clearCal").onclick = () => { cal.boxes = []; draw(); };
$("#saveCal").onclick = () => {
  const rect = cal.rect || [0, 0, 1366, 768];
  const [ox, oy] = [rect[0], rect[1]];
  const hud = {};
  const out = { rect, hud_fields: hud };
  cal.boxes.forEach(b => {
    const rx = Math.round(b.x - ox), ry = Math.round(b.y - oy);
    if (b.role === "cannon") out.cannon_anchor = [Math.round(rx + b.w / 2), Math.round(ry + b.h / 2)];
    else if (b.role !== "table") hud[b.role] = [rx, ry, b.w, b.h];
  });
  api("/api/profile/" + SLUG, "PUT", out).then(() => $("#calOut").textContent = "saved");
};
$("#impOverlay").onclick = async () => {
  const d = await api("/api/overlay?lang=" + encodeURIComponent($("#lang").value), "POST");
  $("#impRows").innerHTML = (d.rows || []).map(r =>
    `<tr><td><input value="${r.name}"></td><td><input type="number" value="${r.value}"></td>
     <td><input type="number" value="${r.shots_est}"></td></tr>`).join("");
  $("#impLadder").value = (d.ladder || []).join(", ");
  $("#impAmmo").value = d.ammo ?? ""; $("#impRefill").value = d.refill_cost ?? "";
  $("#impWarn").textContent = (d.warnings || []).join(" · ");
};
$("#applyOverlay").onclick = () => api(`/api/profile/${SLUG}/apply`, "POST", {
  rows: [...document.querySelectorAll("#impRows tr")].map(tr => {
    const i = tr.querySelectorAll("input");
    return { name: i[0].value, value: +i[1].value, shots_est: +i[2].value };
  }).filter(r => r.name && r.value > 0),
  ladder: $("#impLadder").value.split(",").map(s => parseFloat(s.trim())).filter(Boolean),
  ammo: parseInt($("#impAmmo").value) || null,
  refill_cost: parseFloat($("#impRefill").value) || null
}).then(() => $("#impWarn").textContent = "applied");
$("#runCost").onclick = () => api(`/api/costcal/${SLUG}`, "POST")
  .then(d => $("#calOut").textContent = JSON.stringify(d));

async function loadLearn() {
  const d = await api("/api/learn");
  $("#learnMeta").textContent = `${d.others} other seats · ${d.n} learned · ${d.hits} kills`;
  drawVeto(await api("/api/veto_trace"));
  $("#learnRows").innerHTML = (d.read || []).map(r =>
    `<tr><td>${r.cls}</td><td>${r.n}</td><td>${(r.rate * 100).toFixed(1)}%</td></tr>`).join("");
  const h = await api("/api/habits");
  $("#habitRows").innerHTML = (h.habits || []).map(x =>
    `<tr><td>${x.name}</td><td>${typeof x.value === "object" ? JSON.stringify(x.value) : x.value}</td>
     <td>${x.source}</td><td>${x.support}</td></tr>`).join("");
}
function drawVeto(t) {
  const cv = $("#vetoCv"), x = cv.getContext("2d");
  x.clearRect(0, 0, cv.width, cv.height);
  const pts = (t && t.points) || [];
  x.strokeStyle = "#2b3440"; x.lineWidth = 1;
  x.beginPath(); x.moveTo(0, cv.height - 1); x.lineTo(cv.width, cv.height - 1); x.stroke();
  if (pts.length < 2) { x.fillStyle = "#7d8590"; x.fillText("no data yet", 8, 18); return; }
  const tMax = Math.max(...pts.map(p => p[0])) || 1;
  const y = v => cv.height - 1 - Math.min(1, v) * (cv.height - 6);
  x.strokeStyle = "#f0a63c"; x.lineWidth = 1.5;
  x.beginPath();
  pts.forEach((p, i) => { const px = (p[0] / tMax) * (cv.width - 1); i ? x.lineTo(px, y(p[1])) : x.moveTo(px, y(p[1])); });
  x.stroke();
  x.strokeStyle = "rgba(248,81,73,.5)"; x.setLineDash([4, 4]);
  x.beginPath(); x.moveTo(0, y(0.25)); x.lineTo(cv.width, y(0.25)); x.stroke();
  x.setLineDash([]);
}
async function loadReturns() {
  const rows = await api("/api/returns");
  $("#returnBoard").innerHTML = rows.length ? rows.map(r =>
    `<tr><td>${r.sig}</td><td>${r.shots}</td><td>${(r.rtp * 100).toFixed(1)}%</td>
     <td>${(r.modeled * 100).toFixed(1)}%</td><td>${r.z}</td>
     <td class="v-${r.verdict.replace(/ /g, "")}">${r.verdict}</td></tr>`).join("")
    : `<tr><td colspan="6">none</td></tr>`;
}
async function loadNotes() {
  const rows = await api("/api/notes");
  $("#noteList").innerHTML = rows.length ? rows.map(n =>
    `<div class="note"><b>${n.verdict || "note"}</b><br>${n.note || ""}</div>`).join("")
    : `<p class="hint">none</p>`;
}

loadProfileCal(false);
