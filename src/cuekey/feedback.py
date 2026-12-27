"""Turkish DJ readiness coaching, Camelot compatibility, and actionable feedback builder."""

from __future__ import annotations

from cuekey.camelot import MAJOR, Key
from cuekey.models import (
    FeedbackItem,
    FeedbackReport,
    TrackAnalysis,
)

_STATUS_RANK = {"ok": 0, "warn": 1, "bad": 2}
_VALID_MODES = {"auto", "track", "loop"}
_CLEAN_BAR_CHOICES = (1, 2, 4, 8, 16, 32)


def _worst_status(a: str, b: str) -> str:
    return a if _STATUS_RANK.get(a, 0) >= _STATUS_RANK.get(b, 0) else b


def compatible_camelot_codes(key: Key) -> list[str]:
    """Return [same, -1, +1, relative] Camelot codes, e.g. 8A -> ['8A', '7A', '9A', '8B']."""
    num = key.wheel_number
    letter = "B" if key.mode == MAJOR else "A"
    rel_letter = "A" if letter == "B" else "B"
    prev_num = (num - 2) % 12 + 1
    next_num = num % 12 + 1
    return [
        f"{num}{letter}",
        f"{prev_num}{letter}",
        f"{next_num}{letter}",
        f"{num}{rel_letter}",
    ]


