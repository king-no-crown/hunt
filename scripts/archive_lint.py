#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""archive_lint.py — 特性档案的结构校验与索引对账（门禁 0 的机械实现，stdlib only）。

判定口径（方案 A：结构完备）：
  正式 = 元数据齐全 + 七节齐全 + 正文无待补充标记 + 无未替换占位符
  草稿 = 上述任一不满足
  未建档 = 索引有行但无文件

用法：
  python scripts/archive_lint.py                 # 报告
  python scripts/archive_lint.py --check         # 有草稿/索引不一致 → exit 1；索引不一致 → exit 2
  python scripts/archive_lint.py --json          # 机器可读
  python scripts/archive_lint.py --fix-index     # 用判定结果回写 _index.md 的状态列

退出码：0 全部正式且索引一致；1 存在草稿；2 索引与文件不一致。
"""

import argparse
import glob
import io
import json
import os
import re
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FEATURES_DIR = os.path.join(BASE, "references", "features")
INDEX = os.path.join(BASE, "references", "archive", "_index.md")

META_KEYS = ["特性英文标识", "所属功能域", "适用范围", "涉及层", "关联日志"]
REQUIRED_SECTIONS = list(range(1, 8))  # §0 是建档自检清单，档案正文可省略
PENDING_MARKERS = ["[待补充]", "[待确认]", "[待实测]"]
TODO_RE = re.compile(r"\[TODO-([a-z0-9_\-]+)-(\d{2})\]")
PLACEHOLDER_RE = re.compile(r"<[^<>`\n]{1,24}>")
FENCE_RE = re.compile(r"```.*?```", re.S)
INLINE_RE = re.compile(r"`[^`\n]*`")

# _index.md 表列顺序
COL_PATH = 7
COL_STATUS = 8


def _utf8_io():
    for name in ("stdout", "stderr", "stdin"):
        s = getattr(sys, name, None)
        try:
            if s is not None and not s.isatty():
                s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def strip_code(text):
    """去掉围栏代码块与行内代码，避免把示例里的 <xxx> 当成占位符。"""
    return INLINE_RE.sub("", FENCE_RE.sub("", text))


def lint_file(path):
    name = os.path.basename(path)
    with io.open(path, encoding="utf-8") as f:
        raw = f.read()
    issues = []

    head = raw[:1200]
    for k in META_KEYS:
        if k not in head:
            issues.append("元数据缺「%s」" % k)

    for n in REQUIRED_SECTIONS:
        if not re.search(r"^##\s*%d\." % n, raw, re.M):
            issues.append("缺章节 ## %d." % n)

    body = strip_code(raw)
    for m in PENDING_MARKERS:
        c = body.count(m)
        if c:
            issues.append("残留 %s ×%d" % (m, c))

    ph = [x for x in PLACEHOLDER_RE.findall(body) if not x.startswith("<http")]
    if ph:
        issues.append("未替换占位符 ×%d（首个 %s）" % (len(ph), ph[0]))

    feature = os.path.splitext(name)[0]
    for m in TODO_RE.finditer(raw):
        if m.group(1) != feature:
            issues.append("TODO 编号前缀不符：%s" % m.group(0))

    criteria = len(re.findall(r"^\|\s*\d+\s*\|", raw, re.M))
    return {
        "file": name,
        "feature": feature,
        "verdict": "正式" if not issues else "草稿",
        "issues": issues,
        "criteria_rows": criteria,
    }


def parse_index():
    rows = []
    if not os.path.exists(INDEX):
        return rows
    with io.open(INDEX, encoding="utf-8") as f:
        lines = f.read().split("\n")
    for i, line in enumerate(lines):
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) <= COL_STATUS:
            continue
        path_cell = cells[COL_PATH]
        if "features/" not in path_cell:
            continue
        rows.append({"line_no": i, "cells": cells, "path": path_cell})
    return rows


def main():
    _utf8_io()
    ap = argparse.ArgumentParser(description="特性档案结构校验（门禁 0）")
    ap.add_argument("--base", default=BASE, help="技能根目录（默认本脚本上一级），便于干跑测试")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--check", action="store_true", help="供钩子/CI 用")
    ap.add_argument("--fix-index", action="store_true", help="回写 _index.md 状态列")
    a = ap.parse_args()
    global FEATURES_DIR, INDEX
    FEATURES_DIR = os.path.join(a.base, "references", "features")
    INDEX = os.path.join(a.base, "references", "archive", "_index.md")

    results, exempt = [], []
    for p in sorted(glob.glob(os.path.join(FEATURES_DIR, "*.md"))):
        n = os.path.basename(p)
        if n.startswith("_"):
            exempt.append(n)
            continue
        results.append(lint_file(p))

    index_rows = parse_index()
    indexed = {}
    for r in index_rows:
        rest = r["path"].replace("`", "").strip()
        rest = rest.split("/")[-1]
        indexed[rest] = r

    problems = []
    for r in results:
        if r["verdict"] != "正式":
            problems.append("%s 判为草稿：%s" % (r["file"], "；".join(r["issues"])))
        row = indexed.get(r["file"])
        if row is None:
            problems.append("%s 未登记到 _index.md" % r["file"])
        elif row["cells"][COL_STATUS].strip("`") != r["verdict"]:
            problems.append(
                "%s 索引状态为 %s，实判 %s"
                % (r["file"], row["cells"][COL_STATUS], r["verdict"])
            )
    files_present = set(x["file"] for x in results) | set(exempt)
    for fn in indexed:
        if fn not in files_present:
            problems.append("索引登记了 %s 但文件不存在" % fn)

    if a.fix_index and index_rows:
        with io.open(INDEX, encoding="utf-8") as f:
            lines = f.read().split("\n")
        changed = 0
        by_file = {x["file"]: x["verdict"] for x in results}
        for r in index_rows:
            fn = r["path"].replace("`", "").strip().split("/")[-1]
            if fn not in by_file:
                continue
            cells = r["cells"]
            want = "`%s`" % by_file[fn]
            if cells[COL_STATUS] != want:
                cells[COL_STATUS] = want
                lines[r["line_no"]] = "| " + " | ".join(cells) + " |"
                changed += 1
        with io.open(INDEX, "w", encoding="utf-8", newline="") as f:
            f.write("\n".join(lines))
        print("_index.md 状态列更新 %d 处" % changed)

    if a.json:
        print(json.dumps({"results": results, "exempt": exempt, "problems": problems},
                         ensure_ascii=False, indent=2))
    else:
        print("| 档案 | 判定 | 判据行 | 缺口 |")
        print("| :--- | :--- | ---: | :--- |")
        for r in results:
            print("| %s | %s | %d | %s |" % (
                r["file"], r["verdict"], r["criteria_rows"],
                "；".join(r["issues"]) if r["issues"] else "—"))
        if exempt:
            print("\n跳过（下划线开头，非模板档案）：" + "、".join(exempt))
        print("\n门禁 0：" + ("全部正式" if not any(r["verdict"] != "正式" for r in results) else "存在草稿"))
        if problems:
            print("\n待处理：")
            for p in problems:
                print("  - " + p)

    if a.check:
        if any("索引" in p or "未登记" in p or "不存在" in p for p in problems):
            return 2
        if any(r["verdict"] != "正式" for r in results):
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
