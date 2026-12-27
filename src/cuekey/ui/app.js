/* CueKey DJ Inspector frontend.
   Runs cleanly in any browser against FastAPI (/api/*) on Windows/macOS/Linux,
   and retains fallback support for pywebview if launched via cuekey-gui. */

"use strict";

const state = {
  tracks: [],
  byId: new Map(),
  selectedId: null,
  analysisMode: "auto",   // "auto" | "track" | "loop"
  notation: "camelot",    // "camelot" | "openkey" | "standard"
  quickFilter: "all",     // "all" | "ready" | "issues" | "loops" | "compat"
  filter: "",
  sortKey: null,
  sortDir: 1,
  total: 0,
  done: 0,
  busy: false,
  paused: false,
  cancelled: false,
  errors: [],
  runErrors: [], // failures of the current analysis run
  tapTimes: [],
  ffmpegAvailable: true,
};

const $ = (id) => document.getElementById(id);
const isPyWebView = () => Boolean(window.pywebview && window.pywebview.api);

/* ------------------------------------------------------------- helpers */

function keyColor(wheel, mode) {
  const hue = ((wheel - 1) / 12) * 360;
  const sat = mode === "minor" ? 54 : 74;
  return `hsl(${hue} ${sat}% 62%)`;
}

function notationOf(track) {
  if (!track || track.wheel == null) return "";
  return track[state.notation === "standard" ? "standard" : state.notation] || track.camelot || "";
}

const mmss = (s) => {
  if (!Number.isFinite(s) || s < 0) return "00:00";
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
};

function fmtBpm(track) {
  if (!track || track.bpm == null) return "";
  const raw = track.rhythm && Number.isFinite(track.rhythm.bpm_raw) ? track.rhythm.bpm_raw : track.bpm;
  return Math.abs(raw - Math.round(raw)) <= 0.05 ? String(Math.round(raw)) : raw.toFixed(2);
}

function rawBpmValue(track) {
  if (!track || track.bpm == null) return null;
  return track.rhythm && Number.isFinite(track.rhythm.bpm_raw) ? track.rhythm.bpm_raw : track.bpm;
}

function compatList(track) {
  if (!track || track.wheel == null) return [];
  if (track.feedback && Array.isArray(track.feedback.compatible_camelot) && track.feedback.compatible_camelot.length) {
    return track.feedback.compatible_camelot;
  }
  const n = track.wheel;
  const ring = track.mode === "minor" ? "A" : "B";
  const other = ring === "A" ? "B" : "A";
  const prev = ((n + 10) % 12) + 1;
  const next = (n % 12) + 1;
  return [`${n}${ring}`, `${prev}${ring}`, `${next}${ring}`, `${n}${other}`];
}

function isCompatibleWithSelected(track, ref) {
  if (!ref || ref.wheel == null || track.wheel == null) return false;
  const compatKeys = new Set(compatList(ref));
  if (!compatKeys.has(track.camelot)) return false;
  const refBpm = rawBpmValue(ref);
  const candBpm = rawBpmValue(track);
  if (!refBpm || !candBpm) return true;
  // Check direct ±6%, half-time, or double-time match
  for (const mult of [1, 0.5, 2]) {
    const ratio = Math.abs(candBpm * mult - refBpm) / refBpm;
    if (ratio <= 0.06) return true;
  }
  return false;
}

function sortMetric(track, key) {
  switch (key) {
    case "name": return track.name || "";
    case "kind": return track.loop && track.loop.is_loop_candidate ? 1 : 0;
    case "wheel": return track.wheel;
    case "bpm_raw": return rawBpmValue(track);
    case "lufs": return track.quality ? track.quality.integrated_lufs : null;
    case "score": return track.feedback ? track.feedback.readiness_score : null;
    default: return track[key];
  }
}

/* --------------------------------------------------------------- table */

function visibleTracks() {
  let rows = state.tracks;
  if (state.filter) {
    const q = state.filter.toLowerCase();
    rows = rows.filter((t) => (t.name || "").toLowerCase().includes(q));
  }
  if (state.quickFilter === "ready") {
    rows = rows.filter((t) => t.feedback && t.feedback.overall_status === "ok");
  } else if (state.quickFilter === "issues") {
    rows = rows.filter((t) => t.feedback && t.feedback.overall_status !== "ok");
  } else if (state.quickFilter === "loops") {
    rows = rows.filter((t) => t.loop && t.loop.is_loop_candidate);
  } else if (state.quickFilter === "compat") {
    const ref = state.byId.get(state.selectedId);
    if (ref && ref.wheel != null) {
      rows = rows.filter((t) => isCompatibleWithSelected(t, ref));
    }
  }

  if (state.sortKey) {
    const k = state.sortKey;
    const dir = state.sortDir;
    rows = [...rows].sort((a, b) => {
      const av = sortMetric(a, k);
      const bv = sortMetric(b, k);
      if (av == null && bv == null) return 0;
      if (av == null) return 1;
      if (bv == null) return -1;
      return (typeof av === "string" ? av.localeCompare(bv) : av - bv) * dir;
    });
  }
  return rows;
}

const rowsById = new Map();

