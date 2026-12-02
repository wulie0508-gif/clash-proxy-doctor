#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Clash Verge / mihomo 运行环境自动探测，供 doctor.py / bench.py / fix.py 共用。

设计目标：换机器、换机场、换内核都能直接跑，不写死端口、密钥、组名和路径。

探测优先级（高 → 低）：
  1. 环境变量      CLASH_API / CLASH_SECRET / CLASH_PROXY / CLASH_VERGE_DIR
  2. Verge 目录    config.yaml 里的 external-controller / secret / mixed-port
  3. 内置默认值    127.0.0.1:9097 / 空密钥 / 7897

命令行覆盖：
  CLASH_API=http://127.0.0.1:9090 python doctor.py
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.dont_write_bytecode = True
from _plat import PLAT
from _plat_base import parse_ping
PLATFORM = PLAT

DEFAULTS = {
    "api": "http://127.0.0.1:9097",
    "secret": "",
    "proxy": "http://127.0.0.1:7897",
}

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

PROXY_VARS = ("http_proxy", "https_proxy", "all_proxy", "no_proxy",
              "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY")


def _utf8_stdio() -> None:
    """Windows 控制台默认 gbk，节点名里的 emoji 会直接抛异常。"""
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


_utf8_stdio()


# ---------------------------------------------------------------- 目录探测

def candidate_dirs() -> list[Path]:
    env = os.environ.get("CLASH_VERGE_DIR")
    return ([Path(env).expanduser()] if env else []) + PLAT.verge_dirs()


def verge_dir() -> Path | None:
    for d in candidate_dirs():
        if (d / "config.yaml").exists() or (d / "verge.yaml").exists():
            return d
    return None


# ---------------------------------------------------------------- YAML 轻解析

def yaml_top(text: str, key: str) -> str | None:
    """取顶层标量键的值。只处理本项目会遇到的 `key: value` 形式，不引第三方依赖。"""
    m = re.search(rf"^{re.escape(key)}:[ \t]*(.*)$", text, re.M)
    if not m:
        return None
    value = m.group(1).strip()
    # A hash in a quoted controller secret is data. YAML comments need separation.
    if value.startswith("'"):
        quoted = re.match(r"^'((?:[^']|'')*)'(?:\s*#.*)?$", value)
        if quoted:
            return quoted[1].replace("''", "'") or None
    if value.startswith('"'):
        try:
            parsed, _ = json.JSONDecoder().raw_decode(value)
            return parsed or None
        except ValueError:
            pass
    value = re.split(r"(?:^|\s+)#", value, maxsplit=1)[0].strip()
    return value or None


def active_profile(vd: Path | None) -> Path | None:
    """按 profiles.yaml 的 current → file 找到正在使用的订阅文件。"""
    if not vd:
        return None
    idx = vd / "profiles.yaml"
    if not idx.exists():
        cfg = vd / "config.yaml"
        return cfg if cfg.is_file() else None
    text = idx.read_text(encoding="utf-8", errors="replace")
    cur = yaml_top(text, "current")
    if cur:
        items = re.search(r"^items:[ \t]*(?:#.*)?\n(?:[ \t]*\n)*([ \t]*)-\s", text, re.M)
        if not items:
            items = re.search(r"^([ \t]*)-[ \t]+(?:uid|file):", text, re.M)
        if items:
            prefix = re.escape(items[1])
            for entry in re.split(rf"^{prefix}-[ \t]+", text[items.start():], flags=re.M)[1:]:
                fields = "\n".join(line.lstrip() for line in entry.splitlines()
                                   if re.match(r"^\s*(?:uid|file):", line))
                if yaml_top(fields, "uid") == cur:
                    name = yaml_top(fields, "file")
                    if name and name == Path(name).name:
                        path = vd / "profiles" / name
                        return path if path.is_file() else None
                    break
        return None
    # current 缺失时退化为最近修改的订阅
    files = [p for p in (vd / "profiles").glob("*.yaml")
             if not re.search(r"\.bak|Merge", p.name)] if (vd / "profiles").is_dir() else []
    return max(files, key=lambda p: p.stat().st_mtime) if files else None


