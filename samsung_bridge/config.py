from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass
class BridgeConfig:
    host: str = "192.168.1.23"
    port: int = 2222
    user: str = "root"
    phone_inbox: str = "/sdcard/Download"
    pc_inbox: str = str(Path.home() / "Downloads" / "SamsungBridge")
    auto_sync_clipboard: bool = True
    media_scan_after_upload: bool = True
    auto_connect: bool = True
    start_minimized: bool = False
    receiver_port: int = 8765

    @classmethod
    def config_path(cls) -> Path:
        return Path.home() / ".config" / "samsung-bridge" / "config.json"

    @classmethod
    def load(cls) -> "BridgeConfig":
        path = cls.config_path()
        if not path.exists():
            cfg = cls()
            cfg.save()
            return cfg
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            defaults = asdict(cls())
            defaults.update({k: v for k, v in data.items() if k in defaults})
            return cls(**defaults)
        except Exception:
            return cls()

    def save(self) -> None:
        path = self.config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
