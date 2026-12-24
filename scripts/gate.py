#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gate.py — hunt-skill 强门禁唯一实现（stdlib only，无第三方依赖）。

强门禁规则（与 references/gates.md 一致，本脚本是唯一机械实现）：
  1. 每道门禁只有两个终态：pass（通过） / blocked（阻断）。
     blocked 一律视为未通过，钩子 exit 2 强制返工。
  2. 带缺口想放行，只有一条路：用户本人明确说了"带缺口通过"。
     agent 必须把用户原话用 --user-approved 传进来，脚本绑定缺口清单哈希并落
     approvals.log；缺口一变，旧授权自动失效，必须重新取得用户原话。
  3. 门禁按顺序推进，前一道不是 pass，后一道拒绝写入。
  4. 可校验的内容一律由脚本核对真实文件与必填项，不采信口头描述。

用法：
  python gate.py init --case "策略保存后不生效"
  python gate.py set gate1_open --device 10.x.x.x --time "2026-12-02 09:56:11" \\
      --module "访问控制策略" --scenario "点保存 -> 策略不生效" --expected "策略生效" \\
      --repro 必现 --confirm-quote "对，就是保存后没生效" \\
      --feature <特性标识> --archive-status 正式 --evidence "ssh 连通"
  python gate.py set gate2_repro --observation-source 历史留存 --debug-executed no \\
      --time-anchor 1796... --log-file .hunt/evidence/gate2/agent.log \\
      --log-grep "事务提交失败" --dataplane no \\
      --dataplane-basis "该窗口 vpp.log 无规则加载" \\
      --log-coverage-file .hunt/evidence/gate2/coverage.txt \\
      --required-log agent.log --required-log nginx.log --evidence "..."
  python gate.py set gate3_scope --request-response-file .hunt/evidence/gate3/req_resp.txt \\
      --response-keyword "param error" --response-keyword "<关键字段>" \\
      --layer-log-file .hunt/evidence/gate3/agent.log --layer-log-pattern "事务提交失败" \\
      --layer app --time-alignment-file .hunt/evidence/gate3/align.txt \\
      --search-record-file .hunt/evidence/gate3/search.txt \\
      --search-log agent.log --search-log nginx.log --search-log etcd.log \\
      --first-failure 3 --evidence "..."
  python gate.py set gate4_owner --owner "Agent控制面" --direct-evidence-file ... \\
      --adjacent-evidence "前端|nginx 全 200 正确" --adjacent-evidence "数据面|不涉及" \\
      --assertion 3
  python gate.py approve gate2_repro --quote "这些缺口可以，继续"
  python gate.py check all
  python gate.py hook stop        # Stop 钩子入口（stdin 收 JSON）
  python gate.py hook pretool     # PreToolUse 钩子入口（stdin 收 JSON）
  python gate.py status           # 输出可贴进报告的 Markdown 表
  python gate.py reset --force    # 归档本次状态并清空（只允许用户要求时执行）

退出码：
  0  通过 / 钩子放行
  1  用户侧错误（状态文件缺失、顺序错误、参数缺失等）
  2  门禁阻断（含钩子拦截）——stderr 逐条列出缺什么
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import sys

GATES = ["gate1_open", "gate2_repro", "gate3_scope", "gate4_owner"]
GATE_CN = {
    "gate1_open": "门禁 1 开案",
    "gate2_repro": "门禁 2 复现",
    "gate3_scope": "门禁 3 定界",
    "gate4_owner": "门禁 4 归属",
}
STATE_NAME = "gate-state.json"
REPORT_NAME = "report.md"
EXIT_PASS, EXIT_USER, EXIT_BLOCK = 0, 1, 2

# 状态有效期（小时）。超过即视为陈旧案件，钩子不再拦截。
# 防止一份几个月前的半截状态永久生效、误伤后续所有会话。
TTL_HOURS = float(os.environ.get("HUNT_STATE_TTL_HOURS") or 8)

DEVICE_TOOL_PATTERNS = [
    r"^mcp__chrome-devtools__",
    r"^mcp__mcp-ssh-live__",
    r"^mcp__Claude_Browser__",
]
DEVICE_CMD_RE = re.compile(
    r"(^|[\s;&|])(ssh|scp|sftp|curl|docker|nc|telnet)\b|_hunt_ssh|paramiko|vppctl|etcdctl"
)

REQUIRED_REPORT_SECTIONS = [
    "门禁判定记录",
    "定界结论",
    "大概原因",
    "复现路径回放轨迹",
    "铁证",
    "下一步动作",
]


# ---------------------------------------------------------------- 基础设施

def _utf8_io():
    """Windows 下管道被钩子捕获时默认 GBK，钩子端按 UTF-8 读会乱码。"""
    for name in ("stdout", "stderr", "stdin"):
        s = getattr(sys, name, None)
        try:
            if s is not None and not s.isatty():
                s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def state_path(d):
    return os.path.join(d, STATE_NAME)


def load(d):
    p = state_path(d)
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:  # 状态文件损坏也必须阻断，不能静默放行
        return {"__broken__": str(e)}


def save(d, st):
    os.makedirs(d, exist_ok=True)
    st["updated_at"] = now()
    tmp = state_path(d) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=2)
    os.replace(tmp, state_path(d))


