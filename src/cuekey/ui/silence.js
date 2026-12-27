/* Silence review: detect -> show -> listen -> confirm. Nothing is written
   before the user presses the confirm button (/api/trim). */

"use strict";

const Silence = (() => {
  const LOUD_DB = -50;   // above this the removed part is clearly audible
  const SILENT_DB = -70; // below this it is real silence
  const TOP_DB = 0;
  const FLOOR_DB = -100;
  const LISTEN_SEC = 4;
  const SIDES = ["head", "tail"];

  let info = null;
  let trackId = null;
  let level = "strict";
  let cut = { head: 0, tail: 0 };
  let enabled = { head: false, tail: false };
  let saving = false;
  let playingBtn = null;
  const player = new Audio();

  const sec = (v, digits = 2) => `${v.toLocaleString("tr-TR", { minimumFractionDigits: digits, maximumFractionDigits: digits })} sn`;
  const clock = (v) => `${mmss(v)},${Math.floor((v % 1) * 10)}`;
  const el = (side, name) => $(`sil-${side}-${name}`);
  const start = () => (enabled.head ? cut.head : 0);
  const end = () => (enabled.tail ? cut.tail : info.duration);
  const removed = (side) => (side === "head" ? cut.head : info.duration - cut.tail);

  function clampCut(side, value) {
    const region = info[side];
    if (side === "head") return Math.min(Math.max(0, value), region.to, Math.max(0, end() - info.min_remaining));
    return Math.max(Math.min(info.duration, value), region.from, Math.min(info.duration, start() + info.min_remaining));
  }

  /* Loudest moment inside the part that would be deleted. */
  function removedPeak(side) {
    const { from, to, db } = info[side];
    const step = (to - from) / db.length;
    let peak = FLOOR_DB;
    db.forEach((v, i) => {
      const a = from + i * step;
      const inside = side === "head" ? a + step <= cut.head + step * 0.01 : a >= cut.tail - step * 0.01;
      if (inside && v > peak) peak = v;
    });
    return peak;
  }

  function verdict(side) {
    if (!enabled[side]) return ["off", side === "head" ? "Başa dokunulmayacak." : "Sona dokunulmayacak."];
    if (removed(side) < 0.001) return ["off", "Silinecek bölüm yok."];
    const peak = Math.round(removedPeak(side));
    if (peak > LOUD_DB) return ["bad", `Dikkat: silinecek bölümde duyulan ses var (${peak} dB).`];
    if (peak > SILENT_DB) return ["warn", `Çok kısık ses var (${peak} dB). Yankı kuyruğu olabilir, dinleyip karar verin.`];
    return ["ok", "Tam sessizlik, duyulan bir şey silinmiyor."];
  }

  function draw(side) {
    const canvas = el(side, "canvas");
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    if (!width) return;
    const ratio = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    const g = canvas.getContext("2d");
    g.scale(ratio, ratio);
    const css = getComputedStyle(document.documentElement);
    const keep = css.getPropertyValue("--accent-2").trim();
    const drop = css.getPropertyValue("--danger").trim();

    const { from, to, db } = info[side];
    const x = (t) => ((t - from) / (to - from)) * width;
    const cutX = x(cut[side]);
    const on = enabled[side];
    if (on) {
      g.fillStyle = drop;
      g.globalAlpha = 0.16;
      if (side === "head") g.fillRect(0, 0, cutX, height);
      else g.fillRect(cutX, 0, width - cutX, height);
    }
    const bar = width / db.length;
    db.forEach((v, i) => {
      const mid = (i + 0.5) * bar;
      const gone = on && (side === "head" ? mid < cutX : mid > cutX);
      const h = Math.max(1, ((Math.min(v, TOP_DB) - FLOOR_DB) / (TOP_DB - FLOOR_DB)) * (height - 8));
      g.globalAlpha = on ? 0.9 : 0.4;
      g.fillStyle = gone ? drop : keep;
      g.fillRect(i * bar, (height - h) / 2, Math.max(0.6, bar - 0.3), h);
    });
    g.globalAlpha = 1;
    const handle = el(side, "handle");
    handle.style.left = `${(cutX / width) * 100}%`;
    handle.classList.toggle("off", !on);
  }

  function render() {
    for (const side of SIDES) {
      el(side, "on").checked = enabled[side];
      el(side, "amount").textContent = enabled[side] ? sec(removed(side), 3) : "—";
      const [cls, text] = verdict(side);
      el(side, "verdict").textContent = text;
      el(side, "verdict").className = `sil-verdict ${cls}`;
      const active = enabled[side] && removed(side) >= 0.001;
      el(side, "removed").disabled = !active;
      for (const b of el(side, "nudge").children) b.disabled = !enabled[side];
      const handle = el(side, "handle");
      handle.setAttribute("aria-valuemin", info[side].from.toFixed(3));
      handle.setAttribute("aria-valuemax", info[side].to.toFixed(3));
      handle.setAttribute("aria-valuenow", cut[side].toFixed(3));
      handle.setAttribute("aria-valuetext", `${sec(removed(side), 3)} silinecek`);
      el(side, "from").textContent = clock(info[side].from);
      el(side, "to").textContent = clock(info[side].to);
      draw(side);
    }
    const total = start() + (info.duration - end());
    const nothing = total < 0.001;
    $("sil-total").textContent = nothing
      ? `Süre değişmiyor: ${clock(info.duration)}`
      : `Süre ${clock(info.duration)} → ${clock(info.duration - total)} (${sec(total)} kısalır)`;
    $("sil-confirm").disabled = nothing || saving || info.all_silent;
    $("sil-confirm").textContent = saving ? "Kaydediliyor…" : "✂ Onayla ve Kes";
    for (const b of $("sil-level").children) b.classList.toggle("active", b.dataset.value === level);
  }

  function applySuggestion() {
    cut = { head: info[level].start, tail: info[level].end };
    enabled = {
      head: !info.all_silent && cut.head >= 0.005,
      tail: !info.all_silent && info.duration - cut.tail >= 0.005,
    };
  }

  function setCut(side, value) {
    cut[side] = clampCut(side, value);
    enabled[side] = true;
    stop();
    render();
  }

  function stop() {
    player.pause();
    if (playingBtn) playingBtn.classList.remove("active");
    playingBtn = null;
  }

  async function listen(btn, side, what) {
    const again = playingBtn === btn;
    stop();
    if (again) return;
    let a, b, fadeIn = false, fadeOut = false;
    if (what === "removed") {
      [a, b] = side === "head" ? [0, cut.head] : [cut.tail, info.duration];
    } else if (side === "head") {
      a = start();
      b = Math.min(end(), a + LISTEN_SEC);
      fadeIn = a > 0;
    } else {
      b = end();
      a = Math.max(start(), b - LISTEN_SEC);
      fadeOut = b < info.duration;
    }
    $("audio-player").pause();
    $("play-btn").textContent = "▶ Dinle";
    const query = new URLSearchParams({ start: a, end: b, fade_in: fadeIn, fade_out: fadeOut });
    player.src = `/api/silence/${encodeURIComponent(trackId)}/preview?${query}`;
    playingBtn = btn;
    btn.classList.add("active");
    try {
      await player.play();
    } catch (err) {
      if (err.name !== "AbortError") {
        stop();
        $("sil-note").textContent = "Önizleme çalınamadı.";
      }
    }
  }

  async function open() {
    const track = state.byId.get(state.selectedId);
    if (!track || isPyWebView()) return;
    setStatus("Baştaki ve sondaki sessizlik ölçülüyor…");
    try {
      const res = await fetch(`/api/silence/${encodeURIComponent(track.id)}`);
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      info = data;
    } catch (err) {
      showError("Sessizlik kontrolü açılamadı", err);
      return;
    }
    trackId = track.id;
    level = "strict";
    saving = false;
    applySuggestion();
    $("sil-name").textContent = track.name;
    const copy = info.keeps_format
      ? `Orijinal dosya değişmez. Aynı kalitede yeni bir ${info.output_format} kopyası oluşur.`
      : "Orijinal dosya değişmez. Ses ikinci kez sıkıştırılmasın diye kopya WAV olur.";
    $("sil-note").textContent = info.all_silent
      ? "Bu dosyada hiç ses bulunamadı, kesilecek bir şey yok."
      : `${copy} Rekordbox'taki cue noktaları yeni dosyaya geçmez.`;
    $("silence-modal").classList.add("open");
    render();
    setStatus("Sessizlik kontrolü açık: kesim yerlerini inceleyip onaylayın.");
  }

  function close() {
    if (saving) return;
    stop();
    $("silence-modal").classList.remove("open");
  }

  async function confirm() {
    if (saving || !info) return;
    stop();
    saving = true;
    render();
    try {
      const res = await fetch("/api/trim", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ track_id: trackId, start: start(), end: enabled.tail ? cut.tail : null }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      saving = false;
      close();
      CueKey.onEvent({ type: "queued", tracks: [data.track] });
      selectTrack(data.track.id);
      if (!state.busy) await runBrowserAnalysisQueue([state.byId.get(data.track.id)]);
      setStatus(`Kesilmiş kopya hazır: ${data.output_path}`);
    } catch (err) {
      saving = false;
      render();
      $("sil-note").textContent = err.message;
      Report.note(`HATA: Kesilemedi | ${err.message}`);
    }
  }

  function wire() {
    player.addEventListener("ended", stop);
    $("silence-modal").addEventListener("click", (e) => { if (e.target === $("silence-modal")) close(); });
    $("sil-level").addEventListener("click", (e) => {
      const btn = e.target.closest("button");
      if (!btn) return;
      level = btn.dataset.value;
      stop();
      applySuggestion();
      render();
    });
    for (const side of SIDES) {
      el(side, "on").addEventListener("change", (e) => {
        enabled[side] = e.target.checked;
        if (enabled[side]) cut[side] = clampCut(side, cut[side]);
        stop();
        render();
      });
      el(side, "nudge").addEventListener("click", (e) => {
        const btn = e.target.closest("button");
        if (btn) setCut(side, cut[side] + Number(btn.dataset.step));
      });
      el(side, "kept").addEventListener("click", (e) => listen(e.currentTarget, side, "kept"));
      el(side, "removed").addEventListener("click", (e) => listen(e.currentTarget, side, "removed"));

      const wrap = el(side, "wave");
      const toTime = (e) => {
        const box = wrap.getBoundingClientRect();
        const { from, to } = info[side];
        return from + ((e.clientX - box.left) / box.width) * (to - from);
      };
      wrap.addEventListener("pointerdown", (e) => {
        wrap.setPointerCapture(e.pointerId);
        setCut(side, toTime(e));
      });
      wrap.addEventListener("pointermove", (e) => {
        if (wrap.hasPointerCapture(e.pointerId)) setCut(side, toTime(e));
      });
      el(side, "handle").addEventListener("keydown", (e) => {
        const step = e.shiftKey ? 0.1 : 0.01;
        if (e.key === "ArrowLeft") setCut(side, cut[side] - step);
        else if (e.key === "ArrowRight") setCut(side, cut[side] + step);
        else return;
        e.preventDefault();
      });
    }
    window.addEventListener("resize", () => { if ($("silence-modal").classList.contains("open")) render(); });
  }

  document.addEventListener("DOMContentLoaded", wire);
  return { open, close, confirm };
})();
