#!/usr/bin/env python3
"""Report name-based node regions, subscription entry locations and the observed trace exit."""
from __future__ import annotations

import argparse
import ipaddress
import json
import re
import subprocess
import sys
from collections import Counter
from contextlib import redirect_stdout
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _env as E
import _geo as G
from _shadow import proxy_block

TRACE_URL = "https://www.cloudflare.com/cdn-cgi/trace"
FLOW_TOKENS = re.compile(r'''"(?:\\.|[^"\\])*"|'(?:''|[^'])*'|[{}\[\],]''')


def _flow_fields(item):
    """Split a one-line YAML mapping at outer commas, keeping quotes and nested maps intact."""
    start, depth = 0, 0
    for token in FLOW_TOKENS.finditer(item):
        value = token.group()
        if value in ("{", "["):
            depth += 1
        elif value in ("}", "]"):
            depth -= 1
        elif value == "," and not depth:
            yield item[start:token.start()].strip()
            start = token.end()
    yield item[start:].strip()


def parse_proxy_servers(text):
    """Read name and server from block or one-line flow mappings in the proxies list."""
    block = proxy_block(text).splitlines()[1:]
    starts = [(i, re.match(r"^(\s*)-(\s+|$)(.*)$", line)) for i, line in enumerate(block)]
    first = next((m for _, m in starts if m), None)
    if first is None:
        return {}
    entries = [(i, m) for i, m in starts if m and len(m[1]) == len(first[1])]
    result = {}
    for idx, (i, match) in enumerate(entries):
        head = match[3].strip()
        if head.startswith("{"):
            fields = _flow_fields(head[1:head.rfind("}")])
        else:
            end = entries[idx + 1][0] if idx + 1 < len(entries) else len(block)
            following = [line for line in block[i + 1:end] if line.strip() and not line.lstrip().startswith("#")]
            indent = len(match[1]) + 1 + len(match[2])
            if not head and following:
                indent = len(following[0]) - len(following[0].lstrip())
            fields = [head, *(line.strip() for line in following if len(line) - len(line.lstrip()) == indent)]
        scalars = "\n".join(fields)
        name, server = E.yaml_top(scalars, "name"), E.yaml_top(scalars, "server")
        if name and server and G.is_node(name, {}):
            result[name] = server
    return result


def trace_exit(proxy):
    cmd = ["curl", "-q", "--fail", "--silent", "--max-time", "12", "-A", E.UA]
    if proxy:
        cmd += ["--proxy", proxy]
    reply = subprocess.run(cmd + [TRACE_URL], capture_output=True, text=True, env=E.proxy_env())
    if reply.returncode:
        return {}
    fields = dict(line.split("=", 1) for line in reply.stdout.splitlines() if "=" in line)
    try:
        ip = str(ipaddress.ip_address(fields.get("ip", "")))
    except ValueError:
        return {}
    loc = fields.get("loc", "")
    return {"ip": ip, "loc": loc if re.fullmatch("[A-Z]{2}", loc) else None,
            "colo": fields.get("colo")}


def report(args, output):
    s = E.settings()
    ok, status = E.measurement_controller(s)
    profile = args.config or s.get("profile")
    servers = {}
    if profile:
        try:
            servers = parse_proxy_servers(Path(profile).expanduser().read_text(encoding="utf-8-sig"))
        except ValueError:
            if args.config:
                raise
    db = G.GeoDB(country=args.country, asn=args.asn)
    px = E.all_proxies(s) if ok else {}
    names = [n for n, info in px.items() if G.is_node(n, info)] or list(servers)
    cur = E.chain(s=s)[1] if ok else None
    groups = {}
    for group, info in px.items():
        if info.get("all") and info.get("now"):
            groups.setdefault(info["now"], []).append(group)
    nodes = {}
    for name in names:
        iso, evidence = G.parse_region(name)
        nodes[name] = {"iso": iso, "evidence": evidence, "groups": groups.get(name, [])}
    regions = Counter(G.region_label(row["iso"]) for row in nodes.values())
    print(f"区域画像  控制器 {E.endpoint(s['api']) if ok else status}  地理库 {db.sources()}")
    print(f"当前选择  {E.public_text(cur, s['secret']) if cur else '未确认'}")
    print("声明地区  " + ("  ".join(f"{k} {v}" for k, v in regions.most_common()) or "未取得节点清单"))
    out = {"core": status if ok else None, "current": cur, "nodes": nodes, "regions": dict(regions)}
    result = 0 if nodes or args.trace else 2
    if args.verify:
        out["entries"] = {}
        if not servers:
            print("入口核对需要含 proxies 列表的订阅 YAML，可用 --config 指定。")
            result = 2
        cache = {}
        for name, server in servers.items():
            if server not in cache:
                ip = G.resolve_ip(server) if db.ready else None
                iso, _ = db.country_of(ip)
                asn, org = db.asn_of(ip)
                cache[server] = {"ip": ip, "country": iso, "asn": asn, "organization": org}
            entry = cache[server]
            label = G.parse_region(name)[0]
            differs = label != entry["country"] if label and entry["country"] else None
            out["entries"][name] = dict(entry, declared=label, differs=differs)
            note = "（入口与名称地区不同）" if differs else ""
            print(f"  {E.public_text(name, s['secret'])}  声明 {G.region_label(label)}"
                  f"  入口 {G.region_label(entry['country'])}  {entry['ip'] or '—'}"
                  f"  AS{entry['asn'] or '—'} {E.public_text(entry['organization'], s['secret'])} {note}")
    if args.trace:
        path, proxy, meta = E.egress(s, TRACE_URL, ok)
        observed = trace_exit(proxy) if meta["mode"] != "unavailable" else {}
        out["trace"] = dict(observed, path=meta)
        if observed:
            loc = G.region_label(observed["loc"])
            print(f"当前请求出口  {observed['ip']}  {loc}  Cloudflare 机房 {observed['colo'] or '—'}  {path}")
        else:
            print(f"本次未取得出口证据。{meta.get('reason', path)}")
            result = 2
    if not nodes and not args.trace:
        print("可用 --config 指定导出的订阅 YAML，或用 --trace 只测当前请求出口。")
    if args.json:
        json.dump(E.public_data(out, s["secret"]), output, ensure_ascii=False, indent=2)
        print(file=output)
    return result


def main():
    parser = argparse.ArgumentParser(description="核对节点声明地区、订阅入口和当前请求出口")
    parser.add_argument("--config", type=Path, help="含 proxies 列表的本地订阅 YAML")
    parser.add_argument("--verify", action="store_true", help="按离线库核对订阅服务器入口地区和 ASN")
    parser.add_argument("--country", type=Path, help="指定国家 MMDB")
    parser.add_argument("--asn", type=Path, help="指定 ASN MMDB")
    parser.add_argument("--trace", action="store_true", help="向 Cloudflare 测一次当前请求的出口")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    output = sys.stdout
    try:
        with redirect_stdout(sys.stderr if args.json else output):
            return report(args, output)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"区域取证失败：{E.public_text(exc)}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