# ---------------------------------------------------------------- 设置汇总

def settings() -> dict:
    s = dict(DEFAULTS)
    s.update(verge_dir=None, profile=None, tun=None, sysproxy=None,
             core=None, mixed_port=None, raw={})

    vd = verge_dir()
    if vd:
        s["verge_dir"] = vd
        cfg = vd / "config.yaml"
        if cfg.exists():
            t = cfg.read_text(encoding="utf-8", errors="replace")
            mp = yaml_top(t, "mixed-port")
            ec = yaml_top(t, "external-controller")
            sec = yaml_top(t, "secret")
            if mp and mp.isdigit():
                s["mixed_port"] = int(mp)
                s["proxy"] = f"http://127.0.0.1:{mp}"
            if ec:
                host, _, port = ec.rpartition(":")
                if host in ("", "0.0.0.0", "*", "::"):
                    host = "127.0.0.1"
                s["api"] = f"http://{host}:{port}"
            if sec is not None:
                s["secret"] = sec
            s["raw"]["dns"] = _section(t, "dns")
            s["raw"]["tun"] = _section(t, "tun")
            s["raw"]["sniffer"] = _section(t, "sniffer")
        vy = vd / "verge.yaml"
        if vy.exists():
            v = vy.read_text(encoding="utf-8", errors="replace")
            s["tun"] = yaml_top(v, "enable_tun_mode")
            s["sysproxy"] = yaml_top(v, "enable_system_proxy")
            s["core"] = yaml_top(v, "clash_core")
        s["profile"] = active_profile(vd)

    s["api"] = os.environ.get("CLASH_API", s["api"]).rstrip("/")
    s["secret"] = os.environ.get("CLASH_SECRET", s["secret"])
    s["proxy"] = os.environ.get("CLASH_PROXY", s["proxy"])
    return s


def _section(text: str, key: str) -> str | None:
    """截取一个顶层块（到下一个顶层键为止）。"""
    m = re.search(rf"^{re.escape(key)}:[ \t]*$", text, re.M)
    if not m:
        return None
    rest = text[m.end():]
    nxt = re.search(r"^[A-Za-z_][\w-]*:", rest, re.M)
    return rest[: nxt.start()] if nxt else rest


def tun_config(s: dict | None = None) -> dict:
    """读内核实际生效的 tun 配置（不是文件里的，是运行中的）。"""
    ok, d = api_ok("/configs", s=s)
    return (d.get("tun") or {}) if ok else {}


# ---------------------------------------------------------------- 控制器 API

def api(path: str, method: str = "GET", body: dict | None = None,
        timeout: float = 12, s: dict | None = None):
    s = s or settings()
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        s["api"] + path, method=method, data=data,
        headers={"Authorization": "Bearer " + s["secret"],
                 "Content-Type": "application/json"})
    # The controller is a management endpoint. Never forward its bearer to a redirect or system proxy.
    with _CONTROLLER.open(req, timeout=timeout) as response:
        return json.loads(response.read() or b"{}")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


_CONTROLLER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def api_ok(path: str, **kw):
    try:
        return True, api(path, **kw)
    except urllib.error.HTTPError as exc:
        exc.close()
        return False, f"HTTP {exc.code}"
    except (ValueError, OSError, TypeError) as exc:
        return False, type(exc).__name__


def endpoint(value):
    """Display only the origin, even for a user-supplied URL with credentials."""
    try:
        parts = urllib.parse.urlsplit(value)
        host = parts.hostname or ""
        if ":" in host:
            host = "[" + host + "]"
        return f"{parts.scheme}://{host}" + (f":{parts.port}" if parts.port else "")
    except ValueError:
        return "（地址格式无效）"


def public_text(value, secret=""):
    text = str(value)
    text = re.sub(r"""(?i)(?:https?|ss|ssr|vmess|vless|trojan|hysteria2)://[^\s"'<>]+""", "[地址已隐藏]", text)
    text = re.sub(r"(?i)\b(?:access_token|token|secret|password)=[^&\s]+", "[凭据已隐藏]", text)
    return text.replace(secret, "[已隐藏]") if secret else text