def gaps_hash(gaps):
    return hashlib.sha256(
        json.dumps(sorted(gaps), ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:16]


def err(msg):
    print(msg, file=sys.stderr)


def die(msg, code=EXIT_BLOCK):
    err(msg)
    sys.exit(code)


def file_ok(path, label, errs):
    """证据文件必须真实存在且非空。"""
    if not path:
        errs.append(f"{label} 未提供（--{label.replace('_', '-')}）")
        return False
    p = os.path.expanduser(path)
    if not os.path.isfile(p):
        errs.append(f"{label} 文件不存在：{path}")
        return False
    if os.path.getsize(p) == 0:
        errs.append(f"{label} 文件为空：{path}")
        return False
    return True


def read_text(path):
    try:
        with open(os.path.expanduser(path), encoding="utf-8", errors="replace") as f:
            return f.read()
    except Exception:
        return ""


def field(v, label, errs, minlen=1):
    if v is None or not str(v).strip() or len(str(v).strip()) < minlen:
        errs.append(f"缺少必填项 {label}")
        return ""
    return str(v).strip()


def first_valid_evidence(evidence, errs):
    if not evidence:
        errs.append("缺少 --evidence（至少要一条具体证据/检索记录）")


_MONTHS = {m: i for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
     "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}

_TS_PATTERNS = [
    # 2026-12-02 10:46:19 / 2026-12-02T10:46:19 / [2026-12-02 10:46:19]
    ("ymd", re.compile(r"(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2}):(\d{2})")),
    # 2026/12/02 10:46:19
    ("ymd", re.compile(r"(\d{4})/(\d{2})/(\d{2}) (\d{2}):(\d{2}):(\d{2})")),
    # nginx: 02/Dec/2026:10:46:43
    ("dmy", re.compile(r"(\d{2})/([A-Za-z]{3})/(\d{4}):(\d{2}):(\d{2}):(\d{2})")),
]


def parse_ts(line):
    """从一行日志里取本地时间戳；取不到返回 None（严格模式：取不到就不算窗口内证据）。"""
    for kind, pat in _TS_PATTERNS:
        m = pat.search(line)
        if not m:
            continue
        try:
            if kind == "ymd":
                y, mo, d, hh, mi, ss = (int(x) for x in m.groups())
            else:
                d, mon, y, hh, mi, ss = m.groups()
                mo = _MONTHS[mon[:3].title()]
                d, y, hh, mi, ss = int(d), int(y), int(hh), int(mi), int(ss)
            return datetime.datetime(y, mo, d, hh, mi, ss)
        except Exception:
            return None
    return None


def _parse_coverage(path, label, errs, gaps, log_paths=None, hit_file_must_exist=False,
                    empty_keyword=None, anchor_ts=None, no_ts_logs=None):
    """解析 6 列覆盖表：日志名|已查|窗口|命中/为空/不可得|命中行数|本地证据文件。

    返回 {日志名: 结果}。log_paths 给定时，命中行的证据文件必须属于该集合；
    hit_file_must_exist=True 时，命中行的证据文件必须真实存在。
    empty_keyword 给定时（仅门禁 2），「为空」行必须附窗口切片：文件存在、不含该关键字、
    且能证明覆盖锚点 ±120s（无时间戳日志须用 --no-timestamp-log 声明豁免）。
    """
    rows = {}
    if not path or not os.path.isfile(os.path.expanduser(path)):
        return rows
    no_ts_logs = no_ts_logs or set()
    lines = [ln for ln in read_text(path).splitlines() if ln.strip()]
    for i, ln in enumerate(lines, 1):
        parts = [p.strip() for p in ln.split("|")]
        if len(parts) != 6:
            errs.append(
                f"{label} 第 {i} 行必须是 6 列：日志名|已查|窗口|命中/为空/不可得|命中行数|本地证据文件"
            )
            continue
        name, state, win, result, hits, evfile = parts
        if not name:
            errs.append(f"{label} 第 {i} 行缺少日志名")
            continue
        if state != "已查":
            errs.append(f"{label} 第 {i} 行状态必须是「已查」：{ln}")
        if result not in ("命中", "为空", "不可得"):
            errs.append(f"{label} 第 {i} 行结果必须是 命中 / 为空 / 不可得：{ln}")
            continue
        if result == "不可得":
            gaps.append(f"必查日志不可得：{name}（窗口 {win}），该层证据缺失需用户确认")
        if result == "命中":
            if not evfile or evfile == "-":
                errs.append(f"{label} 第 {i} 行结果为命中，但第 6 列没给本地证据文件：{ln}")
            else:
                ep = os.path.abspath(os.path.expanduser(evfile))
                if log_paths is not None and ep not in log_paths:
                    errs.append(f"{label} 第 {i} 行的证据文件未出现在 --log-file 中：{evfile}")
                elif hit_file_must_exist and not os.path.isfile(ep):
                    errs.append(f"{label} 第 {i} 行的证据文件不存在：{evfile}")
        if result == "为空" and empty_keyword is not None:
            _check_empty_slice(
                name, win, evfile, ln, label, i, errs,
                empty_keyword, anchor_ts, no_ts_logs,
            )
        rows[name] = result
    return rows


def _check_empty_slice(name, win, evfile, ln, label, i, errs,
                       keyword, anchor_ts, no_ts_logs):
    """「为空」不能是免证断言：必须有该窗口的日志切片，且切片里确实没有关键字。"""
    if not evfile or evfile == "-":
        errs.append(
            f"{label} 第 {i} 行结果为「为空」，必须给第 6 列窗口切片证据"
            f"（该日志在 {win} 的原始片段，证明你确实查过这个窗口）：{ln}"
        )
        return
    ep = os.path.abspath(os.path.expanduser(evfile))
    if not os.path.isfile(ep) or os.path.getsize(ep) == 0:
        errs.append(f"{label} 第 {i} 行的窗口切片不存在或为空：{evfile}")
        return
    body = read_text(ep)
    if keyword and keyword in body:
        errs.append(
            f"{label} 第 {i} 行声称「为空」，但切片里含有关键字「{keyword}」：{evfile}"
            "（要么切片取错了窗口，要么这条不该判为空）"
        )
        return
    if anchor_ts is None or name in no_ts_logs:
        return
    anchor_dt = datetime.datetime.fromtimestamp(anchor_ts)
    for line in body.splitlines():
        ts = parse_ts(line)
        if ts and abs((ts - anchor_dt).total_seconds()) <= 120:
            return
    errs.append(
        f"{label} 第 {i} 行的切片无法证明覆盖故障窗口（没有落在锚点 ±120s 内的时间戳）：{evfile}；"
        "该日志若本身无时间戳，请用 --no-timestamp-log 显式声明豁免"
    )


def _gate2_anchor(a):
    """门禁 3 复用门禁 2 记录里的 oplog 锚点，避免两边各填一个时间。"""
    st = getattr(a, "_state", {}) or {}
    rec = ((st.get("gates") or {}).get("gate2_repro") or {})
    try:
        return int((rec.get("fields") or {}).get("time_anchor"))
    except Exception:
        return None


# ---------------------------------------------------------------- 各门禁校验
# 每个 build_* 返回 (fields 字典, 自动缺口列表, 校验错误列表)

def build_gate1(a):
    errs, gaps, f = [], [], {}
    f["device"] = field(a.device, "--device（设备地址）", errs)
    f["time"] = field(a.time, "--time（现象发生时间，精确到分钟）", errs)
    f["module"] = field(a.module, "--module（功能模块/页面）", errs)
    scenario = field(a.scenario, "--scenario（触发场景，格式：动作 -> 现象）", errs)
    if scenario and not re.search(r"->|→|=>", scenario):
        errs.append("--scenario 必须是「动作 -> 现象」格式，箭头是强制分隔符")
    f["scenario"] = scenario
    f["expected"] = field(a.expected, "--expected（期望表现）", errs)
    repro = field(a.repro, "--repro（复现频率：必须给出）", errs)
    if repro and repro not in ("必现", "偶发", "未知"):
        errs.append("--repro 只能是 必现 / 偶发 / 未知")
    if repro == "未知":
        gaps.append("复现频率未知")
    f["repro"] = repro
    quote = field(a.confirm_quote, "--confirm-quote（用户对六项必须集的复述确认原话）", errs, minlen=4)
    f["confirm_quote"] = quote
    f["feature"] = a.feature or "未指定"
    f["archive_status"] = a.archive_status or "未指定"
    if a.archive_status in ("草稿", "未建档", "未指定"):
        gaps.append(f"特性档案状态={f['archive_status']}（置信度上限「中」）")
    f["confidence_cap"] = "中" if gaps else "高"
    if a.feature and a.feature not in ("_generic", "未建档"):
        path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "references", "features", a.feature + ".md",
        )
        if not os.path.isfile(path):
            gaps.append(f"特性档案文件不存在：{path}")
    first_valid_evidence(a.evidence, errs)
    return f, gaps, errs


def build_gate2(a):
    errs, gaps, f = [], [], {}
    src = field(a.observation_source, "--observation-source（现场重放 / 历史留存）", errs)
    if src and src not in ("现场重放", "历史留存"):
        errs.append("--observation-source 只能是 现场重放 / 历史留存")
    f["observation_source"] = src

    # ---- 时间锚点（先算，debug 与日志窗口都要用它） ----
    anchor = field(a.time_anchor, "--time-anchor（操作日志 oplog 的 unix 秒）", errs)
    anchor_ts = None
    if anchor and not str(anchor).strip().isdigit():
        errs.append("--time-anchor 必须是 oplog 返回的 unix 秒整数")
    elif anchor:
        anchor_ts = int(anchor)
    f["time_anchor"] = anchor
    if a.time_anchor_alt:
        gaps.append(f"时间锚点非 oplog（替代来源：{a.time_anchor_alt}）")
    f["time_anchor_alt"] = a.time_anchor_alt or ""

    # ---- debug：必须真的覆盖故障时刻，且作用于该故障层 ----
    dbg = (a.debug_executed or "").strip().lower()
    if dbg not in ("yes", "no"):
        errs.append("--debug-executed 必须明确写 yes 或 no")
    f["debug_executed"] = dbg
    debug_on = None
    if dbg == "no":
        gaps.append("未执行 debug_toggle（agent.log 无事务级细节）")
    elif dbg == "yes":
        if not a.debug_evidence:
            errs.append("--debug-executed yes 时必须提供 --debug-evidence（操作日志条目或接口返回）")
        f["debug_evidence"] = a.debug_evidence or ""

        dts = str(a.debug_on_ts or "").strip()
        if not dts.isdigit():
            errs.append("--debug-executed yes 时必须给 --debug-on-ts（debug 开启时刻的 unix 秒，用于校验是否覆盖故障时刻）")
        else:
            debug_on = int(dts)
            f["debug_on_ts"] = debug_on

        scope = (a.debug_scope or "").strip().lower()
        if scope not in ("agent", "app", "other"):
            errs.append("--debug-scope 必须明确写 agent / app / other（debug 开关实际作用于哪个进程）")
        f["debug_scope"] = scope
        if scope and scope != "agent":
            gaps.append(f"debug 开关不覆盖本次故障所在层（只作用于 agent，本次故障在 {scope}）：开关本身有效，但对本层无日志产出")

        if debug_on is not None and anchor_ts is not None:
            lag = anchor_ts - debug_on
            if lag < 0:
                errs.append(
                    f"debug 未覆盖故障时刻：debug 开启于 {debug_on}，晚于故障锚点 {anchor_ts}（{abs(lag)}s 后），"
                    "该次故障不在 debug 窗口内"
                )
            elif lag > 60:
                errs.append(
                    f"debug 未覆盖故障时刻：debug 开启于 {debug_on}，早于故障锚点 {anchor_ts} 共 {lag}s，"
                    "已超过 60s 自动关闭周期"
                )

    # ---- 服务端日志：必须真实存在 ----
    logs = a.log_file or []
    if not logs:
        errs.append("缺少 --log-file（该层服务端日志，至少一份）")
    for i, lp in enumerate(logs, 1):
        file_ok(lp, f"log_file#{i}", errs)
    f["log_files"] = logs

    # ---- 命中必须落在故障时间窗内（±120s），只"文件里出现"不算 ----
    grep = field(a.log_grep, "--log-grep（在该窗口日志里必须命中的关键字）", errs)
    f["log_grep"] = grep
    if grep and logs:
        total_hits, in_window, no_ts = 0, 0, 0
        anchor_dt = datetime.datetime.fromtimestamp(anchor_ts) if anchor_ts else None
        for lp in logs:
            p = os.path.expanduser(lp)
            if not os.path.isfile(p):
                continue
            for line in read_text(p).splitlines():
                if grep not in line:
                    continue
                total_hits += 1
                ts = parse_ts(line)
                if ts is None:
                    no_ts += 1
                elif anchor_dt and abs((ts - anchor_dt).total_seconds()) <= 120:
                    in_window += 1
        f["log_grep_hits"] = total_hits
        f["log_grep_hits_in_window"] = in_window
        if total_hits == 0:
            errs.append(f"--log-grep 「{grep}」在所给日志中零命中：证据不在故障窗口内")
        elif in_window == 0:
            hint = "（其中 %d 行没有可解析时间戳）" % no_ts if no_ts else ""
            errs.append(
                f"--log-grep 「{grep}」的命中行不在故障时间窗（锚点 ±120s）内{hint}："
                "日志里出现该关键字不代表就是这次故障，请给出覆盖故障时刻的日志文件"
            )

    # ---- 必查日志逐份登记：命中 / 为空 / 不可得 ----
    cov = a.log_coverage_file
    cov_ok = file_ok(cov, "log_coverage_file", errs)
    f["log_coverage_file"] = cov or ""
    required = a.required_log or []
    if len(required) < 2:
        errs.append(
            "--required-log 至少 2 条：按 device_logs.md 的「现象→首查日志」映射列出本次必查日志，"
            "每份都要在覆盖表里登记结果"
        )
    log_paths = {os.path.abspath(os.path.expanduser(p)) for p in logs}
    no_ts_logs = {s.strip() for s in (a.no_timestamp_log or []) if str(s).strip()}
    f["no_timestamp_logs"] = sorted(no_ts_logs)
    rows = _parse_coverage(
        cov if cov_ok else None, "coverage", errs, gaps, log_paths=log_paths,
        empty_keyword=grep, anchor_ts=anchor_ts, no_ts_logs=no_ts_logs,
    ) if cov_ok else {}
    for name in required:
        if name not in rows:
            errs.append(
                f"--required-log 「{name}」未在 --log-coverage-file 中登记："
                "必查日志必须逐份写明 命中 / 为空 / 不可得，空着等于没查"
            )
    f["required_logs"] = required
    f["log_coverage"] = rows

    # ---- 数据面：声明不涉及也要给依据 ----
    dp = (a.dataplane or "no").strip().lower()
    f["dataplane"] = dp
    if dp == "yes":
        before_ok = file_ok(a.vpp_before, "vpp_before", errs)
        after_ok = file_ok(a.vpp_after, "vpp_after", errs)
        if before_ok and after_ok:
            if read_text(a.vpp_before) == read_text(a.vpp_after):
                gaps.append("数据面基线前后无差异（无法证明是否下发）")
            f["vpp_before"] = a.vpp_before
            f["vpp_after"] = a.vpp_after
    else:
        basis = (a.dataplane_basis or "").strip()
        if not basis:
            errs.append(
                "--dataplane no 时必须给 --dataplane-basis：说明为什么该故障不涉及数据面"
                "（如「安装链路不经过 VPP/snort，vpp.log 无对应规则加载」）"
            )
        f["dataplane_basis"] = basis

    first_valid_evidence(a.evidence, errs)
    return f, gaps, errs


_LAYERS = ("frontend", "gateway", "agent", "app", "engine", "storage", "other")
_ASSERTION_LAYERS = {
    "1": {"frontend"},
    "2": {"frontend", "gateway"},
    "3": {"agent", "app", "storage", "gateway"},
    "4": {"engine", "app", "frontend"},
}


def build_gate3(a):
    errs, gaps, f = [], [], {}

    # ---- 请求/响应原文：必须含关键字段，不是"有个文件就行" ----
    rr_ok = file_ok(a.request_response_file, "request_response_file", errs)
    f["request_response_file"] = a.request_response_file or ""
    kws = [k for k in (a.response_keyword or []) if str(k).strip()]
    if len(kws) < 2:
        errs.append("--response-keyword 至少 2 条：请求/响应体里必须出现的关键字段或关键文本，用来证明原文确实包含判定依据")
    if rr_ok:
        body = read_text(a.request_response_file)
        for kw in kws:
            if kw not in body:
                errs.append(f"--response-keyword 「{kw}」未出现在请求/响应文件中：该文件不包含这条判定依据")
    f["response_keywords"] = kws

    # ---- 该层日志：层必须声明，命中行必须落在故障时间窗 ----
    file_ok(a.layer_log_file, "layer_log_file", errs)
    f["layer_log_file"] = a.layer_log_file or ""
    pat = field(a.layer_log_pattern, "--layer-log-pattern（该层处理日志必须命中的关键字）", errs)
    f["layer_log_pattern"] = pat

    layer = (a.layer or "").strip().lower()
    if layer not in _LAYERS:
        errs.append(f"--layer 必填：声明该层证据属于哪一层，只能是 {' / '.join(_LAYERS)}")
    f["layer"] = layer

    anchor = _gate2_anchor(a)
    f["time_anchor"] = anchor
    if anchor is None:
        errs.append("门禁 3 需要门禁 2 的 time_anchor 做窗口校验，但门禁 2 记录里取不到")

    if pat and a.layer_log_file and os.path.isfile(os.path.expanduser(a.layer_log_file)):
        hits = [ln for ln in read_text(a.layer_log_file).splitlines() if pat in ln]
        if not hits:
            errs.append(f"--layer-log-pattern 「{pat}」在该层日志中零命中")
        else:
            f["layer_log_hits"] = len(hits)
            if layer == "agent" and not any(
                re.search(r"[\w./-]+\.go:\d+", ln) for ln in hits
            ):
                errs.append(
                    "agent 类日志的命中行必须带 file:line（源码定位），"
                    "否则无法证明是 agent 走到了这一步"
                )
            if anchor is not None:
                anchor_dt = datetime.datetime.fromtimestamp(anchor)
                in_window = 0
                no_ts = 0
                for ln in hits:
                    ts = parse_ts(ln)
                    if ts is None:
                        no_ts += 1
                    elif abs((ts - anchor_dt).total_seconds()) <= 120:
                        in_window += 1
                f["layer_log_hits_in_window"] = in_window
                if in_window == 0:
                    hint = f"（其中 {no_ts} 行没有可解析时间戳）" if no_ts else ""
                    errs.append(
                        f"--layer-log-pattern 的命中行不在故障时间窗（锚点 ±120s）内{hint}："
                        "该层日志必须证明处理发生在这次故障期间"
                    )

    # ---- 时间对齐 ----
    aligned = False
    if a.time_alignment_file:
        aligned = file_ok(a.time_alignment_file, "time_alignment_file", errs)
        f["time_alignment_file"] = a.time_alignment_file
    if a.time_alignment:
        f["time_alignment"] = a.time_alignment
        aligned = aligned or bool(a.time_alignment.strip())
    if not aligned:
        errs.append("缺少时间对齐说明（--time-alignment 或 --time-alignment-file）")

    # ---- 穷举检索记录：6 列覆盖表，逐份登记 ----
    sr_ok = file_ok(a.search_record_file, "search_record_file", errs)
    f["search_record_file"] = a.search_record_file or ""
    search_logs = [s for s in (a.search_log or []) if str(s).strip()]
    if len(search_logs) < 3:
        errs.append("--search-log 至少 3 条：穷举检索必须列出实际查过的每份日志")
    rows = _parse_coverage(
        a.search_record_file if sr_ok else None, "检索记录", errs, gaps,
        hit_file_must_exist=True,
    ) if sr_ok else {}
    if sr_ok and len(rows) < 3:
        errs.append("--search-record-file 至少 3 行（每份查过的日志一行）")
    for name in search_logs:
        if name not in rows:
            errs.append(
                f"--search-log 「{name}」未在检索记录中登记：查了要写命中/为空，"
                "轮转了写不可得，空着等于没查"
            )
    f["search_logs"] = search_logs
    f["search_record_rows"] = rows

    # ---- 断言编号：必须与失败层自洽 ----
    ff = str(a.first_failure or "").strip()
    if ff not in ("1", "2", "3", "4"):
        errs.append("--first-failure 必须是断言编号 1/2/3/4")
    elif layer in _LAYERS:
        allowed = _ASSERTION_LAYERS[ff]
        if layer not in allowed:
            errs.append(
                f"断言 {ff} 的首个失败点不可能落在 {layer} 层"
                f"（允许：{' / '.join(sorted(allowed))}）：先确认是哪道断言失败，再定层"
            )
    f["first_failure"] = ff

    first_valid_evidence(a.evidence, errs)
    return f, gaps, errs


def build_gate4(a):
    errs, gaps, f = [], [], {}
    owner = field(a.owner, "--owner（归属层）", errs)
    allowed = ("前端", "Agent控制面", "数据面", "网关权限", "环境前提", "多层")
    if owner and owner not in allowed:
        errs.append(f"--owner 只能是 {' / '.join(allowed)}")
    f["owner"] = owner
    if owner == "多层":
        f["main_owner"] = field(a.main_owner, "--main-owner（多层时必须指明主责）", errs)
    else:
        f["main_owner"] = owner

    file_ok(a.direct_evidence_file, "direct_evidence_file", errs)
    f["direct_evidence_file"] = a.direct_evidence_file or ""

    adj = a.adjacent_evidence or []
    if len(adj) < 2:
        errs.append("--adjacent-evidence 至少 2 条（格式「层|已证正常的依据」）")
    for i, item in enumerate(adj, 1):
        if "|" not in item:
            errs.append(f"--adjacent-evidence 第 {i} 条必须写成「层|依据」")
    f["adjacent_evidence"] = adj

    assertion = str(a.assertion or "").strip()
    if assertion not in ("1", "2", "3", "4"):
        errs.append("--assertion 必须是 1/2/3/4（对应四道断言）")
    f["assertion"] = assertion

    first_valid_evidence(a.evidence, errs)
    return f, gaps, errs


BUILDERS = {
    "gate1_open": build_gate1,
    "gate2_repro": build_gate2,
    "gate3_scope": build_gate3,
    "gate4_owner": build_gate4,
}


# ---------------------------------------------------------------- 状态与判定

def gate_pass(st, name):
    rec = (st.get("gates") or {}).get(name)
    return bool(rec) and rec.get("status") == "pass"


def check_order(st, name):
    idx = GATES.index(name)
    for prev in GATES[:idx]:
        if not gate_pass(st, prev):
            rec = (st.get("gates") or {}).get(prev) or {}
            why = "未记录" if not rec else "阻断"
            return False, f"前置 {GATE_CN[prev]} 未通过（{why}）"
    return True, ""


def report_problems(d, path=None):
    p = path or os.path.join(d, REPORT_NAME)
    if not os.path.isfile(p):
        return [f"交付物不存在：{p}（阶段 5 报告未产出）"]
    text = read_text(p)
    probs = [f"报告缺少章节「{s}」" for s in REQUIRED_REPORT_SECTIONS if s not in text]
    for g in GATES:
        if GATE_CN[g] not in text:
            probs.append(f"报告「门禁判定记录」缺少 {GATE_CN[g]} 一行")
    return probs


# ---------------------------------------------------------------- 命令

PENDING_NAME = "pending-question.json"


def _pending_path(d):
    return os.path.join(d, PENDING_NAME)


def cmd_ask(a):
    """门禁未通过、但必须停下来问用户时使用。

    它不改变任何门禁判定，只在 .hunt/ 留一条可审计记录；Stop 钩子看到它
    才允许结束本轮，否则一律 exit 2。任何一次 set 都会清掉它。
    """
    st = load(a.dir)
    if st is None:
        die("[gate] 没有状态文件，先 init", EXIT_USER)
    reason = (a.reason or "").strip()
    if len(reason) < 4:
        die("[gate] --reason 至少 4 个字，写清楚在等用户补什么", EXIT_USER)
    os.makedirs(a.dir, exist_ok=True)
    with open(_pending_path(a.dir), "w", encoding="utf-8") as f:
        json.dump({"at": now(), "reason": reason}, f, ensure_ascii=False)
    print(f"[gate] 已登记「等待用户答复」：{reason}（门禁判定未变，仍为 blocked）")
    return EXIT_PASS


def _pending(d):
    p = _pending_path(d)
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"at": "", "reason": "（记录损坏）"}


