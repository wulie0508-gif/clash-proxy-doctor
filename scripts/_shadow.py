"""Run a temporary loopback-only mihomo controller for read-only node measurements."""
from __future__ import annotations

import os
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path

import _env as E
import _geo as G


def find_binary(explicit: str | None = None) -> str | None:
    specified = explicit or os.environ.get("MIHOMO_BIN")
    if specified:
        return shutil.which(os.path.expanduser(specified))
    return (shutil.which("mihomo") or shutil.which("/opt/homebrew/bin/mihomo")
            or shutil.which("/usr/local/bin/mihomo"))


def proxy_block(text: str) -> str:
    """Copy only the top-level proxies list. Both YAML sequence indentation styles are valid."""
    lines = text.lstrip("\ufeff").splitlines()
    for i, line in enumerate(lines):
        if re.fullmatch(r"proxies:[ \t]*(?:#.*)?", line):
            break
    else:
        raise ValueError("需要含顶层 proxies 列表的 YAML；仅含 proxy-providers 的文件须先导出节点。")
    end = i + 1
    while end < len(lines):
        line = lines[end]
        if line and not line[0].isspace() and not line.startswith("#") and not re.match(r"^-(?:\s|$)", line):
            break
        end += 1
    block = "\n".join(lines[i:end])
    if not re.search(r"^\s*-(?:[ \t]+|$)", block, re.M):
        raise ValueError("proxies 列表为空。")
    return block + "\n"


class ShadowCore:
    def __init__(self, binary: str, block: str, timeout: float = 15):
        self.binary = binary
        self.block = proxy_block(block)
        self.timeout = timeout
        self.temp = None
        self.proc = None
        self.settings = {}

    def __enter__(self):
        self.temp = tempfile.TemporaryDirectory(prefix="clash-shadow-")
        try:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            key = secrets.token_urlsafe(32)
            self.settings = {"api": f"http://127.0.0.1:{port}", "secret": key}
            path = Path(self.temp.name) / "config.yaml"
            config = (f"external-controller: 127.0.0.1:{port}\nsecret: '{key}'\n"
                      "allow-lan: false\nmixed-port: 0\nmode: rule\nlog-level: silent\n"
                      "dns:\n  enable: false\ntun:\n  enable: false\n"
                      + self.block + "rules:\n  - MATCH,DIRECT\n")
            with path.open("x", encoding="utf-8") as f:
                path.chmod(0o600)
                f.write(config)
            self.proc = subprocess.Popen([self.binary, "-d", self.temp.name, "-f", str(path)],
                                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL, env=E.proxy_env())
            deadline = time.monotonic() + self.timeout
            while time.monotonic() < deadline:
                if self.proc.poll() is not None:
                    raise RuntimeError("临时 mihomo 启动失败，请核对内核版本和导出的节点配置。")
                if E.ping_api(self.settings)[0]:
                    return self
                time.sleep(0.1)
            raise RuntimeError("临时 mihomo 控制器启动超时。")
        except BaseException:
            self.close()
            raise

    def close(self):
        try:
            if self.proc is not None and self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait()
        finally:
            if self.temp is not None:
                self.temp.cleanup()

    def __exit__(self, *exc):
        self.close()

    def delay(self, node: str, url: str, timeout_ms: int):
        return E.node_delay(node, url, timeout_ms, s=self.settings)

    def names(self):
        return [name for name, info in E.all_proxies(self.settings).items() if G.is_node(name, info)]


def hint_for_missing_binary():
    return "请用 --mihomo 指定已安装的独立 mihomo，或将它加入 PATH。macOS 可用 brew install mihomo 安装。"
