/* CueKey DJ Inspector Help & DJ Prep Guide (Turkish & English) */

"use strict";

const HELP_CONTENT = {
  tr: `
    <h3>Neden Bu Aracı Kullanıyoruz?</h3>
    <p>Flow veya benzeri AI müzik üreticilerinden çıkan parçalarda <b>etikette yazan BPM ile gerçek tempo</b> farklı çıkabilir, parça içinde <b>tempo kayması (drift)</b> olabilir veya ton (key) hiç tutmayabilir. Bu araç parçaları ve loop'ları sanal DJ deck'inize atmadan önce 9 teknik başlıkta denetler.</p>

    <h3>Kontrol Edilen 9 DJ Kriteri</h3>
    <ul>
      <li><b>1. Ham BPM &amp; Küsurat:</b> <code>123.72 BPM</code> gibi ondalıklı değerleri yakalar ve <code>÷2 / ×2</code> adaylarını gösterir.</li>
      <li><b>2. Tempo Sabitliği (Drift):</b> Şarkı boyunca pencereli BPM ölçer. Girişi 122, ortası 124 BPM olan kayan parçaları kırmızıyla uyarır.</li>
      <li><b>3. İlk Vuruş (Cue 1) &amp; Başlangıç Boşluğu:</b> Baştaki sessizliği milisaniye bazında ölçer, ilk kick noktasını işaretler.</li>
      <li><b>4. Ton (Key) &amp; Camelot Çarkı:</b> Harmonik geçiş için uyumlu 4 tonu (aynı, ±1 komşu ve majör/minör akrabası) ve güven skorunu verir.</li>
      <li><b>5. Loop Bar &amp; Sıfır Geçiş (Zero-Crossing):</b> Loop'ların tam <code>1, 2, 4, 8, 16</code> bar olup olmadığını ve baş/son birleşiminde çıt (click) riski bulunup bulunmadığını denetler.</li>
      <li><b>6. Intro / Outro Uzunluğu:</b> Geçiş eğitimi için en az 8–16 bar temiz giriş/çıkış olup olmadığına bakar.</li>
      <li><b>7. Vokal Çakışma Riski:</b> İlk/son 8 bar'da yoğun orta frekans (vokal/melodi) varsa EQ'da Mid kısmanız için uyarır.</li>
      <li><b>8. Ses Yüksekliği (LUFS) &amp; Clipping:</b> <code>-9 LUFS</code> kulüp referansına göre deck üzerinde kaç dB Trim/Gain yapmanız gerektiğini önerir.</li>
      <li><b>9. VBR &amp; Sahte Kalite (Spectral Cutoff):</b> Deck'te beatgrid kayması yapan <b>VBR MP3</b> dosyalarını ve 16 kHz'de kesilen sahte 320 kbps / WAV dönüşümlerini yakalar.</li>
    </ul>

    <h3>Hazırlık Araçları</h3>
    <p class="dim">Düzeltme butonları <b>orijinal dosyanıza asla dokunmaz</b>; yanındaki <code>Prepared_DJ_Files</code> klasörüne temiz kopya üretir ve otomatik yeniden analiz eder:</p>
    <ul>
      <li><b>✂ Sessizliği Kontrol Et:</b> Baştaki ve sondaki sessizliği bulur, silinecek yeri kırmızıyla gösterir. Dinleyip çizgiyi kaydırabilirsiniz; siz onaylamadan hiçbir şey kesilmez.</li>
      <li><b>🔁 Tam Bar Loop Kes:</b> Bozuk süreli loop'u en yakın tam bar uzunluğuna ve sıfır-geçişe (çıtlamasız) oturtur.</li>
      <li><b>💿 320 CBR MP3 / 🎚 44.1kHz WAV:</b> VBR veya uyumsuz örnekleme hızındaki dosyaları deck dostu sabit formata dönüştürür.</li>
    </ul>
  `,
  en: `
    <h3>Why CueKey DJ Inspector?</h3>
    <p>AI-generated tracks (Flow, Suno, Lyria, etc.) and web downloads often suffer from <b>fractional BPM mismatch, tempo drift, wrong key tags, leading silence, VBR seek drift, or unaligned loop bars</b>. Inspect and fix your crate locally before loading into your DJ deck.</p>

    <h3>9 Automated Checks</h3>
    <ul>
      <li><b>Exact Fractional BPM &amp; ÷2 / ×2</b> candidates + Tap Tempo override.</li>
      <li><b>Sliding-Window Tempo Drift</b> detection for unstable AI/live beats.</li>
      <li><b>First Beat (Cue 1) &amp; Leading/Trailing Silence</b> measurement.</li>
      <li><b>Camelot / Open Key / Classic Key</b> + confidence &amp; runner-up candidate.</li>
      <li><b>Loop Bar Length (1/2/4/8/16) &amp; Zero-Crossing</b> seam click detection.</li>
      <li><b>Intro / Outro Bar Phrasing</b> &amp; <b>Mid-Band Vocal Clash Risk</b>.</li>
      <li><b>Integrated LUFS, Recommended Trim Gain &amp; Clipping</b> inspection.</li>
      <li><b>CBR vs VBR &amp; Spectral Cutoff</b> (fake 320kbps / lossless detection).</li>
    </ul>
  `,
};