def cmd_init(a):
    exist = load(a.dir)
    if exist is not None:
        owner = str(exist.get("session_id") or "") if isinstance(exist, dict) else ""
        cur = _env_session()
        if owner and cur and owner != cur:
            die(f"[gate] 该目录已有另一个会话在办案件（session {owner[:8]}…）。\n"
                f"       接管请先 reset --force；不要在同一目录并发开案。", EXIT_USER)
        die(f"[gate] 已存在状态文件 {state_path(a.dir)}；重开请先 reset --force", EXIT_USER)
    st = {
        "case": a.case,
        "session_id": _env_session(),
        "created_at": now(),
        "updated_at": "",
        "gates": {},
    }
    save(a.dir, st)
    print(f"[gate] 已开案：{a.case}")
    print(f"[gate] 强门禁已启用：gate1_open → gate2_repro → gate3_scope → gate4_owner")
    print(f"[gate] 作用域：仅本会话（{(_env_session() or '未识别，首次钩子调用时认领')[:16]}…），"
          f"有效期 {TTL_HOURS:g} 小时")
    return EXIT_PASS


def cmd_set(a):
    st = load(a.dir)
    if st is None:
        die("[gate] 没有状态文件，先 init", EXIT_USER)
    ok, why = check_order(st, a.gate)
    if not ok:
        die(f"[gate] 拒绝写入：{why}", EXIT_USER)

    a._state = st   # 门禁 3 复用门禁 2 的 time_anchor 做窗口校验
    fields, gaps, errs = BUILDERS[a.gate](a)
    gaps = list(dict.fromkeys(gaps + list(a.gap or [])))

    if errs:
        # 结构缺项：这次连 blocked 记录都不该算数，直接阻断并说明
        err("【门禁阻断】" + GATE_CN[a.gate] + " 必填项不完整：")
        for i, e in enumerate(errs, 1):
            err(f"  {i}. {e}")
        err("修正后重新 set；不要用 --user-approved 绕过必填项。")
        return EXIT_BLOCK

    approval = None
    status = "pass"
    if gaps:
        quote = (a.user_approved or "").strip()
        if not quote:
            status = "blocked"
        else:
            if len(quote) < 6:
                die("[gate] --user-approved 必须抄录用户原话（至少 6 个字），不接受概括", EXIT_USER)
            approval = {"quote": quote, "at": now(), "gaps_hash": gaps_hash(gaps)}
            status = "pass"

    rec = {
        "status": status,
        "fields": fields,
        "evidence": a.evidence or [],
        "gaps": gaps,
        "gaps_hash": gaps_hash(gaps) if gaps else "",
        "approval": approval,
        "set_at": now(),
    }
    st["gates"][a.gate] = rec
    save(a.dir, st)
    try:                       # 门禁状态一更新，就说明答复已落地，清掉等待标记
        os.remove(_pending_path(a.dir))
    except OSError:
        pass

    if status == "pass" and approval:
        log_approval(a.dir, a.gate, gaps, approval)
        print(f"[gate] {GATE_CN[a.gate]} = pass（经用户批准带缺口推进，缺口已绑定 {approval['gaps_hash']}）")
        return EXIT_PASS
    if status == "pass":
        print(f"[gate] {GATE_CN[a.gate]} = pass")
        return EXIT_PASS

    err(f"【门禁阻断】{GATE_CN[a.gate]} 存在 {len(gaps)} 个缺口，未取得用户授权：")
    for i, g in enumerate(gaps, 1):
        err(f"  {i}. {g}")
    err("补齐缺口，或取得用户本人原话后用：python scripts/gate.py set <gate> ... --user-approved \"<用户原话>\"")
    return EXIT_BLOCK