function buildRow(t) {
  const tr = document.createElement("tr");
  tr.dataset.id = t.id;
  if (t.id === state.selectedId) tr.classList.add("selected");

  // 1. Name
  const nameTd = document.createElement("td");
  nameTd.className = "name";
  nameTd.textContent = t.name;
  nameTd.title = t.path || t.name;
  tr.appendChild(nameTd);

  // 2. Kind (Loop vs Track)
  const kindTd = document.createElement("td");
  kindTd.className = "center";
  if (t.loop) {
    const span = document.createElement("span");
    if (t.loop.is_loop_candidate) {
      span.className = "kind-chip loop";
      span.textContent = `Loop ${t.loop.nearest_clean_bars || "?"}B`;
    } else {
      span.className = "kind-chip";
      span.textContent = "Parça";
    }
    kindTd.appendChild(span);
  }
  tr.appendChild(kindTd);

  // 3. Key
  const keyTd = document.createElement("td");
  keyTd.className = "center";
  if (t.error) {
    keyTd.innerHTML = `<span class="key-pill err">✕</span>`;
  } else if (t.wheel != null) {
    const pill = document.createElement("span");
    pill.className = "key-pill";
    pill.style.background = keyColor(t.wheel, t.mode);
    const lowConf = t.key_confidence != null && t.key_confidence < 0.35 ? "?" : "";
    pill.textContent = `${notationOf(t)}${lowConf}`;
    keyTd.appendChild(pill);
  }
  tr.appendChild(keyTd);

  // 4. BPM + Drift indicator
  const bpmTd = document.createElement("td");
  bpmTd.className = "right";
  if (t.bpm != null) {
    bpmTd.textContent = fmtBpm(t);
    if (t.rhythm && !t.rhythm.is_steady_tempo) {
      const warn = document.createElement("span");
      warn.className = "drift-tag";
      warn.title = `Tempo Kayması: ${t.rhythm.drift_bpm_range.toFixed(1)} BPM yayılım`;
      warn.textContent = "⚡";
      bpmTd.appendChild(warn);
    }
  }
  tr.appendChild(bpmTd);

  // 5. LUFS
  const lufsTd = document.createElement("td");
  lufsTd.className = "right";
  if (t.quality && t.quality.integrated_lufs != null) {
    lufsTd.textContent = `${t.quality.integrated_lufs.toFixed(1)}`;
  } else if (t.bpm != null) {
    lufsTd.textContent = "—";
  }
  tr.appendChild(lufsTd);

  // 6. Quality
  const qualTd = document.createElement("td");
  qualTd.className = "center";
  if (t.quality) {
    const q = t.quality;
    const chip = document.createElement("span");
    const isWarn = q.bitrate_mode === "VBR" || q.is_fake_high_quality || q.has_clipping;
    chip.className = `qual-chip${isWarn ? " warn" : ""}`;
    const modeTxt = q.bitrate_mode === "LOSSLESS" ? `${Math.round((q.sample_rate || 44100) / 100) / 10}k` : q.bitrate_mode;
    chip.textContent = `${q.format_name || "SES"} ${modeTxt}${isWarn ? " ⚠" : ""}`;
    qualTd.appendChild(chip);
  }
  tr.appendChild(qualTd);

  // 7. Readiness Score
  const scoreTd = document.createElement("td");
  scoreTd.className = "center";
  if (t.feedback) {
    const pill = document.createElement("span");
    pill.className = `score-pill ${t.feedback.overall_status}`;
    const shortBadge =
      t.feedback.readiness_score >= 82 ? "Hazır" :
      t.feedback.readiness_score >= 60 ? "Orta" : "Sorunlu";
    pill.textContent = `${t.feedback.readiness_score} · ${shortBadge}`;
    scoreTd.appendChild(pill);
  }
  tr.appendChild(scoreTd);

  tr.addEventListener("click", () => selectTrack(t.id));
  return tr;
}

function renderTable() {
  const tbody = $("rows");
  const rows = visibleTracks();
  $("empty-state").style.display = state.tracks.length ? "none" : "flex";

  rowsById.clear();
  const fragment = document.createDocumentFragment();
  for (const t of rows) {
    const tr = buildRow(t);
    fragment.appendChild(tr);
    rowsById.set(t.id, tr);
  }
  tbody.replaceChildren(fragment);
}

function upsertTrack(data) {
  let track = state.byId.get(data.id);
  if (track) {
    Object.assign(track, data);
  } else {
    track = data;
    state.tracks.push(track);
    state.byId.set(track.id, track);
  }
  renderTable();
  return track;
}

/* ----------------------------------------------------- wheel & inspector */

const WHEEL_OUTER = 100, WHEEL_INNER_R = 60, WHEEL_MID = 80, WHEEL_HUB = 38;

function segmentPath(index, r0, r1) {
  const a0 = ((index - 0.5) / 12) * 2 * Math.PI - Math.PI / 2;
  const a1 = ((index + 0.5) / 12) * 2 * Math.PI - Math.PI / 2;
  const p = (r, a) => `${(r * Math.cos(a)).toFixed(2)},${(r * Math.sin(a)).toFixed(2)}`;
  return `M ${p(r0, a0)} A ${r0} ${r0} 0 0 1 ${p(r0, a1)} L ${p(r1, a1)} A ${r1} ${r1} 0 0 0 ${p(r1, a0)} Z`;
}

function buildWheel() {
  const svg = $("wheel");
  let markup = "";
  for (let n = 1; n <= 12; n++) {
    const i = n - 1;
    const angle = (i / 12) * 2 * Math.PI - Math.PI / 2;
    markup += `<path id="seg-${n}B" d="${segmentPath(i, WHEEL_OUTER, WHEEL_MID)}" fill="${keyColor(n, "major")}"/>`;
    markup += `<path id="seg-${n}A" d="${segmentPath(i, WHEEL_MID - 2, WHEEL_INNER_R)}" fill="${keyColor(n, "minor")}"/>`;
    const tx = ((WHEEL_OUTER + WHEEL_MID) / 2) * Math.cos(angle);
    const ty = ((WHEEL_OUTER + WHEEL_MID) / 2) * Math.sin(angle);
    markup += `<text x="${tx}" y="${ty}" text-anchor="middle" dominant-baseline="central">${n}</text>`;
  }
  markup += `<circle cx="0" cy="0" r="${WHEEL_HUB}" fill="#0b0c10"/>`;
  svg.innerHTML = markup;
  dimWheel(null);
}

