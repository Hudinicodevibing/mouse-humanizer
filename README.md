# MouseHumanizer v1.0 — Windows 11 Fluent Mouse Automation

![Platform](https://img.shields.io/badge/Platform-Windows%2011%20(x64)-0078D4?logo=windows11)
![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![UI](https://img.shields.io/badge/UI-Windows%2011%20Fluent%20Dark-60CDFF)
![Offline](https://img.shields.io/badge/Network-100%25%20Offline-4CC38A)
![License](https://img.shields.io/badge/License-MIT-lightgrey)

A lightweight, **100% offline** Windows 11 desktop application for recording, humanizing (dynamic Bezier curves, biomechanical velocity profiles, target jitter & micro-overshoot), and looping mouse movements and clicks. Styled to match **Windows 11 Fluent Design** with native DWM rounded corners and a collapsible **260×60 px Mini-HUD** floating pill.

> 📥 **Ready-to-use Windows 11 Installer (`MouseHumanizer_Setup_v1.0.exe`)** and the **5-page Visual & Technical Manual (`instrukcja.pdf`, PL)** are available in **[GitHub Releases](../../releases/latest)**.

---

## Key Features

- **Per-Monitor DPI Aware Recording (`1:1` Accuracy):** Enforces `SetProcessDpiAwareness(2)` and virtual desktop bounds (`SM_XVIRTUALSCREEN`) so recorded physical pixels match playback across 125%–200% scaling and multi-monitor setups (including negative coordinates).
- **Dynamic Per-Loop Humanization Engine:**
  - **Cubic & Quadratic Bezier Interpolation:** Simplifies dense input streams via *Ramer-Douglas-Peucker (RDP)* and generates unique organic arcs on every loop iteration.
  - **Convex-Hull Screen Clamping:** Clamps control points prior to polynomial evaluation so curves mathematically never leave screen boundaries.
  - **Biomechanical Velocity (*Minimum-Jerk*):** Models natural human wrist acceleration and homing deceleration ($10t^3 - 15t^4 + 6t^5$) with configurable `0–40%` timing variance.
  - **Stationary-Safe Disk Jitter (`0–20 px`):** Offsets target coordinates uniformly inside a pixel radius while locking stationary `press`/`release` pairs together to prevent accidental drags.
  - **Natural Micro-Overshoot:** Optional human overshoot (`~4–13 px`) followed by a rapid quadratic micro-correction before clicking.
- **Windows 11 Fluent UI & Collapsible Mini-HUD:**
  - Deep dark theme (`#202020` base, `#2B2B2B` elevated cards, `#60CDFF` Fluent accent) with hardware-composited rounded corners via `dwmapi.dll`.
  - **Live Path Preview Canvas (`360×120 px`):** Overlays a live simulated blue Bezier trajectory over the raw grey recorded path whenever sliders are adjusted.
  - **Mini-HUD Mode (`260×60 px`):** Collapses into an unobtrusive Always-on-Top floating pill showing `[Record]`, `[Play/Pause]`, and `[Timer/Loop]`.
- **Dual Emergency Fail-Safe & Global Hotkeys:**
  - `F9` — Start / Stop Recording (automatically filters out clicks on the app's own window)
  - `F10` — Start / Pause / Resume Playback (pausing freezes active countdown timers)
  - `ESC` *or flicking cursor to top-left corner `(0, 0)`* — Instantaneous Hard Stop (`< 1 ms`) with guaranteed release of any held mouse buttons in a `finally` block.

---

## System Architecture & Security By Design

```mermaid
flowchart LR
    UI["main.py<br/>Fluent UI & Live Canvas<br/>(Tk Main Thread)"] <-->|"queue.Queue (40ms)"| BG["recorder.py & player.py<br/>Daemon Worker Threads<br/>(Zero UI Blocking)"]
    BG --> HUM["humanizer.py<br/>RDP + Bezier + Minimum-Jerk"]
    BG --> WIN["Win32 ctypes ABI (x64)<br/>SetCursorPos & SendInput"]
    BG --> DATA["%LOCALAPPDATA%\\MouseHumanizer\\macros<br/>(UAC-Safe JSON Profiles)"]
```

### Why `--onedir` + Inno Setup instead of `--onefile`?
1. **No `%TEMP%` Unpacking or Antivirus False Positives:** Self-extracting `PyInstaller --onefile` binaries unpack Python and `.dll` files into `%TEMP%\_MEIxxxxx` on every launch, causing slow cold starts and heuristic AV flags. **MouseHumanizer** compiles cleanly via `--onedir --noconsole` and packages into a native **Inno Setup 6 (`LZMA2/ultra64`)** installer.
2. **Zero `Program Files` UAC Permission Errors:** Application binaries stay read-only in `{autopf}\MouseHumanizer` (`PrivilegesRequired=lowest` — installs cleanly per-user without mandatory Administrator prompts), while user macro profiles are stored in `%LOCALAPPDATA%\MouseHumanizer\macros\*.json`.
3. **100% Offline Execution:** Contains zero networking modules, telemetry, or external HTTP calls.

---

## Project Structure

| File | Responsibility |
| :--- | :--- |
| `main.py` | Windows 11 Fluent Dark GUI, `dwmapi` chrome, Live Path Preview canvas, Mini-HUD toggle & thread-safe queue loop |
| `humanizer.py` | Ramer-Douglas-Peucker simplification, Bezier curve generator, convex-hull screen bounds clamping, minimum-jerk easing |
| `recorder.py` | DPI-aware `pynput` mouse listener, self-window click filter, `%LOCALAPPDATA%` JSON profile serialization |
| `player.py` | 64-bit Win32 `ctypes` `SendInput` controller, loop/countdown timer modes, `F9`/`F10`/`ESC` hotkeys & `(0,0)` fail-safe |
| `installer.iss` | Inno Setup 6 installer configuration (`MouseHumanizer_Setup_v1.0.exe`, Windows 11 *Installed Apps* uninstaller) |
| `build_exe.bat` | One-click automated `PyInstaller` + `Inno Setup` build pipeline |
| `README_BUILD.md` | Detailed step-by-step Windows 11 compilation instructions |

---

## Running From Source

```powershell
# 1. Clone repository
git clone https://github.com/damianchudoba93-coder/mouse-humanizer.git
cd mouse-humanizer

# 2. Create virtual environment & install pinned dependencies
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 3. Launch application
python main.py
```

To build the standalone `.exe` and compile `dist\MouseHumanizer_Setup_v1.0.exe`, run `.\build_exe.bat` (see [README_BUILD.md](README_BUILD.md) for full details).

---

## License

Released under the [MIT License](LICENSE).
