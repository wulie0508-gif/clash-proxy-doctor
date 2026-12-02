#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Measure DNS, TCP, TLS and first-byte timing, or compare scene delays without switching nodes."""
from __future__ import annotations

import argparse
import json
from collections import Counter
from contextlib import redirect_stdout
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _env as E          # noqa: E402

# 场景 → (站点, 阈值[秒开, 流畅, 有延迟])。各场景使用贡献者提供的首字节经验阈值。
SCENES: list[tuple[str, str, str, tuple[float, float, float]]] = [
    ("ai",    "对话 AI",  "https://chatgpt.com/",                  (0.4, 0.9, 1.8)),
    ("ai2",   "对话 AI",  "https://claude.ai/",                     (0.4, 0.9, 1.8)),
    ("dev",   "开发",     "https://github.com/",                    (0.6, 1.2, 2.5)),
    ("base",  "基线",     "https://www.gstatic.com/generate_204",   (0.2, 0.5, 1.0)),
    ("cn",    "国内对照", "https://www.baidu.com/",                 (0.3, 0.7, 1.5)),
]

# The matrix defaults to three representative targets.
MATRIX_KEYS = ("ai", "dev", "base")


def timed_probe(url: str, proxy: str | None, timeout: float = 12) -> dict:
    """一次请求，拆出 DNS / TCP / TLS / 首字节四段。"""
    fmt = "%{http_code} %{time_namelookup} %{time_connect} %{time_appconnect} " \
          "%{time_starttransfer} %{time_total} %{size_download}"
    cmd = ["curl", "-q", "-s", "-o", os.devnull, "-m", str(timeout), "-A", E.UA, "-w", fmt]
    if proxy:
        cmd += ["-x", proxy]
    cmd.append(url)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, env=E.proxy_env())
    except OSError:
        return {"code": "000", "completed": False}
    parts = (r.stdout or "").split()
    if len(parts) != 7:
        return {"code": "000", "completed": False}
    code, dns, conn, app, ttfb, total, size = parts
    dns, conn, app = float(dns), float(conn), float(app)
    ttfb, total = float(ttfb), float(total)
    return {
        "code": code,
        "completed": r.returncode == 0,
        "dns": dns,
        "tcp": max(0.0, conn - dns),
        "tls": max(0.0, app - conn) if app else 0.0,
        "ttfb": ttfb,
        "total": total,
        "bytes": int(float(size)),
    }


