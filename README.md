# 📥 Free Download Manager (FDM)

**Ücretsiz, açık kaynaklı, IDM benzeri indirme hızlandırıcı ve video yakalayıcı.**

YouTube başta olmak üzere 1000+ siteden video indirme desteği ile birlikte, çoklu segmentli paralel indirme motoru.

---

## ✨ Özellikler

### 🚀 İndirme Motoru
- **Çoklu segmentli paralel indirme** (8-32 segment, IDM gibi)
- HTTP Range request ile dosya bölümleme
- Durdurma / devam ettirme desteği
- Otomatik yeniden deneme (exponential backoff)
- Hız sınırlama
- Proxy desteği (HTTP/SOCKS5)
- SSL/TLS ile HTTPS desteği
- Büyük dosya desteği (streaming merge)

### 🎬 Video İndirme
- **YouTube**, Vimeo, Dailymotion, Facebook, Instagram, Twitter/X, TikTok ve 1000+ site
- Kalite seçimi (144p - 8K, sadece ses)
- Video + ses birleştirme (FFmpeg)
- Altyazı indirme (.srt, .vtt)
- Küçük resim (thumbnail) indirme
- Playlist toplu indirme
- Metadata gömme

### 🌐 Tarayıcı Entegrasyonu
- Chrome / Edge uzantısı (Manifest V3)
- Firefox uzantısı
- Native Messaging protokolü
- Sağ-tık menüsü: "FDM ile İndir"
- Video tespit ve indirme butonu
- Pano (clipboard) izleme

### 🖥️ Modern Arayüz
- Dark/Light tema
- İndirme listesi (ilerleme, hız, ETA)
- Segment görselleştirme (IDM tarzı)
- Sistem tepsisi desteği
- Sürükle-bırak URL desteği
- Kategori yönetimi

---

## 📦 Kurulum

### Gereksinimler
- Python 3.10+
- FFmpeg (video birleştirme için)

### Hızlı Kurulum

```bash
# Bağımlılıkları kur
pip install -r requirements.txt

# Uygulamayı başlat
python main.py

# Tarayıcı entegrasyonunu kur
python main.py --install
```

### Komut Satırı Kullanımı

```bash
# Dosya indir
python main.py --url "https://example.com/file.zip"

# Video indir
python main.py --video "https://youtube.com/watch?v=xxxxx"

# Video indir (kalite belirle)
python main.py --video "https://youtube.com/watch?v=xxxxx" -q 1080p

# Çıkış dizini belirle
python main.py --url "https://example.com/file.zip" -o ~/Downloads

# Segment sayısı belirle
python main.py --url "https://example.com/file.zip" -s 32

# Arka plan servisi olarak çalıştır
python main.py --daemon
```

---

## 🏗️ Mimari

```
FreeDownloadManager/
├── main.py                      # Ana giriş noktası
├── requirements.txt             # Python bağımlılıkları
├── config/
│   └── settings.json            # Yapılandırma dosyası
├── src/
│   ├── core/                    # İndirme motoru çekirdeği
│   │   ├── download_engine.py   # Çoklu segmentli indirme motoru
│   │   ├── download_queue.py    # İndirme kuyruğu yöneticisi
│   │   ├── file_merger.py       # Segment birleştirici
│   │   └── speed_monitor.py     # Hız izleme
│   ├── network/                 # Ağ katmanı
│   │   ├── traffic_monitor.py   # Trafik izleme
│   │   ├── http_client.py       # Async HTTP istemci
│   │   └── url_resolver.py      # URL çözümleme
│   ├── video/                   # Video yakalama motoru
│   │   ├── video_detector.py    # Video tespit (yt-dlp)
│   │   ├── video_downloader.py  # Video indirme
│   │   ├── supported_sites.py   # Desteklenen siteler
│   │   └── ffmpeg_wrapper.py    # FFmpeg sarmalayıcı
│   ├── browser_extension/       # Tarayıcı entegrasyonu
│   │   ├── native_host.py       # Native Messaging Host
│   │   └── host_installer.py    # Tarayıcı kurulumu
│   ├── ui/                      # Kullanıcı arayüzü
│   │   ├── main_window.py       # Ana pencere
│   │   ├── add_download_dialog.py
│   │   ├── video_download_dialog.py
│   │   ├── settings_dialog.py
│   │   └── progress_widget.py   # Segment ilerleme çubuğu
│   └── utils/                   # Yardımcı araçlar
│       ├── config.py            # Yapılandırma yöneticisi
│       ├── helpers.py           # Yardımcı fonksiyonlar
│       └── logger.py            # Loglama
├── extensions/
│   ├── chrome/                  # Chrome uzantısı (MV3)
│   │   ├── manifest.json
│   │   ├── background.js
│   │   ├── content.js
│   │   ├── popup.html
│   │   └── popup.js
│   └── firefox/                 # Firefox uzantısı
│       └── manifest.json
├── assets/                      # Simgeler ve görseller
└── downloads/                   # Varsayılan indirme dizini
```

---

## 🔧 IDM ile Karşılaştırma

| Özellik | IDM | FDM (Bu Proje) |
|---|---|---|
| Fiyat | Ücretli ($24.95) | **Ücretsiz (GPLv3)** |
| Çoklu segment | ✅ 8-32 | ✅ 8-32 |
| Durdur/devam | ✅ | ✅ |
| Tarayıcı entegrasyonu | ✅ | ✅ |
| Video indirme | ⚠️ Sınırlı | ✅ **1000+ site** |
| YouTube desteği | ❌ Yok | ✅ **Tam destek** |
| Kernel sürücüsü | ✅ WFP/TDI | ❌ Gerekmiyor |
| Platform | Sadece Windows | Windows (macOS/Linux planlanıyor) |
| Açık kaynak | ❌ | ✅ |

---

## 📄 Lisans

Bu proje **GNU General Public License v3.0** altında lisanslanmıştır.

---

## 🙏 Teşekkürler

- [yt-dlp](https://github.com/yt-dlp/yt-dlp) - Video çıkarma motoru
- [aiohttp](https://github.com/aio-libs/aiohttp) - Async HTTP istemci
- [customtkinter](https://github.com/TomSchimansky/CustomTkinter) - Modern GUI
- [FFmpeg](https://ffmpeg.org/) - Medya işleme