function dimWheel(track) {
  const lit = new Set();
  if (track && track.wheel != null) {
    for (const code of compatList(track)) {
      lit.add(`seg-${code}`);
    }
  }
  for (const path of $("wheel").querySelectorAll("path")) {
    const on = lit.has(path.id);
    path.style.opacity = track && track.wheel != null ? (on ? 1 : 0.14) : 0.5;
  }
}

const FIX_LABELS = {
  trim_silence: "✂ Sessizliği Kontrol Et",
  trim_loop_bars: "🔁 Tam Bar Loop Kes",
  convert_cbr: "💿 320 CBR MP3'e Çevir",
  convert_wav: "🎚 44.1kHz WAV'a Çevir",
};

function renderTelemetry(track) {
  const grid = $("telemetry-grid");
  grid.innerHTML = "";
  if (!track || track.bpm == null) return;

  const r = track.rhythm || {};
  const l = track.loop || {};
  const s = track.structure || {};
  const q = track.quality || {};

  const cards = [
    {
      label: "HAM BPM & DRIFT",
      val: `${(r.bpm_raw || track.bpm).toFixed(2)} BPM`,
      sub: r.is_steady_tempo === false
        ? `❌ Kayma: ${(r.drift_bpm_range || 0).toFixed(2)} BPM yayılım`
        : `✅ Sabit (${(r.drift_bpm_range || 0).toFixed(2)} BPM yayılım) · ÷2:${r.bpm_half || "—"}`,
    },
    {
      label: "İLK VURUŞ & BOŞLUK",
      val: `Cue 1: ${(r.first_beat_sec || 0).toFixed(2)} sn`,
      sub: `Baş boşluk: ${(r.leading_silence_sec || 0).toFixed(2)}s · Son: ${(r.trailing_silence_sec || 0).toFixed(2)}s`,
    },
    {
      label: "LOOP & SIFIR GEÇİŞ",
      val: l.is_loop_candidate
        ? `${(l.estimated_bars || 0).toFixed(2)} / ${l.nearest_clean_bars || 4} Bar`
        : `Tam Parça (${mmss(track.duration)})`,
      sub: l.is_loop_candidate
        ? `${l.is_clean_bar_length ? "✅ Tam süre" : `❌ ${l.bar_error_ms}ms sapma`} · ${l.seamless_loop_ok ? "Çıtsız" : "Çıt riski"}`
        : `Enerji: ${track.energy}/10 · ${track.cues ? track.cues.length : 0} Cue`,
    },
    {
      label: "INTRO / OUTRO & VOKAL",
      val: `Intro ${(s.intro_bars || 0).toFixed(1)}B · Outro ${(s.outro_bars || 0).toFixed(1)}B`,
      sub: s.intro_vocal_risk || s.outro_vocal_risk
        ? "⚠️ Geçişte vokal/melodi yoğun"
        : "✅ Davul dostu temiz geçiş",
    },
    {
      label: "SES SEVİYESİ & GAIN",
      val: q.integrated_lufs != null ? `${q.integrated_lufs.toFixed(1)} LUFS` : "— LUFS",
      sub: `Önerilen Trim: ${q.recommended_gain_db >= 0 ? "+" : ""}${(q.recommended_gain_db || 0).toFixed(1)} dB · Peak ${(q.sample_peak_dbfs || 0).toFixed(1)} dB`,
    },
    {
      label: "FORMAT & SPEKTRUM",
      val: `${q.format_name || "—"} · ${q.bitrate_mode || "—"}`,
      sub: `${q.sample_rate ? `${(q.sample_rate / 1000).toFixed(1)} kHz` : ""} · Kesim: ${q.spectral_cutoff_hz ? `${(q.spectral_cutoff_hz / 1000).toFixed(1)} kHz` : "—"}${q.has_clipping ? " · ⚠ Clip" : ""}`,
    },
  ];

  for (const c of cards) {
    const div = document.createElement("div");
    div.className = "telemetry-item";
    div.innerHTML = `<div class="t-label">${c.label}</div><div class="t-val">${c.val}</div><div class="t-sub">${c.sub}</div>`;
    grid.appendChild(div);
  }
}

function renderCoaching(track) {
  const list = $("coaching-list");
  list.innerHTML = "";
  const fb = track && track.feedback;
  if (!fb) {
    list.innerHTML = `<div class="coaching-empty">${track && track.error ? "Bu dosya analiz edilemedi." : "Detaylı karne için ▶ Analiz Et düğmesine tıklayın."}</div>`;
    $("fixes-card").classList.add("hidden");
    return;
  }

  $("fixes-card").classList.toggle("hidden", isPyWebView());

  for (const item of fb.items || []) {
    const card = document.createElement("div");
    card.className = `coach-card ${item.status}`;
    const icon = item.status === "ok" ? "✅" : item.status === "warn" ? "⚠️" : "❌";

    const head = document.createElement("div");
    head.className = "coach-head";
    const title = document.createElement("span");
    title.className = "coach-title";
    title.textContent = `${icon} ${item.title}`;
    head.appendChild(title);

    if (item.fix_action && !isPyWebView()) {
      const fixBtn = document.createElement("button");
      fixBtn.className = "btn btn-xs fix-highlight";
      fixBtn.textContent = FIX_LABELS[item.fix_action] || "Düzelt";
      fixBtn.addEventListener("click", () => {
        if (item.fix_action === "trim_silence") Silence.open();
        else CueKey.runFix(item.fix_action);
      });
      head.appendChild(fixBtn);
    }

    const msg = document.createElement("div");
    msg.className = "coach-msg";
    msg.textContent = item.message;

    card.append(head, msg);
    list.appendChild(card);
  }
}

