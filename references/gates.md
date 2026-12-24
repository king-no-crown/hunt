# 门禁权威定义（强门禁）

> **本文件是门禁规则的唯一权威。** 机械实现只有一个：`scripts/gate.py`。
> 旧的三态判定（通过 / 部分通过 / 未通过）与 `gate_guard.py` 已删除，不再有「部分通过」这种中间态。

---

## 0. 设计意图与常见假通过

> 本节承接从 `SKILL.md` 移出的展开说明：SKILL 只保留「要证明什么」，理由与踩坑记录放这里。

**为什么这么判**

| 规则 | 理由 |
| :--- | :--- |
| debug 必须 ≤ 锚点且差值 ≤60s | 开关只活 60 秒；晚于故障等于没开 |
| `--debug-scope` 非 agent 记缺口 | debug 只作用于 agent，app / engine 层不产出 debug 行 |
| 命中行必须落在锚点 ±120s | 日志里有旧报错，不等于这次故障的现场 |
| `为空` 必须附窗口切片 | 否则「忘了查」可以写成「为空」混过去 |
| `不可得` 记缺口 | 轮转是事实，但证据缺失必须让用户知道 |
| 断言绑定固定层 | 断言 1（前端没发请求）不可能落在 engine 层 |

**三种最常见的假通过**（实测踩过；清单版见 `SKILL.md` 的「Red Flags — STOP」）

1. 用 10:46:42 的 debug 记录证明 10:45:28 的故障 → 晚于锚点，blocked
2. 日志里有「在线安装失败」但属于别的时段 → 命中行不在 ±120s，blocked
3. 只查 `appmgr.log`，映射里的 `upgrade-api.log` / `upgrader.log` 没查 → 覆盖表缺行，blocked

**可补 / 不可补**

| 可事后补 | 不可补 |
| :--- | :--- |
| 现场现象、debug 重跑、未轮转日志、oplog 锚点 | 已滚掉的历史窗口 |
| 同接口报文、等长样本、检索记录 | 已轮转的层日志 |

## 1. 只有两态

| 状态 | 含义 | 后果 |
| :--- | :--- | :--- |
| `pass` | 所有可校验条件由脚本核对通过 | 允许进入下一阶段 / 允许结束本轮 |
| `blocked` | 任一条件不满足 | **禁止前进**；Stop 钩子 `exit 2` 强制返工 |

**没有「部分通过」。** 带缺口想放行，只有一条路：**用户本人明确说了「带缺口通过」**。
agent 必须把用户原话抄进 `--user-approved`，脚本把缺口清单哈希与该授权绑定：

* 原话少于 6 个字 → 拒绝（不许概括成「继续」「可以」）。
* 缺口清单任何一项发生变化 → 哈希不匹配，旧授权立即失效，必须重新取得用户原话。
* 每次授权写入 `.hunt/approvals.log`（时间、缺口、哈希、原话），可审计。

> **违反规则最常见的伪装**：把"证据已经够用了"当成"条件满足了"。脚本不读你的判断，只核对文件与字段。

---

## 2. 门禁：1 道前沿 + 4 道状态机

> 门禁 0 是档案前沿检查（`archive_lint.py`），不在 `gate.py` 的状态机里；门禁 1–4 才是脚本逐道卡的状态机。

### 门禁 0：建档（`archive_lint.py`）

档案必须判 `正式` 才能当完整档案用。三种状态的定义见 `references/archive/_index.md` §门禁 0。判 `草稿` / 未建档 → 定位模式走通用兜底，**置信度上限「中」**，且 `gate1_open` 必须用 `--archive-status 草稿` 如实申报（脚本自动记为缺口）。

### 门禁 1：开案（阶段 1 → 2）

脚本核对以下**全部**字段，缺一项就 `blocked`：

| 字段 | 校验 |
| :--- | :--- |
| `--device` | 非空 |
| `--time` | 非空（精确到分钟） |
| `--module` | 非空 |
| `--scenario` | 必须含 `->` / `→` / `=>`（`动作 -> 现象`） |
| `--expected` | 非空 |
| `--repro` | `必现` / `偶发` / `未知`；`未知` 自动记为缺口 |
| `--confirm-quote` | 非空且 ≥4 字：**用户对六项必须集的复述确认原话** |
| `--evidence` | 至少一条 |

**只有这两条放行路径**：全部齐 → `pass`；有缺口 + 用户原话授权 → `pass`（标注带缺口）。
门禁 1 不是 `pass` 时，PreToolUse 钩子拦截一切 `ssh / scp / curl / docker / nc / telnet` 与浏览器 MCP 工具。

### 门禁 2：复现（阶段 2 → 3）

