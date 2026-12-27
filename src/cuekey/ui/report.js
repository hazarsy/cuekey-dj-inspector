/* Visible error notices and the problem report. A report is only ever shown,
   copied or saved here: this file never sends it anywhere. */

"use strict";

const Report = (() => {
  const events = [];
  const MAX_EVENTS = 40;
  let body = "";

  function note(text) {
    const time = new Date().toLocaleTimeString("tr-TR");
    events.push(`${time} ${String(text).slice(0, 600)}`);
    if (events.length > MAX_EVENTS) events.shift();
  }

  /* One notice at a time; a newer error replaces the older one. */
  function error(title, detail = "") {
    note(`HATA: ${title}${detail ? ` | ${detail}` : ""}`);
    $("toast-title").textContent = title;
    $("toast-detail").textContent = detail;
    $("toast").classList.remove("hidden");
  }

  function dismiss() { $("toast").classList.add("hidden"); }

  function fullText() {
    const what = $("report-what").value.trim();
    return `### Ne oldu?\n${what || "(yazılmadı)"}\n\n${body}`;
  }

  async function open() {
    dismiss();
    $("report-modal").classList.add("open");
    $("report-note").textContent = "";
    $("report-preview").textContent = "Rapor hazırlanıyor…";
    try {
      const res = await fetch("/api/report", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ events }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      body = (await res.json()).text;
    } catch (err) {
      // The program itself may be what failed; still offer what the page knows.
      body = `### Sistem\n- Program yanıt vermiyor (${err.message})\n- ${navigator.userAgent}\n\n### Son olaylar\n${events.map((e) => `- ${e}`).join("\n")}`;
    }
    $("report-preview").textContent = fullText();
    $("report-what").focus();
  }

  function close() { $("report-modal").classList.remove("open"); }

  async function copy() {
    try {
      await navigator.clipboard.writeText(fullText());
      $("report-note").textContent = "Rapor kopyalandı. İstediğiniz yere Ctrl+V ile yapıştırabilirsiniz.";
      return true;
    } catch {
      $("report-note").textContent = "Kopyalanamadı. Metni elle seçin veya dosya olarak kaydedin.";
      return false;
    }
  }

  function save() {
    const url = URL.createObjectURL(new Blob([fullText()], { type: "text/plain;charset=utf-8" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = "cuekey-hata-raporu.txt";
    a.click();
    URL.revokeObjectURL(url);
    $("report-note").textContent = "Rapor cuekey-hata-raporu.txt olarak indirildi.";
  }

  async function github() {
    if (!(await copy())) return;
    try {
      const res = await fetch("/api/open-issues", { method: "POST" });
      if (!res.ok || !(await res.json()).opened) throw new Error();
      $("report-note").textContent = "GitHub tarayıcınızda açıldı. Rapor kopyalandı: metin kutusuna Ctrl+V ile yapıştırıp gönderin.";
    } catch {
      $("report-note").textContent = "GitHub açılamadı. Rapor kopyalandı, elle yapıştırabilirsiniz.";
    }
  }

  /* The program has no console window, so losing it must be visible here. */
  function watchConnection() {
    let timer = null;
    let lost = false;
    const source = new EventSource("/api/alive");
    source.onopen = () => {
      clearTimeout(timer);
      timer = null;
      if (lost) {
        lost = false;
        $("offline").classList.add("hidden");
        note("Programla bağlantı yeniden kuruldu.");
      }
    };
    source.onerror = () => {
      if (timer || lost) return;
      timer = setTimeout(() => {
        timer = null;
        lost = true;
        note("HATA: Programla bağlantı koptu.");
        $("offline").classList.remove("hidden");
      }, 5000);
    };
  }

  window.addEventListener("error", (e) => {
    if (e.message) error("Beklenmedik bir hata oluştu", `${e.message} (${(e.filename || "").split("/").pop()}:${e.lineno})`);
  });
  window.addEventListener("unhandledrejection", (e) => {
    error("Beklenmedik bir hata oluştu", String((e.reason && e.reason.message) || e.reason));
  });

  document.addEventListener("DOMContentLoaded", () => {
    if (isPyWebView()) return;
    note("Arayüz açıldı.");
    watchConnection();
    $("report-what").addEventListener("input", () => { $("report-preview").textContent = fullText(); });
    $("report-modal").addEventListener("click", (e) => { if (e.target === $("report-modal")) close(); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") close(); });
  });

  return { note, error, dismiss, open, close, copy, save, github };
})();