function loadAudioPreview(track) {
  const audio = $("audio-player");
  const playBtn = $("play-btn");
  const cue1Btn = $("cue1-btn");
  const loopBtn = $("loop-toggle-btn");
  const dlLink = $("download-link");

  if (!track || isPyWebView()) {
    audio.pause();
    audio.removeAttribute("src");
    playBtn.disabled = true;
    cue1Btn.disabled = true;
    loopBtn.disabled = true;
    dlLink.classList.add("hidden");
    return;
  }

  const targetSrc = `/api/audio/${encodeURIComponent(track.id)}`;
  if (!audio.src.endsWith(targetSrc)) {
    audio.pause();
    audio.src = targetSrc;
    playBtn.textContent = "▶ Dinle";
  }
  playBtn.disabled = false;
  cue1Btn.disabled = !(track.rhythm && track.rhythm.first_beat_sec != null);
  loopBtn.disabled = false;

  dlLink.href = `/api/download/${encodeURIComponent(track.id)}`;
  dlLink.classList.remove("hidden");
}

function selectTrack(id) {
  state.selectedId = id;
  if (state.quickFilter === "compat") {
    renderTable();
  } else {
    for (const [tid, tr] of rowsById.entries()) {
      tr.classList.toggle("selected", tid === id);
    }
  }

  const track = state.byId.get(id);
  if (!track) return;

  $("detail-title").textContent = track.name;
  loadAudioPreview(track);

  const hasAnalysis = track.wheel != null && track.bpm != null;
  $("half-bpm-btn").disabled = !hasAnalysis || isPyWebView();
  $("double-bpm-btn").disabled = !hasAnalysis || isPyWebView();
  $("apply-bpm-btn").disabled = !hasAnalysis || isPyWebView();

  if (!hasAnalysis) {
    $("detail-meta").textContent = track.path || "Analiz bekliyor…";
    $("wheel-center").textContent = "—";
    dimWheel(null);
    $("score-ring").textContent = "—";
    $("score-ring").className = "score-ring";
    $("difficulty-badge").textContent = track.error ? "Analiz Hatası" : "Kuyrukta";
    $("difficulty-badge").className = `badge ${track.error ? "bad" : "neutral"}`;
    $("score-summary").textContent = "Analiz başlatıldığında tüm sonuçlar burada gösterilecek.";
    $("compat").innerHTML = "";
    renderTelemetry(null);
    renderCoaching(track);
    return;
  }

  const rawBpm = rawBpmValue(track);
  $("manual-bpm").value = rawBpm ? rawBpm.toFixed(2) : "";
  $("detail-meta").textContent =
    `${track.standard} (${track.camelot}) · ${fmtBpm(track)} BPM · ${mmss(track.duration)} · Enerji ${track.energy}/10`;

  const color = keyColor(track.wheel, track.mode);
  $("wheel-center").textContent = notationOf(track);
  $("wheel-center").style.color = color;
  dimWheel(track);

  // Score & badge
  const fb = track.feedback;
  if (fb) {
    $("score-ring").textContent = fb.readiness_score;
    $("score-ring").className = `score-ring ${fb.overall_status}`;
    $("difficulty-badge").textContent = fb.difficulty_badge;
    $("difficulty-badge").className = `badge ${fb.overall_status}`;
    $("score-summary").textContent = fb.summary_tr;
  }

  // Cue strip + first beat marker
  const strip = $("cue-strip");
  const playhead = $("playhead");
  strip.innerHTML = "";
  strip.appendChild(playhead);
  if (track.duration > 0) {
    if (track.rhythm && track.rhythm.first_beat_sec > 0) {
      const b1 = document.createElement("i");
      b1.className = "beat1-tick";
      b1.style.left = `${Math.min(99.5, (track.rhythm.first_beat_sec / track.duration) * 100)}%`;
      b1.title = `İlk Vuruş (Cue 1): ${track.rhythm.first_beat_sec.toFixed(2)} sn`;
      strip.appendChild(b1);
    }
    for (const c of track.cues || []) {
      const tick = document.createElement("i");
      tick.className = "cue-tick";
      tick.style.left = `${Math.min(99.5, (c / track.duration) * 100)}%`;
      tick.title = `Cue: ${mmss(c)}`;
      strip.appendChild(tick);
    }
  }

  const pills = compatList(track).map((code) => {
    const num = parseInt(code, 10);
    const mode = code.endsWith("A") ? "minor" : "major";
    return `<span class="key-pill" style="background:${keyColor(num, mode)}">${code}</span>`;
  });
  const runnerInfo = track.key_runner_up && track.key_confidence < 0.4
    ? `<span class="mini-label"> · 2. Aday: ${track.key_runner_up}</span>`
    : "";
  $("compat").innerHTML = `<span class="label">UYUMLU TONLAR:</span> ${pills.join("")}${runnerInfo}`;

  renderTelemetry(track);
  renderCoaching(track);
}

/* ----------------------------------------------------- progress & errors */

function setProgress() {
  const pct = state.total ? Math.round((state.done / state.total) * 100) : 0;
  $("progress-fill").style.width = `${pct}%`;
  $("progress-text").textContent = state.total ? `${state.done} / ${state.total} · %${pct}` : "";
}

function setStatus(text) {
  $("status").textContent = text;
  if (text) Report.note(text);
}

/* Errors go to the status line and to a notice that stays until dismissed. */
function showError(title, err) {
  $("status").textContent = `${title}: ${err.message}`;
  Report.error(title, err.message);
}

function recordError(name, message) {
  state.errors.push({ name, message });
  state.runErrors.push({ name, message });
  const chip = $("errors-chip");
  chip.textContent = `⚠ ${state.errors.length}`;
  chip.classList.remove("hidden");
  if (!$("errors-panel").classList.contains("hidden")) renderErrors();
}