| 字段 | 校验 |
| :--- | :--- |
| `--observation-source` | `现场重放` / `历史留存` 二选一 |
| `--debug-executed` | 明确 `yes` / `no`；`no` 自动记为缺口 |
| `--debug-evidence` | `yes` 时必填：操作日志条目或接口返回 |
| `--debug-on-ts` | `yes` 时必填，整数 unix 秒。必须 **≤ `--time-anchor`** 且差值 **≤ 60**；晚于故障或早于 60 秒生命周期 → **直接 `blocked`** |
| `--debug-scope` | `agent` / `app` / `other`。非 `agent` → 自动记缺口（开关不覆盖该故障层） |
| `--time-anchor` | 必须是 oplog 的 unix 秒整数；用替代来源 → `--time-anchor-alt` 并自动记缺口 |
| `--log-file` | 文件必须存在且非空（可多次） |
| `--log-grep` | 命中的行里**至少一行能解析出时间戳且落在锚点 ±120s**；零命中或命中行无时间戳/不在窗口 → **`blocked`** |
| `--log-coverage-file` | 必填，≥2 行，每行 6 列：`日志名｜已查｜窗口｜命中/为空/不可得｜命中行数｜本地证据文件`（第 2 列固定填「已查」）；格式错 → `blocked` |
| `--required-log` | 至少 2 条，取自 `device_logs.md` 的首查列；每一条都必须在覆盖表里登记，漏一条 → `blocked` |
| 覆盖表 `结果=命中` | 第 6 列必须是 `--log-file` 中的文件；对不上 → `blocked` |
| 覆盖表 `结果=为空` | 第 6 列必须是窗口切片，且：文件存在非空、**不含** `--log-grep`、至少一行时间戳落在锚点 ±120s；任一不满足 → `blocked` |
| `--no-timestamp-log` | 无时间戳日志（如 `vpp.log`）的显式豁免；只豁免窗口校验，仍要求切片存在且不含关键字 |
| 覆盖表 `结果=不可得` | 自动记为缺口（已轮转不是免检） |
| `--dataplane no` | 必须给 `--dataplane-basis`（为什么该故障不涉及数据面），否则 `blocked` |
| `--dataplane yes` | 必须给 `--vpp-before` / `--vpp-after`；两份内容完全相同 → 自动记缺口 |

### 门禁 3：定界（阶段 3 → 4）

| 字段 | 校验 |
| :--- | :--- |
| `--request-response-file` | 文件存在且非空 |
| `--response-keyword` | 至少 2 条，每条都必须出现在请求/响应文件中，否则 `blocked` |
| `--layer-log-file` + `--layer-log-pattern` | 模式必须命中；命中行**至少 1 行时间戳落在门禁 2 锚点 ±120s**，否则 `blocked` |
| `--layer` | 必填，`frontend/gateway/agent/app/engine/storage/other`；不填或非法 → `blocked` |
| `--layer agent` | 命中行必须出现 `xxx.go:数字`，否则 `blocked` |
| `--first-failure` 与 `--layer` | 必须自洽（见下表），否则 `blocked` |
| 时间对齐 | `--time-alignment` 或 `--time-alignment-file` 至少一个 |
| `--search-record-file` | 6 列覆盖表（`日志名｜已查｜窗口｜命中/为空/不可得｜命中行数｜证据文件`，第 2 列固定填「已查」），≥3 行；格式错 → `blocked` |
| `--search-log` | 至少 3 条，每条都要在检索记录中登记，漏一条 → `blocked` |
| 检索记录 `命中` 行 | 第 6 列文件必须真实存在，否则 `blocked` |
| 检索记录 `不可得` | 自动记为缺口 |

**断言 ↔ 层 合法组合**

| 断言 | 允许的层 |
| :--- | :--- |
| 1 触发与可达 | `frontend` |
| 2 请求与契约 | `frontend` / `gateway` |
| 3 处理与落地 | `agent` / `app` / `storage` / `gateway` |
| 4 生效与展现 | `engine` / `app` / `frontend` |

### 门禁 4：归属（阶段 4 → 5）

| 字段 | 校验 |
| :--- | :--- |
| `--owner` | `前端` / `Agent控制面` / `数据面` / `网关权限` / `环境前提` / `多层` |
| `--main-owner` | `多层` 时必填 |
| `--direct-evidence-file` | 文件存在且非空 |
| `--adjacent-evidence` | ≥2 条，每条 `层|已证正常的依据` |
| `--assertion` | 1 / 2 / 3 / 4 |

---

## 3. 交付物门禁（`check all` 额外核对）

