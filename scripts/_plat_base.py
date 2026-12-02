"""Shared platform contract and command helpers; all runtime dependencies are standard library."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Protocol


class Platform(Protocol):
    name: str
    DEFAULT_STACK: str
    def verge_dirs(self) -> list[Path]: ...
    def sysproxy_get(self) -> dict: ...
    def measurement_proxy(self, url: str): ...
    def sysproxy_set(self, host: str, port: int, on: bool) -> dict: ...
    def sysproxy_snapshot(self) -> dict: ...
    def sysproxy_restore(self, snap: dict) -> dict: ...
    def default_route(self) -> dict: ...
    def wifi_info(self) -> dict: ...
    def link_mtu(self) -> int | None: ...
    def ping_cmd(self, count: int, size: int | None, nofrag: bool) -> list[str]: ...
    def parse_ping(self, text: str, count: int) -> dict: ...
    def app_running(self) -> bool: ...
    def tun_diagnostics(self) -> dict: ...
    def tun_diagnostics_for(self, device: str | None) -> dict: ...
    def configure_proxy(self, action: str, port: int, settings: dict, write_verge) -> None: ...
    def listening_ports(self) -> list[int]: ...


class CommonPlatform:
    @staticmethod
    def parse_ping(text, count):
        return parse_ping(text, count)

    def verge_dirs(self):
        return self.candidate_dirs(Path.home())

    def ping_cmd(self, count, size, nofrag):
        return self.ping_command("", count, size, nofrag)[:-1]

    def tun_diagnostics_for(self, device):
        return self.tun_diagnostics()

    def measurement_proxy(self, url):
        state = self.sysproxy_get()
        if not state.get("enabled"):
            return None
        host, port = state.get("server"), state.get("port")
        if not host or not port:
            raise RuntimeError("系统代理已启用但缺少代理地址或端口")
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        return f"http://{host}:{port}"

    def configure_proxy(self, action, port, settings, write_verge):
        if action == "restore":
            snapshots = sorted((Path.home() / ".cache/clash-proxy-doctor").glob(self.name + ".bak-*.json"),
                               key=lambda p: p.stat().st_mtime_ns, reverse=True)
            if not snapshots:
                raise ValueError("没有当前平台的代理快照")
            saved = json.loads(snapshots[0].read_text(encoding="utf-8"))
            write_verge(settings, saved["verge"])
            result = self.sysproxy_restore(saved["system"])
        else:
            state = self.sysproxy_snapshot()
            backup_system(self.name, {"system": state, "verge": settings["sysproxy"]})
            write_verge(settings, action)
            try:
                result = self.sysproxy_set("127.0.0.1", port, action == "on")
            except (OSError, RuntimeError):
                self.sysproxy_restore(state)
                raise
        if not result["ok"]:
            raise RuntimeError(result["detail"])
        print(result["detail"])


def result(detail, service=None):
    return {"ok": True, "detail": detail, "service": service}


def command(*args, optional=False):
    """Run an OS command without a shell. Never expose tool output on errors."""
    try:
        proc = subprocess.run(args, capture_output=True, timeout=15,
                              env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.TimeoutExpired):
        if optional:
            return ""
        raise RuntimeError(f"{args[0]} 无法执行或超时") from None
    output = proc.stdout.decode("utf-8", "replace")
    if proc.returncode or "** Error:" in output or "authorization was denied" in output.lower():
        if optional:
            return ""
        raise RuntimeError(f"{args[0]} {args[1]} 执行失败，请检查网络服务和系统授权")
    return output.strip()


def backup_system(name, values):
    directory = Path.home() / ".cache" / "clash-proxy-doctor"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory,
                                     prefix=f"{name}.bak-{stamp}-", suffix=".json", delete=False) as f:
        json.dump(values, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())


def parse_ping(text, count, *, completed=True):
    summary = re.search(r"(\d+)\s+packets transmitted,\s*(\d+)\s+(?:packets )?received", text, re.I)
    replies = [line for line in text.splitlines() if re.search(r"\bttl[=:]\s*\d+", line, re.I)]
    sent, recv = (int(summary[1]), int(summary[2])) if summary else (count, len(replies))
    loss_match = re.search(r"(\d+(?:\.\d+)?)\s*%\s*packet\s+loss", text, re.I)
    if not loss_match:
        loss_match = re.search(r"(\d+(?:\.\d+)?)\s*%", text)
    df = bool(re.search(r"message too long|frag(?:mentation)? needed|need to frag|packet too (?:big|large)|\bDF\b", text, re.I))
    mtu = re.search(r"\bmtu\s*[=:]?\s*(\d+)", text, re.I)
    loss = round(float(loss_match[1])) if loss_match else None
    if loss is None and sent and (summary or (completed and replies and not df)):
        loss = round(100 * (sent - recv) / sent)
    times = []
    for line in replies:
        match = re.search(r"[=<]\s*(\d+(?:\.\d+)?)\s*ms\b", line, re.I)
        if match:
            times.append(float(match[1]))
    rtt = re.search(r"(?:round-trip|rtt).*?=\s*[\d.]+/([\d.]+)/", text, re.I)
    avg = float(rtt[1]) if rtt else (sum(times) / len(times) if times else None)
    return {"sent": sent if summary or loss is not None else None, "recv": recv, "loss": loss,
            "avg": round(avg, 3) if avg is not None else None, "df": df,
            "reported_mtu": int(mtu[1]) if mtu else None}