def measure(url: str, proxy: str | None, times: int) -> dict:
    samples = []
    for attempt in range(times):
        if attempt:
            time.sleep(0.25)
        samples.append(timed_probe(url, proxy))
    good = [r for r in samples if r["completed"] and r["code"].startswith("2")]
    out = {"ok": len(good), "times": times, "http_codes": dict(Counter(r["code"] for r in samples))}
    if good:
        for key in ("ttfb", "dns", "tcp", "tls"):
            out[key + "_ms"] = round(1000 * statistics.median(r[key] for r in good))
        vals = sorted(r["ttfb"] for r in good)
        if len(vals) >= 2:
            # Nearest-rank P90, based only on completed successful requests.
            p90 = vals[(9 * len(vals) + 9) // 10 - 1]
            out["p90_ms"] = round(1000 * p90)
            out["jitter_ms"] = round(1000 * (p90 - statistics.median(vals)))
    return out


def grade_ttfb(sec: float | None, thresholds: tuple[float, float, float]) -> str:
    if sec is None:
        return "不可用"
    a, b, c = thresholds
    if sec <= a:
        return "秒开"
    if sec <= b:
        return "流畅"
    if sec <= c:
        return "有延迟感"
    return "明显卡"


# ---------------------------------------------------------------- 当前链路体感

def run_now(args):
    s = E.settings()
    ok, _ = E.measurement_controller(s)
    node = E.chain(s=s)[1] if ok else None
    print("当前选择  " + (E.public_text(node, s["secret"]) if node else "未确认"))
    print("每站记录 HTTP 状态，按成功完成的 2xx 请求计算阶段中位数。")
    results = []
    for key, scene, url, thresholds in args.scenes:
        path, proxy, meta = E.egress(s, url, ok)
        host = url.split("/")[2]
        print(f"{host}（{scene}）  {path}")
        row = {"key": key, "scene": scene, "host": host, "path": meta}
        results.append(row)
        if meta["mode"] == "unavailable":
            print(f"  跳过测量。{meta['reason']}")
            row.update(grade="未测", ok=0, times=0)
            continue
        row.update(measure(url, proxy, args.times))
        codes = ", ".join(f"{k} × {v}" for k, v in row["http_codes"].items())
        print(f"  成功 {row['ok']}/{row['times']}  HTTP {codes}")
        if not row["ok"]:
            row["grade"] = "无成功样本"
            continue
        row["grade"] = grade_ttfb(row["ttfb_ms"] / 1000, thresholds)
        print(f"  DNS {row['dns_ms']} ms  TCP {row['tcp_ms']} ms  TLS {row['tls_ms']} ms"
              f"  首字节 {row['ttfb_ms']} ms（{row['grade']}）")
        if "jitter_ms" in row:
            print(f"  首字节 P90 比中位数高 {row['jitter_ms']} ms")
            if row["jitter_ms"] > 300:
                print("  这组请求时快时慢，请同时看慢样本。")
        if meta["mode"] == "sysproxy":
            print("  DNS 和 TCP 包含到系统代理的开销。")
    if args.json:
        print(json.dumps(E.public_data({"node": node, "results": results}, s["secret"]),
                         ensure_ascii=False, indent=2), file=args.output)
    return 0 if any(row["times"] for row in results) else 2


def run_matrix(args) -> int:
    s = E.settings()
    ok, status = E.measurement_controller(s)
    if ok:
        return _matrix_live(args, s)

    if status in ("HTTP 401", "HTTP 403"):
        print("已配置的控制器要求认证，请核对 CLASH_SECRET。", file=sys.stderr)
        return 2
    if args.group:
        print("--group 需要在线控制器提供分组。临时内核使用导出的 proxies 列表。", file=sys.stderr)
        return 2
    config = args.config or s.get("profile")
    if not config:
        print("无可用控制器。可用 --config 指定含 proxies 列表的本地 YAML。", file=sys.stderr)
        return 2
    import _shadow
    binary = _shadow.find_binary(args.mihomo)
    if not binary:
        print(_shadow.hint_for_missing_binary())
        return 2
    block = _shadow.proxy_block(Path(config).expanduser().read_text(encoding="utf-8-sig"))
    print("矩阵来源  临时 mihomo，只向导出的节点发起探测。")
    with _shadow.ShadowCore(binary, block) as core:
        return _matrix_run(args, s, core.names(), core.delay, "影子内核")


def _matrix_live(args, s: dict) -> int:
    group = E.pick_group(args.group, s)
    if not group:
        print("找不到可测组，用 --group 指定")
        return 2
    nodes = E.leaves(group, s)
    if not nodes:
        g2, nodes = E.node_group(group, s)
        if g2:
            group = g2
    if not nodes:
        print("该组里没有可测节点")
        return 2
    print(f"矩阵来源  控制器 {E.endpoint(s['api'])}  组 {E.public_text(group, s['secret'])}")
    return _matrix_run(args, s, nodes, lambda n, u, t: E.node_delay(n, u, t, s=s), "实时控制器")


def _matrix_run(args, s, nodes, delay, source):
    nodes = nodes[:args.limit]
    if not nodes:
        print("没有可测节点。", file=sys.stderr)
        return 2
    print(f"{len(nodes)} 个节点 × {len(args.scenes)} 个目标 × {args.times} 次 mihomo delay")
    table = {}
    for name in nodes:
        row = {}
        for key, _, url, _ in args.scenes:
            samples = [delay(name, url, 8000) for _ in range(args.times)]
            valid = [value for value in samples if value is not None]
            row[key] = statistics.median(valid) if valid else None
            row[key + "_ok"] = len(valid)
        table[name] = row
    for key, label, _, _ in args.scenes:
        print(f"{label}  按成功次数和成功样本的中位延迟排序")
        for name, row in sorted(table.items(), key=lambda item: (
                -item[1][key + "_ok"], item[1][key] if item[1][key] is not None else float("inf"))):
            ms = row[key]
            shown = f"{ms:g} ms" if ms is not None else "—"
            print(f"  {E.public_text(name, s['secret'])}  {row[key + '_ok']}/{args.times}  {shown}")
    if args.json:
        out = {"source": source, "times": args.times, "table": table}
        print(json.dumps(E.public_data(out, s["secret"]), ensure_ascii=False, indent=2), file=args.output)
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="真实体感：分阶段计时 + 零切换场景矩阵")
    p.add_argument("--matrix", action="store_true", help="全组零切换扫描")
    p.add_argument("--group", help="在线控制器模式下指定测试组")
    p.add_argument("--config", help="矩阵用的订阅 YAML（客户端没有控制器时走影子内核）")
    p.add_argument("--mihomo", help="影子内核用的 mihomo 路径")
    p.add_argument("--times", type=int, default=3)
    p.add_argument("--limit", type=int, default=80, help="matrix 最多测多少个节点")
    p.add_argument("--sites", help="逗号分隔的场景 key：ai,ai2,dev,base,cn")
    p.add_argument("--json", action="store_true")
    args = p.parse_args()
    if args.times < 1 or args.limit < 1:
        p.error("--times 与 --limit 必须为正数")
    keys = {x.strip() for x in args.sites.split(",")} if args.sites else (
        set(MATRIX_KEYS) if args.matrix else {x[0] for x in SCENES})
    if keys - {x[0] for x in SCENES}:
        p.error("--sites 的可选值为 ai,ai2,dev,base,cn")
    args.scenes = [scene for scene in SCENES if scene[0] in keys]
    args.output = sys.stdout
    try:
        with redirect_stdout(sys.stderr if args.json else args.output):
            return run_matrix(args) if args.matrix else run_now(args)
    except (RuntimeError, OSError, ValueError) as exc:
        print(f"测量失败：{E.public_text(exc)}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