def log_approval(d, gate, gaps, approval):
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, "approvals.log")
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps({
            "at": approval["at"], "gate": gate, "gaps": gaps,
            "gaps_hash": approval["gaps_hash"], "user_quote": approval["quote"],
        }, ensure_ascii=False) + "\n")


def cmd_approve(a):
    """用户明确同意带缺口通过时，把授权重新绑定到当前缺口清单。"""
    st = load(a.dir)
    if st is None:
        die("[gate] 没有状态文件", EXIT_USER)
    rec = (st.get("gates") or {}).get(a.gate)
    if not rec:
        die(f"[gate] {GATE_CN[a.gate]} 还没有记录，先 set", EXIT_USER)
    if not rec.get("gaps"):
        print(f"[gate] {GATE_CN[a.gate]} 没有缺口，无需授权")
        return EXIT_PASS
    quote = (a.quote or "").strip()
    if len(quote) < 6:
        die("[gate] --quote 必须抄录用户原话（至少 6 个字）", EXIT_USER)
    h = gaps_hash(rec["gaps"])
    rec["status"] = "pass"
    rec["approval"] = {"quote": quote, "at": now(), "gaps_hash": h}
    save(a.dir, st)
    log_approval(a.dir, a.gate, rec["gaps"], rec["approval"])
    print(f"[gate] {GATE_CN[a.gate]} 已按用户原话放行，缺口清单哈希 {h}")
    return EXIT_PASS


