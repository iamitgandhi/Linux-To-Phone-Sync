from __future__ import annotations

import json
import subprocess
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, Optional

from .config import BridgeConfig
from .ssh_client import human_size


def _unique_dest(dest_dir: Path, filename: str) -> Path:
    safe_name = Path(filename).name or "received_file"
    candidate = dest_dir / safe_name
    if not candidate.exists():
        return candidate
    stem = candidate.stem
    suffix = candidate.suffix
    idx = 1
    while True:
        alt = dest_dir / f"{stem} ({idx}){suffix}"
        if not alt.exists():
            return alt
        idx += 1


class FileReceiverServer:
    """Lightweight HTTP receiver for Phone -> PC Share Sheet / Quick Tile uploads."""

    def __init__(
        self,
        config: BridgeConfig,
        on_received: Optional[Callable[[str, int], None]] = None,
        on_log: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.config = config
        self.on_received = on_received
        self.on_log = on_log
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._server is not None:
            return
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                return

            def do_GET(self) -> None:
                if self.path == "/ping":
                    body = json.dumps({"ok": True, "app": "SamsungBridge"}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()

            def do_POST(self) -> None:
                if self.path != "/upload":
                    self.send_response(404)
                    self.end_headers()
                    return

                raw_name = self.headers.get("X-Filename", "received_file")
                filename = urllib.parse.unquote(raw_name)
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    length = 0

                dest_dir = Path(parent.config.pc_inbox)
                dest_dir.mkdir(parents=True, exist_ok=True)
                dest_path = _unique_dest(dest_dir, filename)

                received = 0
                try:
                    with open(dest_path, "wb") as f:
                        remaining = length
                        while remaining > 0:
                            chunk = self.rfile.read(min(65536, remaining))
                            if not chunk:
                                break
                            f.write(chunk)
                            received += len(chunk)
                            remaining -= len(chunk)
                except Exception as exc:
                    if parent.on_log:
                        parent.on_log(f"Phone -> PC receive error: {exc}")
                    self.send_response(500)
                    self.end_headers()
                    return

                if parent.on_log:
                    parent.on_log(f"Received from phone: {dest_path.name} ({human_size(received)}) -> {dest_dir}")
                if parent.on_received:
                    parent.on_received(str(dest_path), received)
                try:
                    subprocess.Popen(
                        ["notify-send", "Samsung Bridge", f"Received from phone: {dest_path.name} ({human_size(received)})"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                except Exception:
                    pass

                resp = json.dumps({"ok": True, "saved": str(dest_path), "size": received}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)

        try:
            self._server = ThreadingHTTPServer(("0.0.0.0", self.config.receiver_port), Handler)
            self._thread = threading.Thread(target=self._server.serve_forever, name="PhoneReceiver", daemon=True)
            self._thread.start()
            if self.on_log:
                self.on_log(f"Phone -> PC receiver listening on port {self.config.receiver_port}")
        except Exception as exc:
            if self.on_log:
                self.on_log(f"Failed to start Phone -> PC receiver on port {self.config.receiver_port}: {exc}")

    def stop(self) -> None:
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None
            self._thread = None
