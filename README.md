# Linux To Phone Sync (Phone Bridge & Linux Bridge)

A Linux desktop app (**Phone Bridge**) and Android companion app (**Linux Bridge**) for **bidirectional file sharing** and **real-time clipboard sync** between your Linux PC and your rooted Samsung phone (`ssh -p 2222 root@192.168.1.23`).

## Prerequisites

### Samsung Phone (Android)
- **Rooted Android device** (e.g., KernelSU / Magisk) — required for background `IClipboard` access (`su 2000` / `su <ime_uid>`) and root SSH access.
- **SSH Server on Port `2222`** (e.g., `vddropbear` / Dropbear Magisk/KernelSU module) with:
  - Passwordless SSH key authentication configured for `root@<phone-ip>`
  - `rsync`, `scp`, and `sftp-server` available on the phone
- **Same Wi-Fi / LAN** as your Linux PC (for SSH and Phone → PC HTTP uploads on port `8765`).

### Linux PC
- **Python 3** with **PyQt5** (`python3-pyqt5`)
- **OpenSSH client** (`ssh`, `scp`) and **`rsync`**
- **Clipboard tools**: `xclip` (used for background clipboard reading on GNOME Wayland/X11) and `wl-clipboard` (`wl-copy` on Wayland)
- **Optional**: `nautilus-python` & `libnotify-bin` (`notify-send`) for the GNOME Files right-click **Send to Samsung Phone (Bridge)** menu
- **To rebuild the Android APK / DEX** (precompiled binaries are already included): Java 11+ (`javac`) and Android SDK (`platforms/android-36`, `build-tools/36.0.0`)

## Features

- **PC ↔ Phone File & Folder Sharing**
  - Drag & drop files or folders into the app to send directly to `/sdcard/Download` (or any phone folder) using multiplexed `rsync` over SSH.
  - Built-in **Phone File Browser** to browse `/sdcard/Download`, `DCIM`, `Pictures`, `Documents`, `Movies`, create folders, delete files, and download files/folders back to `~/Downloads/SamsungBridge`.
  - Automatically triggers Android MediaStore scan after uploads so photos, videos, and files appear in Samsung Gallery and My Files right away.
- **Real-Time Bidirectional Clipboard Sync**
  - **PC → Phone**: Uses Wayland `wl-paste --watch` (with `xclip` fallback) and `ClipBridge` (`app_process64` via `IClipboard`) over a persistent SSH writer stream. If the phone screen is off/locked, `ClipBridge` queues the text and applies it automatically when the screen turns on.
  - **Phone → PC**: Watches Android clipboard changes using the active default IME UID (`com.samsung.android.honeyboard`) and syncs new copies immediately to the Linux clipboard via `wl-copy`, with hash/source deduplication to avoid echo loops.
- **System Tray & CLI**
  - Minimizes to the GNOME/Linux system tray for background clipboard sync.
  - Full CLI support for quick terminal transfers and scripting.

## Quick Start

### Launch the Desktop App
```bash
/home/amit/.gemini/antigravity/scratch/samsung-bridge/samsung-bridge
```
Or open **Samsung Bridge** from your Ubuntu application menu.

### CLI Shortcuts
```bash
# Check device connection, battery, and storage
./samsung-bridge --status

# Send files or folders to phone (/sdcard/Download by default)
./samsung-bridge --send ~/Pictures/photo.jpg ~/Documents/notes.pdf
./samsung-bridge --send ./my_folder --dest /sdcard/Documents

# Download files or folders from phone to ~/Downloads/SamsungBridge
./samsung-bridge --pull /sdcard/Download/AmitG.webp

# Manual clipboard push / pull
./samsung-bridge --clip-push
./samsung-bridge --clip-pull
```

## Project Layout

- `main.py` — GUI and CLI entry point
- `samsung_bridge/config.py` — Persistent config (`~/.config/samsung-bridge/config.json`)
- `samsung_bridge/ssh_client.py` — Multiplexed OpenSSH + `rsync` file transfer & remote browser
- `samsung_bridge/clipboard_sync.py` — Bidirectional Wayland/X11 ↔ Android clipboard sync engine
- `samsung_bridge/ui_main.py` — PyQt5 desktop UI and system tray
- `samsung_bridge/assets/clipbridge.dex` — Compiled Android DEX helper auto-deployed to `/data/local/tmp/clipbridge.dex`
- `android_helper/ClipBridge.java` — Source for `clipbridge.dex`
