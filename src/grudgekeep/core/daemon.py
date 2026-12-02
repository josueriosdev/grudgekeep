from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

ENV_DIR = "GRUDGEKEEP_MEDVERIFY_DIR"
QUARTERS = ("2026q3", "2026q4")
STARTUP_SECONDS = 30.0
LISTENING = re.compile(r"listening on tcp:127\.0\.0\.1:(\d+)")
PUBLIC_KEY = re.compile(r"public key ([0-9a-f]{64})")


class DaemonError(RuntimeError):
    pass


def locate_medverify(start: Path | None = None) -> Path | None:
    env = os.environ.get(ENV_DIR)
    if env:
        return Path(env).expanduser().resolve()
    base = (start or Path.cwd()).resolve()
    for directory in (base, *base.parents):
        candidate = directory / "medverify-fhir"
        if (candidate / "Cargo.toml").is_file():
            return candidate
    return None


@dataclass(frozen=True)
class MedverifyBuild:
    root: Path

    @property
    def daemon(self) -> Path:
        return self.root / "target" / "release" / "medverify-daemon"

    @property
    def cli(self) -> Path:
        return self.root / ".venv" / "bin" / "medverify"

    @property
    def icd10_set(self) -> Path:
        return self.root / ".cache" / "eval" / "layer1" / "icd10cm-FY2027.bin"

    def index_dir(self, quarter: str) -> Path:
        return self.root / ".cache" / "eval" / "layer1" / quarter

    def missing(self, *quarters: str) -> list[Path]:
        needed = [self.daemon, self.cli, self.icd10_set]
        for quarter in quarters:
            needed += [
                self.index_dir(quarter) / "ncci_ptp.bin",
                self.index_dir(quarter) / "ncci_mue.bin",
            ]
        return [p for p in needed if not p.exists()]


class Daemon:
    def __init__(
        self,
        build: MedverifyBuild,
        work_dir: Path,
        quarter: str = "2026q3",
        level: str = "L2",
    ) -> None:
        self.build = build
        self.quarter = quarter
        self.level = level
        self.work_dir = Path(work_dir).resolve()
        self.audit_dir = self.work_dir / "audit"
        self.token = secrets.token_hex(24)
        self.public_key: str | None = None
        self.port: int | None = None
        self._seed = secrets.token_hex(32)
        self._process: subprocess.Popen[bytes] | None = None
        self._log = self.work_dir / "daemon.log"

    @property
    def base_url(self) -> str:
        if self.port is None:
            raise DaemonError("daemon is not running")
        return f"http://127.0.0.1:{self.port}"

    @property
    def public_key_path(self) -> Path:
        return self.work_dir / "public.key"

    def _write_config(self) -> Path:
        missing = self.build.missing(self.quarter)
        if missing:
            raise DaemonError("missing build files: " + ", ".join(str(p) for p in missing))
        token_sha = hashlib.sha256(self.token.encode()).hexdigest()
        config = self.work_dir / "daemon.toml"
        lines = {
            "listen": "tcp:127.0.0.1:0",
            "signing_key": "stdin",
            "quarter": self.quarter,
            "runner_token_sha256": token_sha,
            "index_dir": str(self.build.index_dir(self.quarter)),
            "icd10_set": str(self.build.icd10_set),
            "audit_dir": str(self.audit_dir),
            "diagnostic_level": self.level,
        }
        config.write_text("".join(f"{k} = {json.dumps(v)}\n" for k, v in lines.items()))
        config.chmod(0o600)
        return config

    def start(self) -> Daemon:
        if self._process is not None:
            raise DaemonError("daemon already started")
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.work_dir.chmod(0o700)
        config = self._write_config()
        with self._log.open("wb") as log:
            self._process = subprocess.Popen(
                [str(self.build.daemon), "--config", str(config)],
                stdin=subprocess.PIPE,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        assert self._process.stdin is not None
        self._process.stdin.write((self._seed + "\n").encode())
        self._process.stdin.close()
        self._wait_listening()
        return self

    def _wait_listening(self) -> None:
        assert self._process is not None
        deadline = time.monotonic() + STARTUP_SECONDS
        while time.monotonic() < deadline:
            text = self._log.read_text(errors="replace")
            port = LISTENING.search(text)
            key = PUBLIC_KEY.search(text)
            if port and key:
                self.port = int(port.group(1))
                self.public_key = key.group(1)
                self.public_key_path.write_text(self.public_key + "\n")
                self.public_key_path.chmod(0o600)
                return
            if self._process.poll() is not None:
                self._process = None
                raise DaemonError(f"daemon exited at startup: {text.strip()[-400:]}")
            time.sleep(0.05)
        self.stop()
        raise DaemonError("daemon did not start in time")

    def stop(self) -> None:
        process, self._process = self._process, None
        self.port = None
        if process is None:
            return
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

    def __enter__(self) -> Daemon:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()
