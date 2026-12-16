# MouseHumanizer v1.0 — Windows 11 Build & Installer Guide

This guide covers building the standalone `MouseHumanizer.exe` application bundle via **PyInstaller** and compiling the distributable **`MouseHumanizer_Setup_v1.0.exe`** Windows 11 installer via **Inno Setup 6**.

---

## 1. Prerequisites

1. **Windows 11 (x64)**
2. **Python 3.11+** (`python --version`)
3. **Inno Setup 6** (for compiling `.iss` into `MouseHumanizer_Setup_v1.0.exe`):
   - Download from [jrsoftware.org/isdl.php](https://jrsoftware.org/isdl.php) or install via Winget:
     ```powershell
     winget install --id JRSoftware.InnoSetup -e
     ```

---

## 2. Environment Setup

Open **PowerShell** in the project root directory and create an isolated virtual environment:

```powershell
# 1. Create and activate virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install pinned dependencies
pip install -r requirements.txt

# 3. Verify run from source
python main.py
```

---

## 3. Step-by-Step Build (`MouseHumanizer.exe` Bundle)

We use PyInstaller in `--onedir` mode (`--noconsole`) to avoid false-positive Windows Defender / SmartScreen flags common with self-extracting `--onefile` executables, and to ensure instant startup speed.

### Option A: Automated One-Click Build Script (Recommended)
Run `build_exe.bat` from PowerShell or Command Prompt:

```powershell
.\build_exe.bat
```

> **Note:** If **Inno Setup 6 (`ISCC.exe`)** is already installed on your machine, `build_exe.bat` will automatically run both PyInstaller **and** Inno Setup in sequence, producing `dist\MouseHumanizer_Setup_v1.0.exe` in a single step!

### Option B: Manual PyInstaller Command
```powershell
.\.venv\Scripts\python.exe -m PyInstaller `
    --noconsole `
    --onedir `
    --clean `
    --noconfirm `
    --name "MouseHumanizer" `
    --icon="assets/app_icon.ico" `
    --add-data "assets;assets" `
    --collect-all customtkinter `
    --hidden-import pynput.keyboard._win32 `
    --hidden-import pynput.mouse._win32 `
    main.py
```

Verify the standalone executable output:
- Executable: `dist\MouseHumanizer\MouseHumanizer.exe`
- Bundled Runtime & Assets: `dist\MouseHumanizer\_internal\`

---

## 4. Compile Windows 11 Installer (`MouseHumanizer_Setup_v1.0.exe`)

Once `dist\MouseHumanizer\MouseHumanizer.exe` exists, compile `installer.iss` with **Inno Setup 6**:

### Option A: Command-Line Compilation (`ISCC.exe`)
```powershell
& "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" .\installer.iss
```
*(If Inno Setup was installed for your user account only, run `& "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe" .\installer.iss` instead.)*

### Option B: Inno Setup GUI
1. Open **Inno Setup Compiler**.
2. Select **File → Open** and choose `installer.iss`.
3. Press **Ctrl + F9** (**Build → Compile**).

### Output Artifact
- **Distributable Installer:** `dist\MouseHumanizer_Setup_v1.0.exe`

---

## 5. Runtime Storage & Hotkeys Reference

- **Macro JSON Storage:** `%LOCALAPPDATA%\MouseHumanizer\macros\*.json` *(zero UAC permission issues even if installed under `Program Files`)*.
- **Global Hotkeys:**
  - `F9` — Start / Stop Recording
  - `F10` — Start / Pause / Resume Playback
  - `ESC` *(or flicking cursor to top-left corner `0, 0`)* — Emergency Hard Stop