def cmd_check(a):
    st = load(a.dir)
    if st is None:
        if a.hook:
            return EXIT_PASS          # 没开案，钩子不管
        die("[gate] 没有状态文件：本次未走 hunt-skill 流程", EXIT_USER)
    if "__broken__" in st:
        die(f"[gate] 状态文件损坏：{st['__broken__']}", EXIT_BLOCK)

    names = GATES if a.gate == "all" else [a.gate]
    problems = []
    for n in names:
        ok, why = check_order(st, n) if a.gate == "all" else (True, "")
        if not ok:
            problems.append(f"{GATE_CN[n]}：{why}")
            continue
        rec = (st.get("gates") or {}).get(n)
        if not rec:
            problems.append(f"{GATE_CN[n]}：未记录")
        elif rec.get("status") != "pass":
            gs = "；".join(rec.get("gaps") or []) or "见状态文件"
            problems.append(f"{GATE_CN[n]}：blocked（缺口：{gs}）")
        elif rec.get("gaps") and not (rec.get("approval") or {}).get("gaps_hash") == gaps_hash(rec["gaps"]):
            problems.append(f"{GATE_CN[n]}：缺口清单已变化，原授权失效，须重新取得用户原话")

    if a.gate == "all":
        problems += report_problems(a.dir, a.report)

    if problems:
        err("【门禁阻断】未通过，禁止出结论 / 结束本轮：")
        for i, p in enumerate(problems, 1):
            err(f"  {i}. {p}")
        err(f"状态文件：{state_path(a.dir)}；逐条补齐后重跑 python scripts/gate.py check all")
        return EXIT_BLOCK
    if not a.hook:
        print("[gate] 全部门禁通过")
    return EXIT_PASS