function renderErrors() {
  $("errors-title").textContent = `Hatalar (${state.errors.length})`;
  const list = $("errors-list");
  const fragment = document.createDocumentFragment();
  for (const e of state.errors) {
    const item = document.createElement("div");
    item.className = "error-item";
    item.innerHTML = `<div class="t"></div><div class="m"></div>`;
    item.querySelector(".t").textContent = e.name;
    item.querySelector(".m").textContent = e.message;
    fragment.appendChild(item);
  }
  list.replaceChildren(fragment);
}

function setBusy(busy) {
  state.busy = busy;
  state.paused = false;
  state.cancelled = false;
  $("analyze-btn").disabled = busy;
  $("pause-btn").classList.toggle("hidden", !busy);
  $("cancel-btn").classList.toggle("hidden", !busy);
  $("pause-btn").textContent = "⏸ Duraklat";
}

/* --------------------------------------------------- API & Upload wiring */

async function uploadBrowserFiles(fileList) {
  const files = [...fileList];
  if (!files.length) return;
  setStatus(`${files.length} dosya kuyruğa yükleniyor…`);

  const form = new FormData();
  for (const f of files) form.append("files", f, f.name);

  try {
    const res = await fetch("/api/upload", { method: "POST", body: form });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    CueKey.onEvent({ type: "queued", tracks: data.tracks || [] });
    if ((data.tracks || []).length) {
      setStatus(`${data.tracks.length} ses dosyası eklendi. Analizi başlatmak için ▶ Analiz Et'e tıklayın.`);
    } else {
      setStatus("Desteklenen yeni bir ses dosyası bulunamadı.");
    }
  } catch (err) {
    showError("Dosya yüklenemedi", err);
  }
}

async function runBrowserAnalysisQueue(pending) {
  setBusy(true);
  state.runErrors = [];
  state.total = pending.length;
  state.done = 0;
  setProgress();
  setStatus(`${pending.length} parça analiz ediliyor…`);

  let index = 0;
  const concurrency = Math.min(2, pending.length);

  async function worker() {
    while (index < pending.length && !state.cancelled) {
      while (state.paused && !state.cancelled) {
        await new Promise((r) => setTimeout(r, 200));
      }
      if (state.cancelled) break;
      const current = pending[index++];
      if (!current) break;

      try {
        const res = await fetch("/api/analyze-track", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            track_id: current.id,
            mode: state.analysisMode,
            notation: state.notation,
            write_tags: $("opt-tags").checked,
          }),
        });
        const payload = await res.json();
        if (!res.ok) throw new Error(payload.detail || `HTTP ${res.status}`);
        CueKey.onEvent({ type: "row", track: payload });
      } catch (err) {
        CueKey.onEvent({ type: "row_error", id: current.id, name: current.name, message: err.message });
      }
    }
  }

  await Promise.all(Array.from({ length: concurrency }, () => worker()));
  const failed = state.runErrors.length;
  const failedText = failed ? ` ${failed} parça analiz edilemedi.` : "";
  const succeeded = state.done - failed;
  const msg = state.cancelled
    ? `İptal edildi — ${succeeded} / ${state.total} parça tamamlandı.${failedText}`
    : `${succeeded ? `${succeeded} parça analiz edildi ve DJ koçluk karnesi hazırlandı.` : ""}${failedText}`.trim();
  CueKey.onEvent({ type: "done", message: msg });
}

/* ----------------------------------------------------- public controller */