def public_data(value, secret=""):
    if isinstance(value, dict):
        return {public_text(k, secret): public_data(v, secret) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [public_data(v, secret) for v in value]
    return public_text(value, secret) if isinstance(value, str) else value


def ping_api(s: dict | None = None) -> tuple[bool, str]:
    ok, data = api_ok("/version", timeout=2, s=s)
    if ok and isinstance(data, dict) and isinstance(data.get("version"), str) and data["version"]:
        return True, public_text(data["version"], (s or {}).get("secret", ""))
    return False, "版本响应无法识别" if ok else data


def discover_controller(s):
    ok, status = ping_api(s)
    if ok or status in ("HTTP 401", "HTTP 403"):
        return ok, status, False
    try:
        parts = urllib.parse.urlsplit(s["api"])
        if parts.hostname not in ("localhost", "127.0.0.1", "::1") or parts.username or parts.password:
            return False, status, False
        if parts.path not in ("", "/") or parts.query or parts.fragment:
            return False, status, False
        host = "[::1]" if parts.hostname == "::1" else parts.hostname
    except ValueError:
        return False, status, False
    for port in (9090, 9097, 6170):
        candidate = f"{parts.scheme}://{host}:{port}"
        if candidate == s["api"]:
            continue
        found, version = ping_api(dict(s, api=candidate))
        if found:
            s["api"] = candidate
            return True, version, True
    return False, status, False


# ---------------------------------------------------------------- 组与节点

BAD_NODE = ("下载专用", "剩余流量", "过期", "官网", "套餐",
            "流量重置", "剩余", "到期", "订阅")


def all_proxies(s: dict | None = None) -> dict:
    """完整代理表：既含组，也含节点与 DIRECT/REJECT。判断类型必须用这张表。"""
    ok, d = api_ok("/proxies", s=s)
    return (d.get("proxies") or {}) if ok else {}


def groups(s: dict | None = None) -> dict:
    return {k: v for k, v in all_proxies(s).items() if v.get("all")}


def pick_group(name: str | None = None, s: dict | None = None) -> str | None:
    """决定主流量的组：显式指定 > 含 AI 字样的 Selector > 第一个 Selector。"""
    gs = groups(s)
    if not gs:
        return None
    if name:
        for k in gs:
            if k == name:
                return k
        for k in gs:
            if name.lower() in k.lower():
                return k
        return None
    sels = [k for k, v in gs.items() if v.get("type") == "Selector"]
    for k in sels:
        if "ai" in k.lower():
            return k
    return sels[0] if sels else next(iter(gs))


GROUP_TYPES = ("Selector", "URLTest", "Fallback", "LoadBalance", "Relay")
NON_NODE_TYPES = GROUP_TYPES + ("Direct", "Reject", "RejectDrop", "Pass", "Compatible")


def leaves(name: str, s: dict | None = None, px: dict | None = None) -> list[str]:
    """展开组里的真实出口节点（过滤广告伪节点、子组、DIRECT/REJECT）。"""
    px = px or all_proxies(s)
    v = px.get(name) or {}
    out = []
    for n in (v.get("all") or []):
        if any(b in n for b in BAD_NODE):
            continue
        if (px.get(n) or {}).get("type") in NON_NODE_TYPES:
            continue
        out.append(n)
    return out


def node_group(name: str | None = None, s: dict | None = None) -> tuple[str | None, list[str]]:
    """找到真正承载节点的组。

    典型结构是 组→子组→节点（例如 AI 固定 → 地区组 A → 25 个节点），
    直接取 AI 固定 的 children 只能拿到 2 个子组加一个 DIRECT。这里沿当前选择一路下钻。
    """
    s = s or settings()
    px = all_proxies(s)
    cur = pick_group(name, s)
    seen: set[str] = set()
    while cur and cur in px and cur not in seen:
        seen.add(cur)
        kids = [n for n in (px[cur].get("all") or [])
                if not any(b in n for b in BAD_NODE)]
        subs = [n for n in kids if (px.get(n) or {}).get("type") in GROUP_TYPES]
        nodes = [n for n in kids if (px.get(n) or {}).get("type") not in NON_NODE_TYPES]
        if nodes:
            return cur, nodes
        if not subs:
            return cur, []
        nxt = px[cur].get("now")
        cur = nxt if nxt in subs else subs[0]
    return None, []


def chain(group: str | None = None, s: dict | None = None) -> tuple[list[str], str | None]:
    """沿 Selector 一路向下追到真实节点，返回执行链列表。"""
    s = s or settings()
    cur = pick_group(group, s)
    path: list[str] = []
    seen = set()
    while cur and cur not in seen:
        seen.add(cur)
        path.append(cur)
        ok, d = api_ok("/proxies/" + urllib.parse.quote(cur, safe=""), s=s)
        if not ok:
            break
        now = d.get("now")
        if not now:
            break
        path.append(now)
        ok2, d2 = api_ok("/proxies/" + urllib.parse.quote(now, safe=""), s=s)
        if ok2 and d2.get("all"):
            cur = now
            path.pop()  # 组节点再次入栈，避免重复
            continue
        break
    return path, (path[-1] if path else None)


# ---------------------------------------------------------------- 网络探测

def proxy_env() -> dict:
    """清空代理环境变量。残留的死端口会让所有测量静默变成 000。"""
    env = dict(os.environ)
    for k in PROXY_VARS:
        env.pop(k, None)
    return env


def http_probe(url: str, proxy: str | None = None, timeout: float = 12,
               headers: list[str] | None = None, rng: int | None = None,
               s: dict | None = None) -> dict:
    """curl 单次探测，返回 code/ttfb/total/kbps。proxy=None 表示裸连（TUN 下由网卡接管）。"""
    if proxy == "auto":
        proxy = (s or settings())["proxy"]
    cmd = ["curl", "-q", "-s", "-o", os.devnull, "-m", str(timeout),
           "-A", UA,
           "-w", "%{http_code} %{time_starttransfer} %{time_total} %{speed_download}"]
    if proxy:
        cmd += ["-x", proxy]
    for h in headers or []:
        cmd += ["-H", h]
    if rng:
        cmd += ["-r", f"0-{rng}"]
    cmd.append(url)
    r = subprocess.run(cmd, env=proxy_env(), capture_output=True, text=True)
    p = (r.stdout or "").split()
    if len(p) != 4:
        return {"code": "000", "ttfb": 0.0, "total": 0.0, "kbps": 0.0,
                "rc": r.returncode}
    return {"code": p[0], "ttfb": float(p[1]), "total": float(p[2]),
            "kbps": float(p[3]) / 1024, "rc": r.returncode}


def bandwidth(mb: int = 10, proxy: str = "auto", timeout: float = 45,
              s: dict | None = None) -> dict:
    """cloudflare 测速端点下载 mb 兆，返回真实吞吐。5MB 以下会被 TCP 慢启动系统性低估。"""
    url = f"https://speed.cloudflare.com/__down?bytes={mb * 1000000}"
    return http_probe(url, proxy=proxy, timeout=timeout, s=s)


def node_delay(node: str, url: str = "https://www.gstatic.com/generate_204",
               tmo: int = 5000, s: dict | None = None) -> int | None:
    """零干扰拨测：临时用该节点发一个请求，不改变任何 selector 的 now。"""
    p = ("/proxies/" + urllib.parse.quote(node, safe="") +
         f"/delay?timeout={tmo}&url=" + urllib.parse.quote(url))
    ok, d = api_ok(p, timeout=tmo / 1000 + 10, s=s)
    if not ok:
        return None
    v = d.get("delay")
    return v if isinstance(v, int) else None


def measurement_controller(s):
    """Identify the configured controller. Credentials belong to that endpoint only."""
    if s.get("secret") or os.environ.get("CLASH_API"):
        ok, status = ping_api(s)
    else:
        ok, status, _ = discover_controller(s)
    if ok:
        ok, data = api_ok("/proxies", timeout=3, s=s)
        if not ok or not isinstance(data, dict) or not isinstance(data.get("proxies"), dict):
            return False, "缺少代理列表"
    return ok, status


def egress(s, url, controller_ok):
    """Choose curl's proxy for this destination and describe the evidence for the path."""
    try:
        proxy = PLAT.measurement_proxy(url)
    except (OSError, RuntimeError, ValueError) as exc:
        return "系统代理路径未确认", None, {"mode": "unavailable", "reason": public_text(exc, s["secret"])}
    if proxy:
        origin = endpoint(proxy)
        return "系统代理 " + origin, proxy, {"mode": "sysproxy", "proxy": origin}
    if controller_ok:
        if "_measurement_tun" not in s:
            s["_measurement_tun"] = tun_config(s).get("enable")
        live = s["_measurement_tun"]
        if live is True:
            return "系统路由（内核 TUN 已开启）", None, {"mode": "tun"}
        if live is False:
            return "系统路由（无显式代理，内核 TUN 已关闭）", None, {"mode": "direct"}
    return "系统路由（无显式代理，TUN 状态未确认）", None, {"mode": "unverified"}


def set_node(group: str, node: str, s: dict | None = None) -> bool:
    """真的切换节点 —— 会打断该组上所有活跃连接。只在明确需要时调用。"""
    path = "/proxies/" + urllib.parse.quote(group, safe="")
    ok, _ = api_ok(path, method="PUT", body={"name": node}, s=s)
    if not ok:
        return False
    verified, group_state = api_ok(path, s=s)
    return verified and group_state.get("now") == node


def connections(s: dict | None = None) -> dict:
    ok, d = api_ok("/connections", s=s)
    return d if ok else {}


# ---------------------------------------------------------------- 网络接口信息

def wifi_info() -> dict:
    return PLAT.wifi_info()


def ping_host(host: str, count: int = 5, size: int | None = None,
              nofrag: bool = False, timeout: int = 12) -> dict:
    cmd = PLAT.ping_cmd(count, size, nofrag) + [host]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout, env={**os.environ, "LC_ALL": "C"})
        out, err, complete = proc.stdout, proc.stderr, True
    except subprocess.TimeoutExpired as exc:
        out, err, complete = exc.stdout, exc.stderr, False
    except OSError as exc:
        return {**parse_ping("", count, completed=False), "error": type(exc).__name__}
    text = ((out or b"") + b"\n" + (err or b"")).decode("utf-8", "replace")
    return PLAT.parse_ping(text, count) if complete else parse_ping(text, count, completed=False)


