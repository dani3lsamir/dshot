<p align="center"><img src="assets/dshot-logo.png" width="128" alt="dshot logo"></p>

# dshot

Minimal screenshot, annotation and OCR tool for Windows 10/11 and Linux, in the spirit of Lightshot. Everything runs locally: no account, no uploads, no telemetry.

## Download

From the [latest release](../../releases/latest):

- **Windows:** `dshot.exe`, a single portable file (~26 MB, no installer).
- **Linux:** `dshot-linux.tar.gz`, see [Linux](#linux) below.

**Windows requirements:** Windows 10/11 x64 and the [Microsoft Windows Desktop Runtime](https://dotnet.microsoft.com/download/dotnet) 8 or newer (x64). dshot uses the newest one installed. If none is installed, Windows shows a download link on first start. .NET 8 and 9 reach end of support in November 2026, so the .NET 10 Desktop Runtime is recommended.

The exe is not code-signed, so SmartScreen may warn on first launch: choose **More info > Run anyway**.

## Features

- Region capture with **Print Screen**, **Ctrl+Alt+S**, a **left click on the tray icon**, or by opening `dshot.exe` again while it runs.
- Lightshot-style selection: everything outside the region is dimmed, with a live **W × H** size badge and eight handles to resize it; right-click clears the region (or closes the capture).
- Icon-only toolbar: rectangle, arrow, pen, text, color, undo, OCR, copy, save, close.
- Text typed directly over the screenshot in the current color (changing the color while typing recolors the text live).
- Copy the annotated image to the clipboard or save it as PNG.
- Offline OCR (English and Spanish) with Windows' built-in engine; the text goes straight to the clipboard.
- Tray icon that adapts to light and dark taskbars, optional start with Windows, single instance.

Out of scope by design: recording, GIFs, scrolling capture, uploads or share links, translation, history and other ShareX/PowerToys features.

## Usage

1. Start `dshot.exe`. It stays in the system tray.
2. Start a capture (see above) and drag over the area you want, on **any monitor**: every connected monitor is captured. A selection stays within one monitor.
3. Annotate with the toolbar (hover an icon for its name), then copy, save or OCR.

| Key | Action |
| --- | --- |
| **Ctrl+C** | Copy the region (with annotations) |
| **Ctrl+S** | Save as PNG |
| **Ctrl+Z** | Undo the last annotation |
| **Esc** | Finish the text being typed; press again to close |
| **Right-click** | Clear the region; with no region, close the capture |

With the **text** tool, click on the image and type. **Enter** adds a line; click elsewhere or press **Esc** to finish.

### Start with Windows

Keep `dshot.exe` in a fixed folder (for example `%LOCALAPPDATA%\dshot`), then right-click the tray icon and check **Start with Windows**. If you move the exe later, uncheck and check it again.

## Linux

<p><img src="linux/dshot/assets/dshot.png" width="64" alt="dshot icon"> <img src="linux/dshot/assets/dshot-light.png" width="64" alt="dshot icon for dark panels"></p>

**Linux Mint (Cinnamon) is supported:** use the same `dshot-linux.tar.gz`. The installer adds dshot to the Mint menu with its icon, shows it in the Cinnamon panel tray (with the light variant above, made for dark panels) and binds **Ctrl+Alt+S** (and, if you accept, Print Screen) right away. If you installed an earlier version, run `./install.sh` again to update the app and its icon.

Works on CachyOS/Arch and Linux Mint/Ubuntu (other distributions with Python 3, GTK 3 (PyGObject) and Tesseract should work too), on X11 and Wayland (KDE Plasma, Cinnamon, GNOME). The Linux app is drawn with GTK 3, which Mint already ships, so nothing large is downloaded.

```sh
tar xzf dshot-linux.tar.gz
cd dshot-linux
./install.sh
```

The installer (asks for your password to install packages):

- installs the GTK 3 Python bindings, the tray library (XApp on Cinnamon, AppIndicator on KDE/GNOME) and Tesseract with English and Spanish data via `pacman` or `apt` (on Mint only Tesseract's language data is usually new); it uses the distribution's own Python, with nothing downloaded through pip. If an older dshot left its Qt environment in `~/.local/share/dshot/venv` (about 100 MB), it offers to remove it;
- installs dshot for your user only: `~/.local/bin/dshot`, an app-menu entry and the icon;
- binds **Ctrl+Alt+S** to a capture, as on Windows, and optionally **Print Screen** too (replacing the desktop's screenshot key); it can also start dshot at login. On Cinnamon (Mint) the keys work immediately; on KDE Plasma (CachyOS) after you log out and back in. Elsewhere it prints the command to bind: `~/.local/bin/dshot --capture`.

For a capture-only setup, run `./install.sh --on-demand`. The launcher starts a capture and exits when it closes. Add `--no-deps` if the system GTK Python bindings are already installed. On Wayland, install `wl-clipboard` to keep copied images or text available after dshot closes.

Everything else works as on Windows: press Ctrl+Alt+S or left-click the tray icon to capture, same toolbar and shortcuts, and running `dshot` again while it runs starts a capture. On Wayland the screen is read through the desktop's screenshot portal, which may ask for permission the first time.

Uninstall with `~/.local/share/dshot/uninstall.sh`; it also removes the shortcuts and restores the desktop's own Print Screen binding.

## Troubleshooting

- **Windows, Print Screen opens another tool:** dshot catches Print Screen before Windows does (since v0.8.1), even while *Settings > Bluetooth & devices > Keyboard > Use the Print screen key to open screen capture* is on. If another tool still opens, close other screenshot apps (Lightshot, ShareX...) and restart dshot. Ctrl+Alt+S always works.
- **Windows, OCR says no language packs are installed:** add English and/or Spanish in *Settings > Time & language > Language & region*. Mixed-language text is recognized on a best-effort basis.
- **Linux, Print Screen still opens the desktop's screenshot tool:** on KDE, log out and back in after installing, or set it in *System Settings > Keyboard > Shortcuts* (add the command `~/.local/bin/dshot --capture` and remove Print from Spectacle). On Cinnamon, check *Keyboard > Shortcuts > Custom shortcuts*.
- **Linux Mint, Cinnamon on Wayland:** dshot draws its capture overlay through XWayland there (the capture still goes through the screenshot portal). To try native Wayland instead, start it with `GDK_BACKEND=wayland dshot`.
- **Linux, KDE Plasma / GNOME tray:** there the tray icon is an AppIndicator, which opens its menu on a left click; choose **Capture** (or middle-click the icon). On Cinnamon a left click captures directly.
- **Linux, no tray icon:** GNOME needs the "AppIndicator and KStatusNotifierItem Support" extension. Without a tray, run `dshot` (or press the bound key) to capture.

## Build from source

### Windows

Requires the [.NET 10 SDK](https://dotnet.microsoft.com/download/dotnet/10.0) on Windows.

```powershell
cmd /c build_windows.bat
```

The result is `release\dshot.exe`. The equivalent command is:

```powershell
dotnet publish .\src\dshot\dshot.csproj -c Release -r win-x64 --self-contained false -p:PublishSingleFile=true -p:DebugType=none -o .\release
```

### Linux

The Linux app is plain Python with GTK 3 in `linux/dshot` (no build step). Run it from the checkout with `cd linux && python3 -m dshot`, and the tests with:

```sh
cd linux && xvfb-run -a python3 -m unittest discover -s tests
```

### GitHub Actions

**Actions > Build dshot > Run workflow** builds the Windows exe, tests and packages the Linux app, and uploads both as artifacts. Enter a **release_tag** such as `v0.9.1` to also publish a release with both files. Pushing a `v*` tag does the same.

## Status

As of December 2026 (v0.10.0): the Windows build compiles on GitHub's Windows runners and is being tested by hand. The Linux app passes automated tests on every build (capture, copy, OCR in English and Spanish on X11, and the Wayland portal protocol) and has been installed on a real Linux Mint Cinnamon desktop, where capture with Print Screen and Ctrl+Alt+S works; it has not yet been tried on a real KDE desktop. The GTK rewrite of the Linux app (v0.10.0) passes the same tests plus end-to-end runs under Xvfb (capture, selection, copy, installer and uninstaller, HiDPI scale 2), and has been used on a real Linux Mint Cinnamon 6.6 Wayland desktop with two monitors, where each monitor is now read separately because that Cinnamon's screenshot portal returns only the first one. Known limits: every monitor is captured on both systems, but a selection stays within one monitor; multi-monitor capture on Windows compiles and is still to be confirmed by hand on a multi-monitor PC; on Linux, mixed per-monitor scaling on Wayland may be slightly off. Windows OCR can fail on protected content or without the language packs.

## Third-party code

dshot implements its features with public Windows APIs, and on Linux with GTK 3 and PyGObject (LGPL), pycairo (LGPL/MPL), XApp or AppIndicator (LGPL) and Tesseract (Apache-2.0), which are installed separately and not bundled. It contains no ShareX (GPL-3.0) or PowerToys (MIT) code.