`.hunt/report.md` 必须存在，章节结构以 `references/report_template.md` 为准；`gate.py check all` 会核对六个章节名与四道门禁各一行。

---

## 4. 命令

```bash
python scripts/gate.py init --case "策略保存后不生效"

python scripts/gate.py set gate1_open --device 10.x.x.x --time "2026-12-02 09:56:11" \
  --module "访问控制策略" --scenario "点保存 -> 策略不生效" --expected "策略生效" \
  --repro 必现 --confirm-quote "对，就是保存后没生效" \
  --feature <特性标识> --archive-status 正式 --evidence "SSH 连通"

python scripts/gate.py set gate2_repro --observation-source 历史留存 --debug-executed no \
  --time-anchor 1796234171 --log-file .hunt/evidence/gate2/agent.log \
  --log-grep "事务提交失败" --dataplane no \
  --dataplane-basis "该窗口 vpp.log 无规则加载" \
  --log-coverage-file .hunt/evidence/gate2/coverage.txt \
  --required-log agent.log --required-log nginx.log \
  --evidence "09:56:11-09:57:00 窗口"

# 上述命令因为 debug 缺口会 exit 2；用户明确同意后才执行：
python scripts/gate.py approve gate2_repro --quote "<用户原话>"

python scripts/gate.py check all     # 0 通过 / 2 阻断
python scripts/gate.py status        # 生成可贴进报告的表格
python scripts/gate.py reset --force # 仅用户要求时
```

**退出码**：`0` 通过；`1` 用法错误（参数/顺序/状态文件缺失）；`2` 门禁阻断。

---

## 5. 钩子挂载（强阻断）

| 事件 | 入口 | 行为 |
| :--- | :--- | :--- |
| `PreToolUse` | `gate.py hook pretool` | 门禁 1 未 pass 时拦截设备类工具（`ssh/scp/curl/docker/nc/telnet` 与浏览器 MCP），`exit 2` |
| `Stop` | `gate.py hook stop` | 四道状态机门禁或报告不全 → `exit 2`，stderr 逐条列出缺口，强制本轮继续返工 |

**作用域**：状态文件里记录了开案时的 `session_id`，钩子只对**这个会话**生效。别的会话、别的项目、以及超过 `HUNT_STATE_TTL_HOURS`（默认 8 小时）的陈旧状态，一律 `exit 0`，不影响其他工作。

**脚本自身故障一律放行**：状态文件损坏、读取异常、任何未捕获异常，都只往 stderr 打告警并 `exit 0`——门禁不能因为自己的 bug 锁死用户。

**语义门禁**（证据与结论是否自洽、有没有把推测写成结论、有没有伪造用户授权）无法脚本化，由 `SKILL.md` frontmatter 里的 `prompt` 类型钩子裁决：模型返回 `{"ok": false, "reason": ...}` 即视为未通过。

**配置位置**：`~/.claude/settings.json`（用户级，所有项目生效）。权威文件在 skill 目录，部署副本是 `~/.claude/skills/hunt-skill/`，改完必须同步。

### 5.1 钩子行为契约（人工验收）

改动 `gate.py` 的钩子逻辑后，逐条核对：

| # | 场景 | 期望 |
| :--- | :--- | :--- |
| 1 | 没有 `.hunt/gate-state.json` | `exit 0` |
| 2 | 钩子 `session_id` 与状态文件不一致 | `exit 0` |
| 3 | 状态文件损坏（非法 JSON） | stderr 告警 + `exit 0` |
| 4 | `updated_at` 超过 8 小时 | stderr 告警 + `exit 0` |
| 5 | 本会话 + 门禁 1 未过 + `curl` / `ssh` | `exit 2` |
| 6 | `stop_hook_active: true` | `exit 0` |

手工验证一条（第 2 条）：

```bash
export HUNT_STATE_DIR=/tmp/hunt-check/.hunt
echo '{"session_id":"other","tool_name":"Bash","tool_input":{"command":"curl http://x"}}' \
  | python scripts/gate.py hook pretool; echo "exit=$?"   # 期望 0
```

---

## 6. 判定纪律

1. **逐条对照**：脚本输出的每一条都是硬条件，没有"整体感觉够了"。
2. **不许绕过**：不接受跳过 `set` 直接 `check`、不接受手改状态文件、不接受用 `--user-approved` 填自己编的话。
3. **批准绑定**：授权只对当时那份缺口清单有效，清单变了就重来。
4. **卡住时的输出**：

```text
### ⛔ 门禁阻断，暂不出结论
* 卡在：门禁 X（<名称>）
* 缺口：<脚本 stderr 原文>
* 需要你：<要补的信息/动作，最多 3 条>
```