def cmd_status(a):
    st = load(a.dir)
    if st is None:
        print("（没有门禁记录，说明本次未走 hunt-skill 流程）")
        return EXIT_PASS
    print("| 门禁 | 判定 | 依据 / 缺口 |")
    print("| :--- | :--- | :--- |")
    for n in GATES:
        rec = (st.get("gates") or {}).get(n)
        if not rec:
            print(f"| {GATE_CN[n]} | 未记录 | — |")
            continue
        ok = rec.get("status") == "pass"
        v = "通过"
        if ok and rec.get("gaps"):
            v = f"通过（用户批准带缺口：{rec['approval']['quote']}）"
        detail = "；".join(rec.get("evidence") or [])
        if rec.get("gaps"):
            detail += "；缺口：" + "；".join(rec["gaps"])
        print(f"| {GATE_CN[n]} | {'✅ ' + v if ok else '⛔ 阻断'} | {detail or '—'} |")
    return EXIT_PASS


def cmd_reset(a):
    st = load(a.dir)
    if st is None:
        print("[gate] 没有状态文件")
        return EXIT_PASS
    if not a.force:
        die("[gate] reset 会清空门禁状态，必须加 --force（仅用户明确要求时执行）", EXIT_USER)
    os.makedirs(os.path.join(a.dir, "archive"), exist_ok=True)
    dst = os.path.join(a.dir, "archive", f"gate-state-{datetime.datetime.now():%Y%m%d-%H%M%S}.json")
    os.replace(state_path(a.dir), dst)
    print(f"[gate] 已归档到 {dst}，门禁恢复未开案状态")
    return EXIT_PASS


