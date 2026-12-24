#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""api_inventory.py — 从 nginx 访问日志自动生成接口清单草稿。

用途：替代"人工一条条往档案里加接口"。设备上 /var/log/device/nginx.log 记录了
所有前端调用（方法、路径、Query、状态码、referer），本脚本把它聚合成可直接
粘进特性档案的 Markdown 表格。

用法：
    # 本地
    python api_inventory.py nginx.log
    python api_inventory.py nginx.log --filter <关键字>
    python api_inventory.py nginx.log --no-get --normalize
    ssh root@<设备> "cat /var/log/device/nginx.log" | python api_inventory.py -

    # 设备上直接跑（无 python 时用 awk 版，见 references/device_logs.md）
    scp root@<设备>:/var/log/device/nginx.log . && python api_inventory.py nginx.log

输出：Markdown 表格 + （--detail 时）每个接口的参数取值样例。
"""

import argparse
import re
import sys
from collections import defaultdict

# nginx combined: IP - - [dd/Mon/yyyy:HH:MM:SS +0800] "METHOD path HTTP/1.1" status bytes "referer" "ua"
LINE_RE = re.compile(
    r'^(?P<ip>\S+) \S+ \S+ \[(?P<time>[^\]]+)\] '
    r'"(?P<method>[A-Z]+) (?P<target>\S+)[^"]*" '
    r'(?P<status>\d{3}) (?P<bytes>\d+|-) '
    r'"(?P<referer>[^"]*)" "(?P<ua>[^"]*)"'
)

STATIC_EXT = {
    ".js", ".css", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico",
    ".woff", ".woff2", ".ttf", ".eot", ".map", ".webp", ".mp4",
}
STATIC_PREFIX = ("/upload/", "/assets/", "/static/", "/favicon")

NUM_SEG = re.compile(r"/\d+(?=/|$)")


def parse(lines):
    groups = defaultdict(lambda: {
        "count": 0, "status": defaultdict(int), "params": defaultdict(set),
        "referers": defaultdict(int), "first": None, "last": None,
    })
    for raw in lines:
        m = LINE_RE.match(raw.strip())
        if not m:
            continue
        target = m.group("target")
        path, _, query = target.partition("?")
        key = (m.group("method"), path)
        g = groups[key]
        g["count"] += 1
        g["status"][m.group("status")] += 1
        if query:
            for kv in query.split("&"):
                if not kv:
                    continue
                k, _, v = kv.partition("=")
                if v and len(g["params"][k]) < 5:
                    g["params"][k].add(v[:40])
                else:
                    g["params"].setdefault(k, set())
        ref = m.group("referer")
        if ref and not ref.endswith("/"):
            ref = re.sub(r"^https?://[^/]+", "", ref)
        g["referers"][ref] += 1
        t = m.group("time")
        g["first"] = t if g["first"] is None else g["first"]
        g["last"] = t
    return groups


def is_static(path):
    p = path.lower()
    if p.startswith(STATIC_PREFIX):
        return True
    return any(p.endswith(ext) for ext in STATIC_EXT)


def render(groups, args):
    rows = []
    for (method, path), g in groups.items():
        if args.filter and args.filter.lower() not in path.lower():
            continue
        if not args.all and is_static(path):
            continue
        if args.no_get and method == "GET":
            continue
        if args.prefix and not path.startswith(args.prefix):
            continue
        shown = NUM_SEG.sub("/{id}", path) if args.normalize else path
        params = ", ".join(sorted(g["params"])) or "—"
        status = ", ".join(f"{k}×{v}" for k, v in sorted(g["status"].items()))
        top_ref = sorted(g["referers"].items(), key=lambda kv: -kv[1])[:1]
        ref = top_ref[0][0] if top_ref and top_ref[0][0] else "—"
        rows.append((method, shown, params, g["count"], status, ref, g))

    rows.sort(key=lambda r: -r[3])
    out = []
    out.append(f"| # | Method | Path | 参数 | 次数 | 状态码 | 界面入口(referer) |")
    out.append("| :-- | :-- | :-- | :-- | --: | :-- | :-- |")
    for i, (method, path, params, cnt, status, ref, _) in enumerate(rows, 1):
        out.append(f"| {i} | `{method}` | `{path}` | {params} | {cnt} | {status} | {ref} |")

    out.append("")
    out.append(f"共 {len(rows)} 个接口（原始分组 {len(groups)} 个，已按开关过滤）。")

    if args.detail:
        out.append("")
        out.append("### 参数取值样例")
        for method, path, _, cnt, _, _, g in rows:
            if not g["params"]:
                continue
            out.append(f"\n**`{method} {path}`**（{cnt} 次）")
            for k, vals in sorted(g["params"].items()):
                sample = ", ".join(sorted(vals)[:3]) or "(空值)"
                out.append(f"- `{k}`：{sample}")
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description="从 nginx 访问日志生成接口清单")
    ap.add_argument("logfile", help="日志文件路径，- 表示 stdin")
    ap.add_argument("--filter", help="只保留路径包含该子串的接口")
    ap.add_argument("--prefix", help="只保留以该前缀开头的路径，如 /api/v1/<模块>")
    ap.add_argument("--no-get", action="store_true", help="排除 GET（只看写操作）")
    ap.add_argument("--all", action="store_true", help="包含静态资源")
    ap.add_argument("--normalize", action="store_true", help="把路径里的数字段替换为 {id}")
    ap.add_argument("--detail", action="store_true", help="附带每个接口的参数取值样例")
    args = ap.parse_args()

    if args.logfile == "-":
        lines = sys.stdin
    else:
        lines = open(args.logfile, encoding="utf-8", errors="replace")

    groups = parse(lines)
    print(render(groups, args))


if __name__ == "__main__":
    main()
