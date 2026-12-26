# CueKey DJ Inspector — DJ Parça & Loop Denetleyici

> [`Supercarlillos/cuekey`](https://github.com/Supercarlillos/cuekey) projesi temel alınarak **Windows / macOS / Linux** üzerinde yerel çalışan, özellikle **Flow / AI üretimi parçalar** ve **DJ eğitimi loop'ları** için geliştirilmiş kapsamlı bir **BPM, Tempo Drift, Loop Bar, Ton/Camelot, LUFS, Ses Kalitesi ve Türkçe DJ Koçluk** yazılımıdır.

---

## Neleri Kontrol Eder ve Geri Bildirim Verir?

1. **Hassas (Küsuratlı) BPM & `÷2` / `×2` / Tap Tempo:** Etikette `124` yazsa bile gerçek `123.72 BPM` değerini bulur; arayüzden `÷2`, `×2` veya **Tap Tempo** ile anında düzeltmenize izin verir.
2. **Tempo Sabitliği (Tempo Drift):** AI müzik modellerinde sık görülen parça içi tempo kaymalarını (ör. giriş 121.8 → orta 124.3 BPM) pencereli analizle yakalar.
3. **İlk Vuruş (Cue 1) & Baş/Son Sessizlik:** MP3 veya AI çıktılarının başındaki milisaniyelik boşlukları ve ilk kick zamanını tespit eder.
4. **Ton (Key), Camelot Çarkı & Güven Skoru:** Standart (`Am`), Camelot (`8A`) ve Open Key (`1m`) gösterimi, uyumlu 4 geçiş tonu ve düşük güvende 2. aday ton uyarısı.
5. **Loop Bar Uzunluğu & Sıfır Geçiş (Zero-Crossing):** Loop'ların tam `1, 2, 4, 8, 16, 32` bar olup olmadığını (ms sapmasıyla) ve döngü birleşim noktasında çıt/tık (click) riski bulunup bulunmadığını denetler.
6. **Cümleleme (Intro / Outro Bar) & Vokal Çakışma Riski:** İlk/son 8–16 bar'ın davul dostu olup olmadığını ve orta frekans vokal/melodi yoğunluğunu ölçer.
7. **Ses Yüksekliği (LUFS), Önerilen Deck Trim/Gain & Clipping:** `-9.0 LUFS` kulüp referansına göre deck üzerinde kaç dB Gain ayarı yapmanız gerektiğini ve dijital clipping noktalarını raporlar.
8. **Format, CBR vs VBR & Sahte Kalite (Spectral Cutoff):** Sanal deck'lerde beatgrid kaymasına yol açan **VBR MP3** dosyalarını ve ~16 kHz'de kesilen sahte 320 kbps / WAV dönüşümlerini yakalar.
9. **Tek Tık Hazırlık (Orijinal Dosyayı Bozmaz):**
   - `✂ Sessizliği Kırp` (`Prepared_DJ_Files/` altına mikro-fade ile temiz WAV üretir)
   - `🔁 Tam Bar Loop Kes` (Loop'u tam bar süresine ve sıfır geçişe oturtur)
   - `💿 320 CBR MP3` / `🎚 44.1kHz WAV` (VBR ve uyumsuz sample rate sorunlarını giderir)

---

## Windows'ta Kurulum ve Kaldırma

### Seçenek A — Otomatik `Setup.exe` Sihirbazı (Önerilen)
GitHub Actions üzerindeki **`Build Windows Installer`** iş akışı (`windows-installer.yml`) veya `v*` sürüm etiketleri **`CueKeyDJInspector-Setup-0.10.0.exe`** dosyasını otomatik derler:
- **Kurulum klasörü seçimi** (varsayılan: `%LOCALAPPDATA%\Programs\CueKey DJ Inspector`, yönetici izni gerektirmez).
- **Python 3.11+ ve FFmpeg kontrolü** — eksikse `winget` ile otomatik kurulum seçeneği sunar.
- **Masaüstü & Başlat Menüsü kısayolları** ve **Windows "Program Ekle veya Kaldır"** listesine kayıtlı **Uninstaller** içerir (kaldırırken analiz önbelleğini silmeyi de sorar).

### Seçenek B — PowerShell Kurulum Sihirbazı (`install_windows.ps1`)
Depoyu indirip klasör içinde şu komutu çalıştırmanız yeterlidir:
```powershell
git clone https://github.com/hazarsy/cuekey-dj-inspector.git
cd cuekey-dj-inspector
powershell -ExecutionPolicy Bypass -File .\install_windows.ps1
```
Klasör seçme penceresi açılır; Python ve FFmpeg kontrol edilip eksikse `winget` ile kurulum önerilir (veya indirme sayfası açılır), `.venv` kurulur, kısayollar oluşturulur ve **Program Ekle veya Kaldır** listesine kaldırıcı (`uninstall_windows.ps1`) eklenir.

### Seçenek C — Taşınabilir Hızlı Başlatma (`start_windows.bat`)
Kurulum sihirbazı istemiyorsanız doğrudan **`start_windows.bat`** dosyasına çift tıklayabilirsiniz; ilk çalıştırmada `.venv` ortamını otomatik kurar ve tarayıcınızda **`http://127.0.0.1:8765`** adresini açar.

> **İpucu (Büyük Klasörler İçin):** Tarayıcıya sürükle-bırak yapabileceğiniz gibi, üst bardaki **`📁 Yerel Yol Ekle`** düğmesine tıklayıp `C:\Users\Adiniz\Music\Loops` yolunu yapıştırarak dosyaları hiç kopyalamadan doğrudan yerinde analiz edebilirsiniz.

---

## Komut Satırı (CLI) Kullanımı

```powershell
# Yerel web arayüzünü başlat
cuekey-web

# Klasörü analiz et ve Türkçe DJ koçluk kartlarını terminalde gör
cuekey analyze "C:\Music\DJ_Loops" --mode loop --coach

# JSON çıktısı al
cuekey analyze "C:\Music\AI_Tracks" --json > analiz.json

# Tek tık düzeltmeyi terminalden uygula (trim_silence | trim_loop_bars | convert_cbr | convert_wav)
cuekey fix "C:\Music\AI_Tracks\parca.mp3" convert_cbr
```

---

## Testleri Çalıştırma

```bash
pytest
```

## Lisans

Üst proje (`Supercarlillos/cuekey`) ile aynı şekilde **PolyForm Noncommercial License 1.0.0** altındadır — kişisel kullanım, hobi ve DJ eğitimi için tamamen ücretsiz ve açıktır; ticari amaçla kullanılamaz.