# ---------------------------------------------------------------- 钩子

def _read_hook_input():
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return {}
        raw = sys.stdin.read()
        return json.loads(raw) if raw.strip() else {}
    except Exception:
        return {}


def _project_dir():
    return os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()


def _state_dir():
    d = os.environ.get("HUNT_STATE_DIR")
    if d:
        return d
    return os.path.join(_project_dir(), ".hunt")


def _env_session():
    """当前 Claude Code 会话号；拿不到就返回空串。"""
    return (os.environ.get("CLAUDE_CODE_SESSION_ID") or "").strip()


def _state_age_hours(st):
    """状态最后更新距今多少小时；时间缺失或非法返回 None（按新鲜处理）。"""
    ts = str(st.get("updated_at") or st.get("created_at") or "").strip()
    if not ts:
        return None
    try:
        t = datetime.datetime.fromisoformat(ts)
    except (ValueError, TypeError):
        return None
    return (datetime.datetime.now() - t).total_seconds() / 3600.0


def cmd_hook(a):
    """钩子入口。门禁脚本自身出任何问题都必须放行——不能因为它锁死用户。"""
    try:
        return _hook_body(a)
    except BaseException as e:      # noqa: BLE001  钩子里任何异常都按放行处理
        err(f"[gate] 门禁脚本异常，本次放行：{type(e).__name__}: {e}")
        return EXIT_PASS


