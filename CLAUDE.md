# FD-Manager — Proje Kuralları

## Build & Release
- Her kod değişikliği sonrasında `dist` derlemesi (PyInstaller, `FD-Manager.spec`) yapılmalıdır.
- Build çıktısı sürüm numarasıyla adlandırılır: `dist/FD-Manager-<sürüm>.exe` (ör. `FD-Manager-v1.2.1.exe`).
- Sürüm numarası `src/__init__.py` içindeki `__version__` ile aynı olmalıdır; her sürümde güncellenir.
- GitHub release asset'i bu sürümlü dosyadan yüklenir.