const CueKey = {
  onEvent(event) {
    switch (event.type) {
      case "queued":
        for (const q of event.tracks || []) {
          if (!state.byId.has(q.id)) {
            state.tracks.push(q);
            state.byId.set(q.id, q);
          }
        }
        renderTable();
        if (state.selectedId === null && state.tracks.length) {
          selectTrack(state.tracks[0].id);
        }
        setStatus(`${state.tracks.length} parça kuyrukta.`);
        break;
      case "total":
        state.total = event.total;
        state.done = 0;
        setProgress();
        setStatus(event.message || `${event.total} parça analiz ediliyor…`);
        break;
      case "row":
        state.done += 1;
        setProgress();
        upsertTrack(event.track);
        if (state.selectedId === null || state.selectedId === event.track.id) {
          selectTrack(event.track.id);
        }
        break;
      case "row_error":
        state.done += 1;
        setProgress();
        upsertTrack({ id: event.id, name: event.name, error: true });
        recordError(event.name, event.message);
        if (state.selectedId === event.id) selectTrack(event.id);
        break;
      case "done":
        setBusy(false);
        setProgress();
        setStatus(event.message);
        if (state.runErrors.length) {
          const [first] = state.runErrors;
          Report.error(
            state.runErrors.length === 1 ? "Bir parça analiz edilemedi" : `${state.runErrors.length} parça analiz edilemedi`,
            `${first.name}: ${first.message}`,
          );
        }
        break;
      case "fatal":
        setBusy(false);
        setStatus(`Hata: ${event.message}`);
        break;
      case "status":
        setStatus(event.message);
        break;
    }
  },

  async addFiles() {
    if (state.busy) return;
    if (isPyWebView()) {
      await window.pywebview.api.pick_files();
      return;
    }
    $("file-input").value = "";
    $("file-input").click();
  },

  async addFolder() {
    if (state.busy) return;
    if (isPyWebView()) {
      await window.pywebview.api.pick_folder();
      return;
    }
    $("folder-input").value = "";
    $("folder-input").click();
  },

  openPathModal() {
    if (state.busy) return;
    $("path-modal").classList.add("open");
    setTimeout(() => $("local-path-input").focus(), 50);
  },

  closePathModal() {
    $("path-modal").classList.remove("open");
  },

  async submitLocalPath() {
    const raw = $("local-path-input").value.trim();
    if (!raw) return;
    CueKey.closePathModal();
    if (isPyWebView()) {
      await window.pywebview.api.queue_paths([raw]);
      return;
    }
    try {
      const res = await fetch("/api/queue-paths", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ paths: [raw] }),
      });
      const data = await res.json();
      if (data.tracks && data.tracks.length) {
        CueKey.onEvent({ type: "queued", tracks: data.tracks });
      } else if (data.missing && data.missing.length) {
        setStatus(`Yol bulunamadı: ${data.missing.join(", ")}`);
      } else {
        setStatus("Belirtilen yolda desteklenen ses dosyası bulunamadı.");
      }
    } catch (err) {
      showError("Yol eklenemedi", err);
    }
  },

  async analyze() {
    if (state.busy) return;
    const pending = state.tracks.filter((t) => t.bpm == null && !t.error);
    const targets = pending.length ? pending : state.tracks.filter((t) => !t.error);
    if (!targets.length) {
      setStatus("Analiz edilecek dosya yok — önce ses dosyası veya klasör ekleyin.");
      return;
    }
    if (isPyWebView()) {
      setBusy(true);
      state.total = targets.length;
      state.done = 0;
      setProgress();
      await window.pywebview.api.analyze(targets.map((t) => t.id), {
        notation: state.notation,
        write_tags: $("opt-tags").checked,
      });
      return;
    }
    await runBrowserAnalysisQueue(targets);
  },

  pauseResume() {
    if (!state.busy) return;
    state.paused = !state.paused;
    $("pause-btn").textContent = state.paused ? "▶ Devam Et" : "⏸ Duraklat";
    setStatus(state.paused ? "Duraklatıldı." : "Analize devam ediliyor…");
    if (isPyWebView()) {
      if (state.paused) window.pywebview.api.pause_analysis();
      else window.pywebview.api.resume_analysis();
    }
  },

  cancel() {
    if (!state.busy) return;
    state.cancelled = true;
    state.paused = false;
    setStatus("İptal ediliyor — aktif parça tamamlanıyor…");
    if (isPyWebView()) window.pywebview.api.cancel_analysis();
  },

  togglePlay() {
    const audio = $("audio-player");
    if (!audio.src) return;
    if (audio.paused) {
      audio.play();
      $("play-btn").textContent = "⏸ Durdur";
    } else {
      audio.pause();
      $("play-btn").textContent = "▶ Dinle";
    }
  },

  jumpFirstBeat() {
    const track = state.byId.get(state.selectedId);
    const audio = $("audio-player");
    if (!track || !track.rhythm || !audio.src) return;
    audio.currentTime = track.rhythm.first_beat_sec || 0;
    audio.play();
    $("play-btn").textContent = "⏸ Durdur";
  },

  toggleLoopPlay() {
    const audio = $("audio-player");
    audio.loop = !audio.loop;
    $("loop-toggle-btn").textContent = audio.loop ? "🔁 Loop: Açık" : "🔁 Loop: Kapalı";
  },

  async scaleBpm(factor) {
    const track = state.byId.get(state.selectedId);
    if (!track || track.bpm == null) return;
    const base = rawBpmValue(track);
    await CueKey.overrideBpm(track.id, Number((base * factor).toFixed(2)));
  },

  async applyManualBpm() {
    const track = state.byId.get(state.selectedId);
    const val = parseFloat($("manual-bpm").value);
    if (!track || !Number.isFinite(val) || val < 30 || val > 350) {
      setStatus("Geçerli bir BPM değeri girin (30 - 350).");
      return;
    }
    await CueKey.overrideBpm(track.id, val);
  },

  tapTempo() {
    const now = performance.now();
    if (state.tapTimes.length && now - state.tapTimes[state.tapTimes.length - 1] > 2800) {
      state.tapTimes = [];
    }
    state.tapTimes.push(now);
    if (state.tapTimes.length > 12) state.tapTimes.shift();
    if (state.tapTimes.length >= 3) {
      const gaps = [];
      for (let i = 1; i < state.tapTimes.length; i++) {
        gaps.push(state.tapTimes[i] - state.tapTimes[i - 1]);
      }
      const avgMs = gaps.reduce((a, b) => a + b, 0) / gaps.length;
      const bpm = 60000 / avgMs;
      $("manual-bpm").value = bpm.toFixed(2);
      setStatus(`Tap Tempo (${state.tapTimes.length} vuruş): ${bpm.toFixed(2)} BPM — kaydetmek için 'Uygula'ya tıklayın.`);
    } else {
      setStatus(`Tap Tempo: ritme göre tıklamaya devam edin (${state.tapTimes.length}/4)…`);
    }
  },

  async overrideBpm(trackId, newBpm) {
    if (isPyWebView()) return;
    try {
      const res = await fetch("/api/override-bpm", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          track_id: trackId,
          bpm: newBpm,
          mode: state.analysisMode,
          notation: state.notation,
        }),
      });
      const updated = await res.json();
      if (!res.ok) throw new Error(updated.detail || `HTTP ${res.status}`);
      upsertTrack(updated);
      selectTrack(trackId);
      setStatus(`BPM ${newBpm.toFixed(2)} olarak güncellendi ve Loop / Koçluk karnesi yeniden hesaplandı.`);
    } catch (err) {
      showError("BPM güncellenemedi", err);
    }
  },

  async runFix(action) {
    const track = state.byId.get(state.selectedId);
    if (!track || isPyWebView()) return;
    setStatus(`'${FIX_LABELS[action] || action}' uygulanıyor ve yeni dosya analiz ediliyor…`);
    try {
      const res = await fetch("/api/fix", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          track_id: track.id,
          action,
          mode: state.analysisMode,
          notation: state.notation,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      upsertTrack(data.new_track);
      selectTrack(data.new_track.id);
      setStatus(`Hazır dosya oluşturuldu: ${data.output_path}`);
    } catch (err) {
      showError("Düzeltme uygulanamadı", err);
    }
  },

  exportData(kind) {
    const analyzed = visibleTracks().filter((t) => t.bpm != null);
    if (!analyzed.length) {
      setStatus("Dışa aktarılacak analiz edilmiş parça yok.");
      return;
    }
    let blob;
    let filename;
    if (kind === "json") {
      blob = new Blob([JSON.stringify(analyzed, null, 2)], { type: "application/json" });
      filename = "cuekey-dj-analiz.json";
    } else {
      const header = [
        "File", "Type", "Camelot", "Key", "Key_Confidence", "BPM_Snapped", "BPM_Raw",
        "Steady_Tempo", "Drift_Range_BPM", "First_Beat_Sec", "Leading_Silence_Sec",
        "Loop_Bars", "Clean_Bar_Length", "LUFS", "Recommended_Gain_dB", "Format",
        "Bitrate_Mode", "Spectral_Cutoff_Hz", "Readiness_Score", "Difficulty",
      ];
      const esc = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
      const lines = [header.join(",")];
      for (const t of analyzed) {
        const r = t.rhythm || {};
        const l = t.loop || {};
        const q = t.quality || {};
        const fb = t.feedback || {};
        lines.push([
          esc(t.name),
          esc(l.is_loop_candidate ? `Loop ${l.nearest_clean_bars}B` : "Track"),
          esc(t.camelot),
          esc(t.standard),
          t.key_confidence ?? "",
          t.bpm ?? "",
          r.bpm_raw ?? t.bpm ?? "",
          r.is_steady_tempo ?? "",
          r.drift_bpm_range ?? "",
          r.first_beat_sec ?? "",
          r.leading_silence_sec ?? "",
          l.estimated_bars ?? "",
          l.is_clean_bar_length ?? "",
          q.integrated_lufs ?? "",
          q.recommended_gain_db ?? "",
          esc(q.format_name),
          esc(q.bitrate_mode),
          q.spectral_cutoff_hz ?? "",
          fb.readiness_score ?? "",
          esc(fb.difficulty_badge),
        ].join(","));
      }
      blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8" });
      filename = "cuekey-dj-analiz.csv";
    }
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
    setStatus(`${analyzed.length} parça ${filename} olarak indirildi.`);
  },

  toggleErrors() {
    const panel = $("errors-panel");
    panel.classList.toggle("hidden");
    if (!panel.classList.contains("hidden")) renderErrors();
  },

  async copyErrors() {
    const text = state.errors.map((e) => `${e.name}: ${e.message}`).join("\n");
    try {
      await navigator.clipboard.writeText(text);
      setStatus("Hatalar panoya kopyalandı.");
    } catch {
      setStatus("Kopyalanamadı — metni elle seçin.");
    }
  },

  openHelp() { $("help-modal").classList.add("open"); },
  closeHelp() { $("help-modal").classList.remove("open"); },

  openFfmpegModal() {
    if (isPyWebView()) return;
    $("ffmpeg-modal").classList.add("open");
    CueKey.checkFfmpegUpdates(false);
  },
  closeFfmpegModal() {
    $("ffmpeg-modal").classList.remove("open");
  },
  async checkFfmpegUpdates(checkRemote = true) {
    const statusEl = $("ffmpeg-status-text");
    const detailEl = $("ffmpeg-detail-text");
    const btn = $("ffmpeg-update-btn");
    statusEl.textContent = checkRemote ? "Güncellemeler kontrol ediliyor…" : "Sürüm bilgisi alınıyor…";
    btn.classList.add("hidden");
    try {
      const res = await fetch(`/api/ffmpeg/status?check_updates=${checkRemote ? "true" : "false"}`);
      const data = await res.json();
      statusEl.textContent = data.message || "FFmpeg durumu okundu.";
      detailEl.textContent = data.version
        ? `Mevcut sürüm: ${data.version}${data.winget_available ? " · winget kullanılabilir" : " · winget bulunamadı (manuel güncelleme)"}`
        : "Onayınız olmadan hiçbir kurulum veya güncelleme yapılmaz.";
      if (data.winget_available && (!data.available || data.update_available)) {
        btn.textContent = data.available ? "Onayla ve Güncelle" : "Onayla ve Kur";
        btn.classList.remove("hidden");
      }
      if ($("ffmpeg-btn")) {
        $("ffmpeg-btn").textContent = data.available ? `FFmpeg ${data.version || "OK"}` : "⚠ FFmpeg Yok";
      }
    } catch (err) {
      statusEl.textContent = `FFmpeg durumu alınamadı: ${err.message}`;
    }
  },
  async confirmFfmpegUpdate() {
    if (!window.confirm("FFmpeg winget üzerinden güncellensin / kurulsun mu?")) return;
    const statusEl = $("ffmpeg-status-text");
    const btn = $("ffmpeg-update-btn");
    btn.disabled = true;
    statusEl.textContent = "FFmpeg winget üzerinden işleniyor, lütfen bekleyin…";
    try {
      const res = await fetch("/api/ffmpeg/update", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ confirmed: true }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      statusEl.textContent = data.message;
      btn.classList.add("hidden");
      state.ffmpegAvailable = Boolean(data.available);
      if ($("ffmpeg-btn")) {
        $("ffmpeg-btn").textContent = data.available ? `FFmpeg ${data.version || "OK"}` : "⚠ FFmpeg Yok";
      }
      setStatus(data.message);
    } catch (err) {
      statusEl.textContent = `Hata: ${err.message}`;
    } finally {
      btn.disabled = false;
    }
  },
};

