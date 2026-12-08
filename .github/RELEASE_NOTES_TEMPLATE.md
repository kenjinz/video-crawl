## Video Auto-Downloader

A general-purpose desktop video downloader (Windows). See the
[Legal / Responsible use](https://github.com/kenjinz/video-crawl#legal--responsible-use)
section — you are responsible for respecting each site's terms of service and
copyright. Provided as-is, no warranty (GPLv3).

### Download & run

1. Download **`VideoAutoDownloader-<version>.zip`** below and **unzip it**
   (right-click → Extract All). Keep the whole folder together.
2. Run **`VideoAutoDownloader.exe`** from inside the unzipped folder.

### First launch (one-time setup)

On first run the app downloads its **browser component (~150 MB)** and shows a
short setup window. **ffmpeg is already included** — no separate install.
This needs an internet connection once; later launches start straight away.

### "Windows protected your PC" (SmartScreen)

This build is **open-source and unsigned**, so Windows SmartScreen may warn about
an "unknown publisher". This is expected. To run it:

> Click **More info** → **Run anyway**.

### Verify your download (optional)

A `VideoAutoDownloader-<version>.zip.sha256` file is attached. To check it in
PowerShell:

```powershell
Get-FileHash .\VideoAutoDownloader-<version>.zip -Algorithm SHA256
```

Compare the printed hash with the contents of the `.sha256` file.

### Source code (GPLv3)

This application is free software under **GPLv3**; the license text ships
inside the app folder (`_internal\LICENSE`). This build was produced from the
source at the Git tag **v&lt;version&gt;** of
[kenjinz/video-crawl](https://github.com/kenjinz/video-crawl) — check out that
tag and run `.\build.ps1` with the repository's `requirements.txt` to rebuild
the same bundle yourself.

---