def _hook_body(a):
    data = _read_hook_input()
    d = _state_dir()
    try:
        st = load(d)
    except BaseException as e:      # noqa: BLE001
        err(f"[gate] 状态文件读取异常，本次放行：{e}")
        return EXIT_PASS
    if st is None:
        return EXIT_PASS
    if not isinstance(st, dict) or "__broken__" in st:
        why = st.get("__broken__") if isinstance(st, dict) else "顶层不是对象"
        err(f"[gate] 状态文件损坏，本次放行门禁校验：{why}")
        err(f"[gate] 修复：python scripts/gate.py reset --force （{state_path(d)}）")
        return EXIT_PASS

    # ── 作用域：只管开过案的那个会话 ──────────────────────────────
    hook_sid = str(data.get("session_id") or "").strip()
    owner = str(st.get("session_id") or "").strip()
    if not owner and hook_sid:
        # 旧格式状态没有会话号：由第一个看到的会话认领，之后只认它
        st["session_id"] = hook_sid
        try:
            save(d, st)
        except OSError:
            pass
        owner = hook_sid
    if owner and hook_sid and owner != hook_sid:
        return EXIT_PASS            # 别的会话：完全不归它管
    if owner and not hook_sid:
        return EXIT_PASS            # 钩子没给会话号：宁可不拦，避免误伤

    # ── 有效期：陈旧案件自动失效 ──────────────────────────────────
    age = _state_age_hours(st)
    if age is not None and age > TTL_HOURS:
        err(f"[gate] 状态已过期（{age:.1f} 小时 > {TTL_HOURS:g} 小时），本次不拦；"
            f"如仍需门禁请重新 init")
        return EXIT_PASS

    if a.mode == "stop":
        # 官方防死循环：上一轮已经因为 Stop 钩子继续过 → 直接放行
        if data.get("stop_hook_active"):
            return EXIT_PASS
        # 正在等用户答复（ask 登记过）→ 允许结束本轮，门禁判定不变
        pend = _pending(d)
        if pend:
            err(f"【门禁未通过】仍在等待用户答复：{pend.get('reason', '')}")
            err("答复到达后继续补门禁；带缺口放行必须有用户原话授权。")
            return EXIT_PASS
        # 防死循环兜底：连续阻断 3 次后放行，但留下醒目记录交由人处理
        # 计数器按会话隔离，避免多个会话互相凑数
        counter = os.path.join(d, f".hook-blocks-{(owner or 'default')[:12]}")
        tries = 0
        try:
            if os.path.exists(counter):
                tries = int((read_text(counter) or "0").strip() or "0")
        except (OSError, ValueError):
            tries = 0
        problems = []
        for n in GATES:
            ok, why = check_order(st, n)
            if not ok:
                problems.append(f"{GATE_CN[n]}：{why}")
                continue
            rec = st["gates"].get(n)
            if not rec or rec.get("status") != "pass":
                gs = "；".join((rec or {}).get("gaps") or []) or "未记录"
                problems.append(f"{GATE_CN[n]}：blocked（缺口：{gs}）")
        problems += report_problems(d)
        if not problems:
            try:
                os.remove(counter)
            except OSError:
                pass
            return EXIT_PASS
        if tries >= 3:
            try:
                if os.path.exists(counter):
                    os.remove(counter)
            except OSError:
                pass
            err("【门禁】已连续阻断 3 次，本轮放行；本次结论视为『未通过门禁』，报告中禁止写归属结论。")
            return EXIT_PASS
        try:
            with open(counter, "w") as f:
                f.write(str(tries + 1))
        except OSError:
            pass
        err("【门禁阻断】hunt-skill 强门禁未通过，禁止结束本轮：")
        for i, p in enumerate(problems, 1):
            err(f"  {i}. {p}")
        err("补齐证据并重跑 python scripts/gate.py set ... 后再结束；带缺口放行必须有用户原话授权。")
        return EXIT_BLOCK

    # pretool：门禁 1 未通过时禁止一切设备类工具
    tool = str(data.get("tool_name") or "")
    cmdline = ""
    ti = data.get("tool_input") or {}
    if isinstance(ti, dict):
        cmdline = str(ti.get("command") or ti.get("url") or "")
    if "gate.py" in cmdline:
        return EXIT_PASS
    if gate_pass(st, "gate1_open"):
        return EXIT_PASS
    is_device_tool = any(re.search(p, tool) for p in DEVICE_TOOL_PATTERNS)
    is_device_cmd = bool(DEVICE_CMD_RE.search(cmdline))
    if is_device_tool or is_device_cmd:
        err("【门禁阻断】门禁 1 开案未通过，禁止调用设备类工具（ssh/curl/docker/浏览器）。")
        err("先把六项必须集 + 用户复述确认写入 gate1_open，再取证。")
        return EXIT_BLOCK
    return EXIT_PASS


# ---------------------------------------------------------------- 入口

def main():
    _utf8_io()
    ap = argparse.ArgumentParser(description="hunt-skill 强门禁")
    ap.add_argument("--dir", default=None, help="状态目录，默认 $CLAUDE_PROJECT_DIR/.hunt")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init"); p.add_argument("--case", required=True); p.set_defaults(f=cmd_init)

    p = sub.add_parser("set")
    p.add_argument("gate", choices=GATES)
    p.add_argument("--evidence", action="append")
    p.add_argument("--gap", action="append")
    p.add_argument("--user-approved", default="")
    # gate1
    p.add_argument("--device"); p.add_argument("--time"); p.add_argument("--module")
    p.add_argument("--scenario"); p.add_argument("--expected"); p.add_argument("--repro")
    p.add_argument("--confirm-quote")
    p.add_argument("--feature"); p.add_argument("--archive-status")
    # gate2
    p.add_argument("--observation-source"); p.add_argument("--debug-executed")
    p.add_argument("--debug-evidence"); p.add_argument("--debug-on-ts")
    p.add_argument("--debug-scope"); p.add_argument("--time-anchor")
    p.add_argument("--time-anchor-alt"); p.add_argument("--log-file", action="append")
    p.add_argument("--log-grep"); p.add_argument("--log-coverage-file")
    p.add_argument("--required-log", action="append"); p.add_argument("--dataplane")
    p.add_argument("--no-timestamp-log", action="append")
    p.add_argument("--dataplane-basis")
    p.add_argument("--vpp-before"); p.add_argument("--vpp-after")
    # gate3
    p.add_argument("--request-response-file"); p.add_argument("--response-keyword", action="append")
    p.add_argument("--layer-log-file")
    p.add_argument("--layer-log-pattern"); p.add_argument("--layer")
    p.add_argument("--time-alignment"); p.add_argument("--time-alignment-file")
    p.add_argument("--search-record-file"); p.add_argument("--search-log", action="append")
    p.add_argument("--first-failure")
    # gate4
    p.add_argument("--owner"); p.add_argument("--main-owner")
    p.add_argument("--direct-evidence-file"); p.add_argument("--adjacent-evidence", action="append")
    p.add_argument("--assertion")
    p.set_defaults(f=cmd_set)

    p = sub.add_parser("approve")
    p.add_argument("gate", choices=GATES); p.add_argument("--quote", required=True)
    p.set_defaults(f=cmd_approve)

    p = sub.add_parser("check")
    p.add_argument("gate", choices=GATES + ["all"])
    p.add_argument("--hook", action="store_true")
    p.add_argument("--report", default=None)
    p.set_defaults(f=cmd_check)

    p = sub.add_parser("status"); p.set_defaults(f=cmd_status)
    p = sub.add_parser("ask")
    p.add_argument("--reason", required=True, help="在等用户补什么（≥4 字）")
    p.set_defaults(f=cmd_ask)
    p = sub.add_parser("reset"); p.add_argument("--force", action="store_true"); p.set_defaults(f=cmd_reset)

    p = sub.add_parser("hook"); p.add_argument("mode", choices=["stop", "pretool"]); p.set_defaults(f=cmd_hook)

    a = ap.parse_args()
    if a.dir is None:
        a.dir = _state_dir()
    sys.exit(a.f(a))


if __name__ == "__main__":
    main()