window.CueKey = CueKey;

/* ---------------------------------------------------------- DOM startup */

function setHelpLanguage(lang) {
  $("help-body").innerHTML = HELP_CONTENT[lang] || HELP_CONTENT.tr;
  for (const b of $("help-lang").children) {
    b.classList.toggle("active", b.dataset.value === lang);
  }
}

// Closing the window ends the program, so do not drop a running analysis silently.
window.addEventListener("beforeunload", (e) => {
  if (state.busy) e.preventDefault();
});

document.addEventListener("DOMContentLoaded", async () => {
  buildWheel();
  renderTable();
  setHelpLanguage("tr");

  // File & folder inputs
  $("file-input").addEventListener("change", (e) => uploadBrowserFiles(e.target.files));
  $("folder-input").addEventListener("change", (e) => uploadBrowserFiles(e.target.files));

  $("local-path-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter") CueKey.submitLocalPath();
  });

  // Audio player progress & click-to-seek
  const audio = $("audio-player");
  audio.addEventListener("timeupdate", () => {
    const dur = audio.duration || 0;
    const cur = audio.currentTime || 0;
    $("time-readout").textContent = `${mmss(cur)} / ${mmss(dur)}`;
    $("playhead").style.left = dur > 0 ? `${(cur / dur) * 100}%` : "0%";
  });
  audio.addEventListener("ended", () => {
    if (!audio.loop) $("play-btn").textContent = "▶ Dinle";
  });
  $("cue-strip").addEventListener("click", (e) => {
    if (!audio.src || !Number.isFinite(audio.duration) || audio.duration <= 0) return;
    const rect = $("cue-strip").getBoundingClientRect();
    const pct = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    audio.currentTime = pct * audio.duration;
  });

  // Modals
  $("help-lang").addEventListener("click", (e) => {
    const btn = e.target.closest("button");
    if (btn) setHelpLanguage(btn.dataset.value);
  });
  for (const modalId of ["help-modal", "path-modal"]) {
    $(modalId).addEventListener("click", (e) => {
      if (e.target === $(modalId)) $(modalId).classList.remove("open");
    });
  }
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      CueKey.closeHelp();
      CueKey.closePathModal();
      Silence.close();
    }
  });

  // Mode segmented control (recomputes feedback instantaneously)
  $("analysis-mode").addEventListener("click", async (e) => {
    const btn = e.target.closest("button");
    if (!btn) return;
    state.analysisMode = btn.dataset.value;
    for (const b of $("analysis-mode").children) b.classList.toggle("active", b === btn);
    if (!isPyWebView() && state.tracks.some((t) => t.bpm != null)) {
      try {
        const res = await fetch("/api/recompute-feedback", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ mode: state.analysisMode, notation: state.notation }),
        });
        if (res.ok) {
          const data = await res.json();
          for (const t of data.tracks || []) upsertTrack(t);
          if (state.selectedId) selectTrack(state.selectedId);
        }
      } catch { /* ignore */ }
    }
  });

  // Key notation switch
  $("notation").addEventListener("click", (e) => {
    const btn = e.target.closest("button");
    if (!btn) return;
    state.notation = btn.dataset.value;
    for (const b of $("notation").children) b.classList.toggle("active", b === btn);
    renderTable();
    if (state.selectedId !== null) selectTrack(state.selectedId);
  });

  // Quick filter pills
  $("quick-filter").addEventListener("click", (e) => {
    const btn = e.target.closest("button");
    if (!btn) return;
    state.quickFilter = btn.dataset.value;
    for (const b of $("quick-filter").children) b.classList.toggle("active", b === btn);
    renderTable();
  });

  $("filter").addEventListener("input", (e) => {
    state.filter = e.target.value;
    renderTable();
  });

  // Sortable columns
  for (const th of document.querySelectorAll("th.sortable")) {
    th.addEventListener("click", () => {
      const key = th.dataset.sort;
      state.sortDir = state.sortKey === key ? -state.sortDir : 1;
      state.sortKey = key;
      for (const other of document.querySelectorAll("th .arrow")) other.remove();
      const arrow = document.createElement("span");
      arrow.className = "arrow";
      arrow.textContent = state.sortDir > 0 ? "▲" : "▼";
      th.appendChild(arrow);
      renderTable();
    });
  }

  // Drag & Drop support (both browser File objects and pywebview full paths)
  const overlay = $("drop-overlay");
  let dragDepth = 0;
  document.addEventListener("dragenter", (e) => { e.preventDefault(); dragDepth++; overlay.classList.add("active"); });
  document.addEventListener("dragleave", (e) => {
    e.preventDefault();
    if (--dragDepth <= 0) { dragDepth = 0; overlay.classList.remove("active"); }
  });
  document.addEventListener("dragover", (e) => e.preventDefault());
  document.addEventListener("drop", async (e) => {
    e.preventDefault();
    dragDepth = 0;
    overlay.classList.remove("active");
    const files = [...(e.dataTransfer.files || [])];
    if (!files.length) return;
    if (isPyWebView()) {
      const paths = files.map((f) => f.pywebviewFullPath).filter(Boolean);
      if (paths.length) await window.pywebview.api.queue_paths(paths);
    } else {
      await uploadBrowserFiles(files);
    }
  });

  // Fetch backend info in browser mode
  if (!isPyWebView()) {
    try {
      const res = await fetch("/api/info");
      if (res.ok) {
        const info = await res.json();
        $("version").textContent = `v${info.version}`;
        state.ffmpegAvailable = Boolean(info.ffmpeg_available);
        if (!state.ffmpegAvailable) {
          setStatus("Not: FFmpeg bulunamadı — WAV/FLAC/OGG tam çalışır; MP3/M4A için 'winget install Gyan.FFmpeg' önerilir.");
        }
      }
    } catch { /* pywebview mode */ }
  } else {
    window.addEventListener("pywebviewready", async () => {
      const info = await window.pywebview.api.app_info();
      $("version").textContent = `v${info.version}`;
    });
  }
});
