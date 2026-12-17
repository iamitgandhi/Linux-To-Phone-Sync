#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from samsung_bridge.clipboard_sync import ClipboardSyncEngine
from samsung_bridge.config import BridgeConfig
from samsung_bridge.ssh_client import SSHBridgeClient


def main() -> int:
    parser = argparse.ArgumentParser(description="Samsung Bridge — PC <-> Samsung Phone File & Clipboard Sync")
    parser.add_argument("--minimized", action="store_true", help="Start minimized in system tray")
    parser.add_argument("--host", help="Override SSH host")
    parser.add_argument("--port", type=int, help="Override SSH port")
    parser.add_argument("--user", help="Override SSH user")
    parser.add_argument("--send", nargs="+", metavar="PATH", help="CLI: send local files/folders to phone")
    parser.add_argument("--pull", nargs="+", metavar="REMOTE", help="CLI: download remote phone files/folders to PC")
    parser.add_argument("--dest", help="CLI: override destination folder for --send or --pull")
    parser.add_argument("--clip-push", action="store_true", help="CLI: push current PC clipboard text to phone")
    parser.add_argument("--clip-pull", action="store_true", help="CLI: pull phone clipboard text to PC")
    parser.add_argument("--status", action="store_true", help="CLI: check phone connection and device info")
    args = parser.parse_args()

    cfg = BridgeConfig.load()
    if args.host:
        cfg.host = args.host
    if args.port:
        cfg.port = args.port
    if args.user:
        cfg.user = args.user

    ssh = SSHBridgeClient(cfg)

    if args.status:
        info = ssh.check_connection()
        if not info.connected:
            print(f"OFFLINE: {info.error}", file=sys.stderr)
            return 1
        print(f"Connected: {info.model} (Android {info.android_version}, SDK {info.sdk})")
        if info.battery_level is not None:
            print(f"Battery: {info.battery_level}% {'(Charging)' if info.battery_charging else ''}")
        if info.storage_summary:
            print(f"Storage: {info.storage_summary}")
        print(f"Default IME: {info.ime_pkg} (uid {info.ime_uid})")
        return 0

    if args.send:
        dest = args.dest or cfg.phone_inbox
        uploaded = ssh.send_to_phone(
            args.send,
            dest,
            progress_cb=lambda pct, spd: print(f"\rUploading: {pct}% ({spd})", end="", flush=True),
            media_scan=cfg.media_scan_after_upload,
        )
        print()
        for p in uploaded:
            print(f"Sent -> {p}")
        return 0

    if args.pull:
        dest = args.dest or cfg.pc_inbox
        downloaded = ssh.download_from_phone(
            args.pull,
            dest,
            progress_cb=lambda pct, spd: print(f"\rDownloading: {pct}% ({spd})", end="", flush=True),
        )
        print()
        for p in downloaded:
            print(f"Saved -> {p}")
        return 0

    if args.clip_push or args.clip_pull:
        info = ssh.check_connection()
        if not info.connected:
            print(f"OFFLINE: {info.error}", file=sys.stderr)
            return 1
        engine = ClipboardSyncEngine(ssh)
        engine._ime_pkg = info.ime_pkg
        engine._ime_uid = info.ime_uid
        if args.clip_push:
            txt = engine.pc.read_text()
            if not txt:
                print("PC clipboard is empty or non-text", file=sys.stderr)
                return 1
            res = engine.push_to_phone(txt)
            engine.stop()
            print(f"Pushed {len(txt)} chars to phone ({res})")
            return 0
        if args.clip_pull:
            txt = engine.pull_from_phone_now()
            engine.stop()
            if not txt:
                print("Phone clipboard is empty or screen is locked", file=sys.stderr)
                return 1
            print(txt)
            return 0

    # Single-instance lock for GUI
    import fcntl
    lock_dir = Path.home() / ".cache" / "samsung-bridge"
    lock_dir.mkdir(parents=True, exist_ok=True)
    lock_file = open(lock_dir / "app.lock", "w")
    try:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("Phone Bridge is already running.", file=sys.stderr)
        return 0

    # Launch GUI
    from samsung_bridge.ui_main import launch_gui

    return launch_gui(cfg, start_minimized=(args.minimized or cfg.start_minimized))


if __name__ == "__main__":
    raise SystemExit(main())