def resolve(domain: str) -> str | None:
    import socket
    try:
        return socket.getaddrinfo(domain, 443, socket.AF_INET)[0][4][0]
    except Exception:
        return None


# 已知被污染的网段：Facebook / Twitter / 明显错配的国内 IP
POLLUTED_NETS = ("31.13.", "69.171.", "157.240.", "179.60.", "59.24.",
                 "203.98.", "118.184.")


def ip_verdict(ip: str | None) -> str:
    if not ip:
        return "解析失败"
    if ip.startswith("198.18.") or ip.startswith("198.19."):
        return "fake-ip（正常）"
    if ip.startswith(("0.0.0.0", "127.")):
        return "被污染/劫持"
    if any(ip.startswith(n) for n in POLLUTED_NETS):
        return "疑似污染"
    return "真实 IP"


if __name__ == "__main__":
    s = settings()
    ok, ver, corrected = discover_controller(s)
    if corrected:
        print(f"已自动纠正控制器地址为 {endpoint(s['api'])}")
    print(f"Verge 目录 : {s['verge_dir']}")
    print(f"当前订阅   : {public_text(s['profile'].name, s['secret']) if s['profile'] else '未找到'}")
    print(f"控制器     : {endpoint(s['api'])}  secret={'已设置' if s['secret'] else '为空'}")
    print(f"混合端口   : {s['mixed_port'] or '未识别'}")
    wifi = PLAT.wifi_info()
    if wifi.get("ssid"):
        print("无线 SSID  : " + public_text(wifi["ssid"], s["secret"]))
    print(f"内核       : {'连通 ' + str(ver) if ok else '不通 ' + ver}")
    print(f"TUN / 系统代理 : {s['tun']} / {s['sysproxy']}")
    print(f"主链       : {public_text(' → '.join(chain(s=s)[0]), s['secret']) or '未识别'}")