def build_feedback(analysis: TrackAnalysis, mode: str = "auto") -> FeedbackReport:
    """Evaluate 9 DJ technical inspection categories and produce a Turkish coaching report."""
    if mode not in _VALID_MODES:
        raise ValueError(f"mode must be one of {sorted(_VALID_MODES)}, got {mode!r}")

    items: list[FeedbackItem] = []
    penalties = 0

    rhythm = analysis.rhythm
    loop = analysis.loop
    structure = analysis.structure
    quality = analysis.quality

    # 1. rhythm: BPM & Küsurat
    bpm_raw = rhythm.bpm_raw if rhythm is not None else analysis.bpm
    bpm_snapped = rhythm.bpm_snapped if rhythm is not None else float(round(analysis.bpm))
    bpm_half = rhythm.bpm_half if rhythm is not None else round(bpm_raw / 2.0, 2)
    bpm_double = rhythm.bpm_double if rhythm is not None else round(bpm_raw * 2.0, 2)
    frac_diff = abs(bpm_raw - round(bpm_raw))

    if frac_diff > 0.15:
        penalties += 4
        items.append(
            FeedbackItem(
                category="rhythm",
                title="BPM & Küsurat",
                status="warn",
                message=(
                    f"Ham tempo {bpm_raw:.2f} BPM (en yakın tam/yuvarlanmış: {bpm_snapped:.2f} BPM; "
                    f"alternatifler ÷2: {bpm_half:.2f} / ×2: {bpm_double:.2f} BPM). Küsurat farkı yüksek: "
                    "deck üzerinde ondalık BPM değerini birebir eşitleyin, tam sayıya yuvarlamak geçişte kayma yapar."
                ),
            )
        )
    else:
        items.append(
            FeedbackItem(
                category="rhythm",
                title="BPM & Küsurat",
                status="ok",
                message=(
                    f"Tempo {bpm_snapped:.2f} BPM (ham ölçüm: {bpm_raw:.2f} BPM; "
                    f"÷2: {bpm_half:.2f} / ×2: {bpm_double:.2f} BPM). Tam sayıya çok yakın, pitch eşitlemesi kolay."
                ),
            )
        )

    # 2. drift: Tempo Sabitliği
    is_steady = rhythm.is_steady_tempo if rhythm is not None else True
    drift_range = rhythm.drift_bpm_range if rhythm is not None else 0.0
    if not is_steady or drift_range >= 1.2:
        if drift_range > 2.0:
            penalties += 25
            items.append(
                FeedbackItem(
                    category="drift",
                    title="Tempo Sabitliği",
                    status="bad",
                    message=(
                        f"Ciddi tempo dalgalanması tespit edildi ({drift_range:.2f} BPM yayılım). "
                        "AI üretimi veya canlı kayıt kaynaklı tempo kayması nedeniyle sabit beatgrid tutmaz; "
                        "hızlı cut geçiş yapın veya DAW'da warp/quantize uygulayın."
                    ),
                )
            )
        else:
            penalties += 12
            items.append(
                FeedbackItem(
                    category="drift",
                    title="Tempo Sabitliği",
                    status="warn",
                    message=(
                        f"Orta düzeyde tempo dalgalanması var ({drift_range:.2f} BPM yayılım). "
                        "AI/canlı davul kaynaklı mikro kaymalar uzun mikslerde beatgrid'i kaçırabilir; "
                        "jog wheel ile kulaktan düzeltmeye hazır olun."
                    ),
                )
            )
    else:
        items.append(
            FeedbackItem(
                category="drift",
                title="Tempo Sabitliği",
                status="ok",
                message=(
                    f"Tempo parça boyunca sabit ({drift_range:.2f} BPM sapma). "
                    "Sabit beatgrid ve uzun geçişler için güvenilir."
                ),
            )
        )

    # 3. offset: İlk Vuruş & Sessizlik
    leading_sec = rhythm.leading_silence_sec if rhythm is not None else 0.0
    trailing_sec = rhythm.trailing_silence_sec if rhythm is not None else 0.0
    first_beat_sec = (
        rhythm.first_beat_sec
        if rhythm is not None
        else (analysis.cues[0].seconds if analysis.cues else 0.0)
    )
    if leading_sec > 0.15:
        penalties += 6
        items.append(
            FeedbackItem(
                category="offset",
                title="İlk Vuruş & Sessizlik",
                status="warn",
                message=(
                    f"Parça başında {leading_sec:.2f} sn sessizlik var; ilk vuruş (Cue 1) "
                    f"{first_beat_sec:.3f} sn noktasında. Play tuşunda gecikme yaşamamak için "
                    "baştaki sessizliği kontrol edip kesin veya Hot Cue 1'i ilk vuruşa sabitleyin."
                ),
                fix_action="trim_silence",
            )
        )
    else:
        items.append(
            FeedbackItem(
                category="offset",
                title="İlk Vuruş & Sessizlik",
                status="ok",
                message=(
                    f"Başlangıç temiz (sessizlik: {leading_sec:.3f} sn). "
                    f"Önerilen Cue 1 / ilk vuruş noktası: {first_beat_sec:.3f} sn."
                    + (f" Sonda {trailing_sec:.1f} sn sessiz veya çok kısık bölüm var." if trailing_sec > 1.0 else "")
                ),
                fix_action="trim_silence" if trailing_sec > 1.0 else None,
            )
        )

    # 4. key: Ton & Camelot Uyumu
    compat_codes = compatible_camelot_codes(analysis.key.key)
    cam_str = analysis.key.key.camelot
    std_str = analysis.key.key.standard
    compat_joined = ", ".join(compat_codes)

    if analysis.key.confidence < 0.35:
        penalties += 5
        runner = analysis.key.runner_up
        runner_text = f"{runner.camelot} ({runner.standard})" if runner is not None else "belirsiz"
        items.append(
            FeedbackItem(
                category="key",
                title="Ton & Camelot Uyumu",
                status="warn",
                message=(
                    f"Tahmini ton: {cam_str} ({std_str}) — uyumlu Camelot tonları: {compat_joined}. "
                    f"Ancak ton güven skoru düşük ({analysis.key.confidence:.0%}); yoğun/AI armoni "
                    f"nedeniyle alternatif ton {runner_text} olabilir. Harmonik geçişi kulakla doğrulayın."
                ),
            )
        )
    else:
        items.append(
            FeedbackItem(
                category="key",
                title="Ton & Camelot Uyumu",
                status="ok",
                message=(
                    f"Ton: {cam_str} ({std_str}) — güven {analysis.key.confidence:.0%}. "
                    f"Harmonik miks için uyumlu Camelot kodları: {compat_joined}."
                ),
            )
        )

    # 5. loop: Loop Bar & Sıfır Geçiş Kontrolü
    evaluate_loop = mode == "loop" or (
        mode == "auto" and loop is not None and loop.is_loop_candidate
    )
    if evaluate_loop:
        if loop is not None:
            clean_bars = loop.is_clean_bar_length
            seamless = loop.seamless_loop_ok
            est_bars = loop.estimated_bars
            nearest_bars = loop.nearest_clean_bars
            err_ms = loop.bar_error_ms
            jump = loop.boundary_jump
        else:
            ref_bpm = bpm_snapped if bpm_snapped > 0 else max(analysis.bpm, 120.0)
            est_bars = (analysis.duration * ref_bpm / 60.0) / 4.0
            nearest_bars = min(_CLEAN_BAR_CHOICES, key=lambda b: abs(est_bars - b))
            err_bars = abs(est_bars - nearest_bars)
            err_ms = err_bars * 4.0 * (60.0 / ref_bpm) * 1000.0
            clean_bars = err_bars <= 0.03
            seamless = True
            jump = 0.0

        if not clean_bars and not seamless:
            penalties += 35
            items.append(
                FeedbackItem(
                    category="loop",
                    title="Loop Bar & Sıfır Geçiş Kontrolü",
                    status="bad",
                    message=(
                        f"Loop uzunluğu tam bar değil ({est_bars:.2f} bar; en yakın standart: "
                        f"{nearest_bars} bar, {err_ms:.0f} ms sapma) ve sıfır geçiş sınırında "
                        f"sıçrama var ({jump:.3f}). Döngüde hem ritim kayar hem çıt sesi (click) "
                        "oluşur; mikro-fade destekli otomatik bar kırpma uygulayın."
                    ),
                    fix_action="trim_loop_bars",
                )
            )
        elif not clean_bars:
            penalties += 25
            items.append(
                FeedbackItem(
                    category="loop",
                    title="Loop Bar & Sıfır Geçiş Kontrolü",
                    status="bad",
                    message=(
                        f"Loop uzunluğu tam bar ölçüsüne oturmuyor ({est_bars:.2f} bar; "
                        f"hedef {nearest_bars} bar, {err_ms:.0f} ms fark). Deck üzerinde "
                        "döngüye alındığında beat fazı kayacaktır; tam bar uzunluğuna kırpın."
                    ),
                    fix_action="trim_loop_bars",
                )
            )
        elif not seamless:
            penalties += 10
            seam_status = "bad" if jump > 0.15 else "warn"
            items.append(
                FeedbackItem(
                    category="loop",
                    title="Loop Bar & Sıfır Geçiş Kontrolü",
                    status=seam_status,
                    message=(
                        f"Bar ölçüsü doğru ({nearest_bars} bar) fakat başlangıç/bitiş "
                        f"sıfır geçişi temiz değil (sıçrama: {jump:.3f}). Döngü başa sararken "
                        "çıt sesi duyulabilir; 3ms mikro-fade ile düzeltin."
                    ),
                    fix_action="trim_loop_bars",
                )
            )
        else:
            items.append(
                FeedbackItem(
                    category="loop",
                    title="Loop Bar & Sıfır Geçiş Kontrolü",
                    status="ok",
                    message=(
                        f"Kusursuz {nearest_bars} bar loop ({est_bars:.2f} bar). "
                        "Sıfır geçiş (zero-crossing) pürüzsüz ve çıtlamasız döngüye hazır."
                    ),
                )
            )
    elif mode == "auto":
        # Full track in auto mode: skip loop penalty, emit non-penalizing info card
        items.append(
            FeedbackItem(
                category="loop",
                title="Loop Bar & Sıfır Geçiş Kontrolü",
                status="ok",
                message=(
                    "Tam parça olarak değerlendirildi (kısa sample loop değil). "
                    "Deck üzerinde intro/outro bölgelerinde 4 veya 8 bar aktif loop açabilirsiniz."
                ),
            )
        )
    else:
        # Explicit mode == "track"
        items.append(
            FeedbackItem(
                category="loop",
                title="Loop Bar & Sıfır Geçiş Kontrolü",
                status="ok",
                message="Tam parça modu seçili; sample loop kesim kontrolü atlandı.",
            )
        )

    # 6. structure: Intro/Outro & Cümleleme
    if analysis.duration > 45.0 and not evaluate_loop:
        intro_bars = structure.intro_bars if structure is not None else 16.0
        outro_bars = structure.outro_bars if structure is not None else 16.0
        if intro_bars >= 16.0:
            items.append(
                FeedbackItem(
                    category="structure",
                    title="Intro/Outro & Cümleleme",
                    status="ok",
                    message=(
                        f"Kulüp standardı cümleleme: Intro ~{intro_bars:.0f} bar, "
                        f"Outro ~{outro_bars:.0f} bar. Uzun ve kademeli EQ geçişleri için ideal."
                    ),
                )
            )
        elif intro_bars >= 8.0:
            items.append(
                FeedbackItem(
                    category="structure",
                    title="Intro/Outro & Cümleleme",
                    status="ok",
                    message=(
                        f"Intro ~{intro_bars:.0f} bar, Outro ~{outro_bars:.0f} bar. "
                        "8 barlık standart miks penceresi için yeterli; 16 bar geçiş isterseniz "
                        "ilk 4-8 barı loop'a alın."
                    ),
                )
            )
        elif intro_bars >= 4.0:
            penalties += 8
            items.append(
                FeedbackItem(
                    category="structure",
                    title="Intro/Outro & Cümleleme",
                    status="warn",
                    message=(
                        f"Intro kısa (~{intro_bars:.1f} bar; Outro ~{outro_bars:.0f} bar). "
                        "Uzun blend yerine hızlı geçiş yapın veya ilk 4 barı deck üzerinde loop'a bağlayın."
                    ),
                )
            )
        else:
            penalties += 12
            items.append(
                FeedbackItem(
                    category="structure",
                    title="Intro/Outro & Cümleleme",
                    status="warn",
                    message=(
                        f"Intro çok kısa (~{intro_bars:.1f} bar; Outro ~{outro_bars:.0f} bar) — "
                        "parça hemen ana enerjiye giriyor. Drop/cut geçiş tercih edin veya başlangıçta loop kurun."
                    ),
                )
            )
    else:
        items.append(
            FeedbackItem(
                category="structure",
                title="Intro/Outro & Cümleleme",
                status="ok",
                message="Kısa kesit / loop süresinde (≤45 sn) olduğu için uzun intro/outro şartı aranmadı.",
            )
        )

    # 7. vocal: Vokal / Frekans Çakışma Riski
    intro_vocal = structure.intro_vocal_risk if structure is not None else False
    outro_vocal = structure.outro_vocal_risk if structure is not None else False
    if intro_vocal or outro_vocal:
        penalties += 5
        if intro_vocal and outro_vocal:
            zones = "hem intro hem outro"
        elif intro_vocal:
            zones = "intro (ilk 8 bar)"
        else:
            zones = "outro (son 8 bar)"
        items.append(
            FeedbackItem(
                category="vocal",
                title="Vokal / Frekans Çakışma Riski",
                status="warn",
                message=(
                    f"Geçiş bölgesinde ({zones}) yoğun vokal veya melodik orta frekans var. "
                    "Vokal çakışmasını (vocal clash) önlemek için miks sırasında diğer kanalın "
                    "Mid EQ bandını kısın."
                ),
            )
        )
    else:
        items.append(
            FeedbackItem(
                category="vocal",
                title="Vokal / Frekans Çakışma Riski",
                status="ok",
                message="Intro ve outro bölgeleri ritim/davul ağırlıklı; vokal ve orta frekans çakışma riski düşük.",
            )
        )

    # 8. loudness: Ses Yüksekliği LUFS & Clipping
    if quality is not None:
        lufs_str = (
            f"{quality.integrated_lufs:.1f} LUFS"
            if quality.integrated_lufs is not None
            else "ölçülemedi"
        )
        peak_str = f"{quality.sample_peak_dbfs:.1f} dBFS"
        gain_str = f"{quality.recommended_gain_db:+.1f} dB"
        if quality.has_clipping:
            penalties += 10
            clip_status = "bad" if quality.clipped_samples >= 100 else "warn"
            items.append(
                FeedbackItem(
                    category="loudness",
                    title="Ses Yüksekliği LUFS & Clipping",
                    status=clip_status,
                    message=(
                        f"Entegre gürlük: {lufs_str}, Tepe: {peak_str} "
                        f"({quality.clipped_samples} örnekte dijital clipping var!). "
                        f"Kulüp referansı (-9 LUFS) için önerilen kanal Trim/Gain: {gain_str}; "
                        "kırmızı ışıkta distorsiyonu önlemek için gain'i kısın."
                    ),
                )
            )
        else:
            items.append(
                FeedbackItem(
                    category="loudness",
                    title="Ses Yüksekliği LUFS & Clipping",
                    status="ok",
                    message=(
                        f"Entegre gürlük: {lufs_str}, Tepe: {peak_str} (clipping yok). "
                        f"Kulüp referansı (-9 LUFS) için önerilen kanal Trim/Gain ayarı: {gain_str}."
                    ),
                )
            )
    else:
        items.append(
            FeedbackItem(
                category="loudness",
                title="Ses Yüksekliği LUFS & Clipping",
                status="ok",
                message="Gürlük (LUFS) metrikleri sağlanmadı; mikser kanal metrelerini sarı/yeşil bölgede tutun.",
            )
        )

    # 9. quality: Format, VBR & Frekans Kesimi
    if quality is not None:
        q_status = "ok"
        q_notes: list[str] = []
        q_fix: str | None = None
        is_lossless = quality.bitrate_mode == "LOSSLESS"

        if quality.bitrate_mode == "VBR":
            penalties += 10
            q_status = _worst_status(q_status, "warn")
            q_fix = "convert_cbr"
            q_notes.append(
                "Dosya VBR (Değişken Bit Hızı) MP3 formatında; CDJ ve DJ yazılımlarında "
                "ileri/geri sarma (seek) ve beatgrid kaymasına yol açabilir — CBR 320 kbps veya WAV'a çevirin."
            )

        if not is_lossless and (quality.bitrate_kbps or 320) < 256:
            penalties += 12
            br_val = quality.bitrate_kbps or 0
            low_br_status = "bad" if br_val < 160 else "warn"
            q_status = _worst_status(q_status, low_br_status)
            q_notes.append(
                f"Bit hızı düşük ({br_val} kbps); büyük ses sistemlerinde tizler çamurlaşır "
                "ve bas darbesi zayıflar."
            )

        if quality.is_fake_high_quality:
            penalties += 10
            q_status = _worst_status(q_status, "warn")
            q_notes.append(
                f"Sahte yüksek kalite (transcode) şüphesi: dosya {quality.format_name} "
                f"({quality.bitrate_mode}) görünse de frekans spektrumu "
                f"~{quality.spectral_cutoff_hz:.0f} Hz civarında kesiliyor (YouTube/128 kbps rip izi)."
            )

        if quality.sample_rate > 0 and quality.sample_rate not in (44100, 48000):
            penalties += 5
            q_status = _worst_status(q_status, "warn")
            if q_fix is None:
                q_fix = "convert_wav"
            q_notes.append(
                f"Örnekleme hızı standart dışı ({quality.sample_rate} Hz); donanım uyumluluğu "
                "için 44.1 kHz veya 48 kHz WAV formatına dönüştürün."
            )

        if not q_notes:
            br_info = (
                "Kayıpsız (Lossless)"
                if is_lossless
                else f"{quality.bitrate_mode} {quality.bitrate_kbps or ''} kbps".strip()
            )
            cutoff_info = (
                f", üst frekans uzanımı ~{quality.spectral_cutoff_hz:.0f} Hz"
                if quality.spectral_cutoff_hz > 0
                else ""
            )
            q_msg = (
                f"Format temiz: {quality.format_name} ({br_info}, "
                f"{quality.sample_rate} Hz{cutoff_info}). Kulüp sistemleri ve CDJ'ler ile tam uyumlu."
            )
        else:
            q_msg = " ".join(q_notes)

        items.append(
            FeedbackItem(
                category="quality",
                title="Format, VBR & Frekans Kesimi",
                status=q_status,
                message=q_msg,
                fix_action=q_fix,
            )
        )
    else:
        items.append(
            FeedbackItem(
                category="quality",
                title="Format, VBR & Frekans Kesimi",
                status="ok",
                message="Dosya format detayları mevcut değil.",
            )
        )

    readiness_score = max(0, min(100, 100 - penalties))

    # Deduplicate recommended fixes preserving evaluation order
    recommended_fixes: list[str] = []
    for item in items:
        if item.fix_action and item.fix_action not in recommended_fixes:
            recommended_fixes.append(item.fix_action)

    if readiness_score >= 82 and is_steady:
        difficulty_badge = "Başlangıç Dostu"
    elif readiness_score >= 60:
        difficulty_badge = "Orta Seviye"
    else:
        difficulty_badge = "Zor / Hazırlık Gerekli"

    if any(it.status == "bad" for it in items) or readiness_score < 60:
        overall_status = "bad"
    elif any(it.status == "warn" for it in items):
        overall_status = "warn"
    else:
        overall_status = "ok"

    bad_titles = [it.title for it in items if it.status == "bad"]
    warn_titles = [it.title for it in items if it.status == "warn"]
    if overall_status == "ok":
        summary_tr = (
            f"DJ Hazırlık Skoru {readiness_score}/100 ({difficulty_badge}): "
            f"Parça {cam_str} tonunda ve {bpm_snapped:.2f} BPM hızında doğrudan sete girmeye hazır."
        )
    elif bad_titles:
        summary_tr = (
            f"DJ Hazırlık Skoru {readiness_score}/100 ({difficulty_badge}): "
            f"Özellikle {', '.join(bad_titles[:2])} konusunda kritik sorun tespit edildi; "
            "sahneye çıkmadan önce önerilen otomatik düzeltmeleri uygulayın."
        )
    else:
        summary_tr = (
            f"DJ Hazırlık Skoru {readiness_score}/100 ({difficulty_badge}): "
            f"Genel yapı çalınabilir durumda ancak {', '.join(warn_titles[:2])} "
            "noktalarına geçiş sırasında dikkat edin."
        )

    return FeedbackReport(
        readiness_score=readiness_score,
        difficulty_badge=difficulty_badge,
        overall_status=overall_status,
        summary_tr=summary_tr,
        compatible_camelot=compat_codes,
        recommended_fixes=recommended_fixes,
        items=items,
    )
