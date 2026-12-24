# 原子操作库（Atoms）

> **设计前提**：读取操作日志、读 agent/vpp 日志、调用 Chrome DevTools MCP —— 这些都是**原子操作**：单一职责、有固定输入输出、可重复调用、可观测成败。
> **规则**：`SKILL.md` 的任何阶段都只能由本文件里的原子组合而成。需要新能力时，先在这里加原子，再去改流程——不允许在流程里塞一次性脚本。

## 通用约定

* **时间窗（window）**：所有采集类原子都接受 `window = (start, end)`，默认 `异常动作 ±2 分钟`。窗口为空或过宽都会毁掉定位结果。
* **对齐锚点**：`oplog_pull` 返回的 `time`（unix 秒）是唯一权威时间基准，其余日志按它换算。
* **一切留证**：每个原子返回的记录都要进报告，不能"看过了但没存"。
* **失败即降级**：原子失败不中断流程，记录失败原因并标注对置信度的影响（详见每个原子的「降级」栏）。

---

## 总览

| # | 原子 | 类型 | 一句话 | 服务于 |
| :--- | :--- | :--- | :--- | :--- |
| A1 | `oplog_pull` | 采集 | 拉操作日志，定位"用户到底点了什么" | 阶段 1、通用兜底 |
| A2 | `debug_toggle` | 控制 | 开/关 agent debug（60s 窗口） | 阶段 2 前置 |
| A3 | `api_call` | 触发 | 直接打设备 REST 接口 | 阶段 2 分支 B |
| A4 | `page_open` | 触发 | 打开/切换到目标页面 | 阶段 2 分支 A |
| A5 | `page_snapshot` | 采集 | 取 a11y 树与元素 uid | 阶段 2 分支 A |
| A6 | `page_act` | 触发 | 点击/填表/等待/弹窗 | 阶段 2 分支 A |
| A7 | `net_dump` | 采集 | 取网络请求列表与单条报文 | 断言 1/2 |
| A8 | `console_dump` | 采集 | 取 Console 消息 | 断言 1 |
| A9 | `log_window` | 采集 | 按时间窗 grep 指定日志 | 断言 3/4 |
| A10 | `log_tail` | 采集 | 实时跟日志（轮转安全） | 复现过程 |
| A11 | `vpp_rules` | 采集 | 数据面规则加载快照 | 断言 4 |
| A15 | `api_inventory` | 采集 | 从 nginx.log 自动聚合出接口清单 | 模式一建档 |
| A16 | `trace_policy_id` | 采集 | 解析 VPP trace pcap，取出会话命中的 policy_id 与节点链 | 断言 4（配置成不成、走没走引擎） |
| A12 | `diff` | 判定 | 比对两次采集的差异 | 断言 1/4 |
| A13 | `assert_scan` | 判定 | 按 4 断言逐跳扫描，锁首个失败 | 阶段 3 |
| A14 | `report_render` | 输出 | 按模板出报告 | 阶段 5 |

---

## 采集类

### A1 `oplog_pull`

* **目的**：用设备自己的记录还原操作序列，替代"凭记忆回溯"。
* **输入**：`page`（默认 1）、`size`（默认 40）、`timetype`（`24h`/`1h`）、可选 `window`
* **输出**：`[{time, message, operatoruser, operatorip, vsys, level, log_source, RepeatCount}]`
* **关键判断**：目标动作**找不到对应 message** → 该动作没到后端（直接指向前端/网关），这是最高价值的一条判据。
* **降级**：API 不可用（Token 过期/网络不通）→ 退回用户口述回溯，并在报告标注"操作序列未经验证"。
* **命令**：见 `evidence/device_access.md` §1。

### A2 `debug_toggle`

* **目的**：让 agent.log 输出事务级细节。不开 debug，日志里只有 info 轮询噪音。
* **输入**：`state`(true/false)、`lifeCycle`(秒，默认 60)
* **输出**：成功/失败；成功后必须在窗口内完成复现
* **硬约束**：**60 秒自动关**——顺序只能是"先开 → 再复现 → 再取日志"
* **作用域**：**只作用于 agent**。故障在 appmgr / snort / dpi 等独立进程时，开了不会产出该层的 debug 行
* **取证要求（门禁 2）**：记录两件事——开启时刻 `--debug-on-ts`（unix 秒，必须早于故障锚点且 ≤60s）与作用层 `--debug-scope`。开关晚于故障 = 没开；作用层不是 agent = 记缺口
* **降级**：无法开启 → 断言 3 的证据只剩接口返回，置信度降一档。
* **命令**：见 `evidence/device_access.md` §2。

### A9 `log_window`

* **目的**：在指定日志里取时间窗内的行，是所有"服务端证据"的来源。
* **输入**：`file`（`agent.log` / `vpp.log` / `nginx.log` / `snort.log` / `dpi.log` / `etcd.log` / `logserver.log` …）、`window`、`pattern`（可选，如 `error|panic|fail`）
* **输出**：带时间戳的原始行（保留原文，不做摘要）
* **注意**：`vpp.log` 多数行无时间戳，只能按"最后一次 rules loaded 出现在复现之前还是之后"判断——这种情形改用 A11。
* **窗口校验（门禁 2 硬性）**：命中行必须能解析出时间戳，且**至少一行落在锚点 ±120s 内**。文件里出现关键字不等于属于这次故障；无时间戳的行不算窗口内证据
* **覆盖要求（门禁 2 硬性）**：按 `device_logs.md` 的「现象→首查日志」逐份登记 `命中 / 为空 / 不可得`。只查主力日志就断言"没有相关日志"= 没查
* **「为空」要留证（门禁 2 硬性）**：写"为空"必须附该日志在窗口内的原始切片；脚本核对切片不含关键字、时间戳覆盖锚点 ±120s。无时间戳日志用 `--no-timestamp-log` 声明
* **降级**：日志已轮转（复现太久没取）→ 明说"现场已滚掉"，不猜测，并作为缺口申报。
* **命令**：见 `evidence/device_access.md` §3。

### A10 `log_tail`

* **目的**：复现进行中的实时观测（看某条 error 是否在点击瞬间出现）。
* **输入**：`file`、`duration`
* **输出**：增量行
* **注意**：必须 `tail -F`（软链 + 轮转），用 `-f` 轮转后会静默失效。

### A11 `vpp_rules`

* **目的**：判断配置**有没有真的落到数据面**——设备类 Bug 的关键终态判据。
* **输入**：无（或 `tail_n`，默认 20）
* **输出**：最近 N 条 `Loading rules from ... / N rules loaded` 记录 + 当前文件行数
* **用法**：**复现前后各取一次**，条数与内容变化 = 是否下发；无变化 = 下发链路断
* **降级**：`vpp.log` 已轮转 → 只能看复现后的结论，无法做前后对比，置信度降为"中"。
* **命令**：`grep -E "rules loaded|Loading rules" /var/log/device/vpp.log | tail -20`

### A4 `page_open` / A5 `page_snapshot` / A6 `page_act` / A7 `net_dump` / A8 `console_dump`

浏览器侧 5 个原子，对应 `chrome-devtools` MCP：

| 原子 | 工具 | 输入 | 输出 |
| :--- | :--- | :--- | :--- |
| `page_open` | `new_page` / `list_pages` + `select_page` | url | `pageId` |
| `page_snapshot` | `take_snapshot` | `pageId` | a11y 树 + 元素 `uid`（DOM 变化即失效） |
| `page_act` | `fill` / `fill_form` / `click` / `press_key` / `wait_for` / `handle_dialog` | `pageId` + `uid` + 值 | 操作结果 |
| `net_dump` | `list_network_requests` / `get_network_request` | `pageId`、`reqid` | 请求列表 / 单条 payload+response |
| `console_dump` | `list_console_messages` / `get_console_message` | `pageId`、`types` | 消息（可含堆栈） |

**调用纪律**：`page_act` 每次动作后立刻接一次 `net_dump` + `console_dump`；攒到最后一次性拉会混入轮询噪音。
**降级**：MCP 不可用 → 走 A3（HTTP 直连）或纯推演，并在报告标注"未取得运行时报文"。
**细节**：见 `evidence/chrome-devtools-playbook.md`。

### A16 `trace_policy_id`

* **目的**：回答"这条流量到底按哪条策略被检测的"——**判"配置了但不生效"最直接的一条证据**，比 `rules loaded` 条数强。
* **输入**：`<pcap 目录>/*.pcap`（模拟流量回放自动落的抓包）
* **关键事实**：这些 pcap 是 **VPP trace 转成的 pcap（linktype 280）**，`tcpdump` 读不了；里面**一条记录 = 一个 VPP 节点的报文快照**，不是"一个包"。节点数除以 ~20 才是包数量级。
* **输出**：
  * 节点链：出现 `memif-output` / `memif-tx` = 进过引擎；没出现 = 没进引擎
  * 会话跟踪里的 `policy_ids` / `policy_id` 字段：该会话命中的**策略配置 id**（不是规则引擎的规则集 id）
  * 五元组与 HTTP 原文（`IPV4: a -> b`、`Host:`、`POST /xxx`）
* **判读**：
  * policy_id 与预期策略 id 不一致 → **策略遮蔽**，去 `config/<策略模块>/v1/<优先级排序字段>` 看顺序、去 `<策略对象>/<id>` 看 `enable` 与规则集引用字段
  * 全程无 memif 节点 → 流量没进 IPS 引擎（部分路径，如 IPv6，就是这样）
* **降级**：只有真机回放才有这种 pcap；外部 TRex 打的流量没有，此时退回 `vppctl show interface` 计数 + `show session` 会话数。
* **命令**：见 `evidence/device_access.md` §4.2。

### A3 `api_call`

* **目的**：绕过界面直接打接口，验证"接口本身对不对"。
* **输入**：`method`、`path`、`body`、`headers`
* **输出**：HTTP 状态码 + 响应体 + 耗时
* **用途**：区分"前端没发/发错"与"后端处理错"——同一接口先用 A3 打通，再用 A4-A6 走界面，两者结果不一致即证明问题在前端。

### A15 `api_inventory`

* **目的**：不是"跑一次脚本"，而是**一次捕获会话**——用户操作 → agent 捕获并推断语义 → 汇总给用户确认。三阶段，缺任一阶段都不算捕获完成。
* **阶段 1 用户操作**：先记下开始时间与目标范围（哪个页面 / 哪个特性），让用户把流程完整走一遍。agent 全程**不打断、不逐条提问**。
* **阶段 2 捕获 + 语义推断**：
  * 用脚本聚合出本次新增的接口（按时间窗或 `--filter` 收窄）
  * 对每个写操作取响应体（`api_call` / `net_dump`），推断参数与返回字段含义
  * 用 `referer` 归到页面，用 `oplog_pull(A1)` 归到"用户做了什么"
  * 产出四列：**页面动作 ↔ 接口（Method+Path+参数）↔ 响应关键字段 ↔ 关联日志**
* **阶段 3 统计梳理 + 向用户确认**：把四列表格交给用户；agent 不确定的语义一律标 `[请确认]`，用户纠正后才落盘。**未确认的语义不写进档案。**
* **输入**：`nginx.log`（本地文件或 stdin）、可选 `filter/prefix/no-get/normalize/detail`
* **输出**：Markdown 表格 —— Method / Path / 参数名 / 调用次数 / 状态码分布 / referer（界面入口）
* **价值点**：`referer` 直接给出"这个接口是哪个页面调的"，等于自动补全"界面动作 ↔ 接口"的对应；`状态码分布` 能顺手发现 400/401 的隐蔽失败。
* **命令**：
  ```bash
  python scripts/api_inventory.py nginx.log --normalize
  python scripts/api_inventory.py nginx.log --prefix /api/v1/xxx --no-get --detail
  ssh root@$DEV_HOST "cat /var/log/device/nginx.log" | python scripts/api_inventory.py -
  ```
* **降级**：日志已轮转 / 被清空 → 退回按档案或用户口述逐条补，并在档案标 `[接口清单不完整]`。
* **Windows 坑**：Git Bash 会把 `--prefix /api/v1/<模块>` 这类参数改写成 `C:/Program Files/Git/api/v1/<模块>`，导致过滤结果为空。用 `MSYS_NO_PATHCONV=1` 前缀，或改用 `--filter <子串>`（子串匹配，不受影响）。

---

## 判定类

### A12 `diff`

* **目的**：把两次采集变成"有没有变化"的确定结论。
* **输入**：`before`、`after`（同一类型的两份采集结果）
* **输出**：`{changed: bool, delta: [...]}`
* **三种标准用法**：
  1. `net_dump` 前后 → 动作到底有没有产生请求
  2. `vpp_rules` 前后 → 配置到底有没有下发
  3. `log_window` 前后 → 有没有新增 error

### A13 `assert_scan`

* **目的**：把复现轨迹变成"首个异常跳点"。
* **输入**：`steps[]`（每步的 A7/A8/A9/A11 采集结果）
* **输出**：`{first_failure_step, failed_assertion, evidence}` 或 `{all_passed}`
* **执行规则**：按 Step 顺序，每步过 4 道断言，**第一个失败即停**，后续步骤不再判。
* **断言→原子映射**：

| 断言 | 依赖原子 | 通过条件 |
| :--- | :--- | :--- |
| 1 触发与可达 | A7 + A8 | 有新请求；无 JS 异常 |
| 2 请求与契约 | A7（payload） | 路径/方法/字段符合契约，无 `null`/`undefined` |
| 3 处理与落地 | A9(agent/etcd) | 接口成功；Agent 事务完成；etcd 有落库 |
| 4 生效与展现 | A11 + A12 + A9(引擎) | `rules loaded` 变化符合预期；界面/查询反映新状态 |

**断言 ↔ 层必须自洽**（门禁 3 硬校验）：合法组合见 `references/gates.md` §3，填错直接 `blocked`。

---

## 输出类

### A14 `report_render`

* **输入**：A13 的结论 + 各原子留存的证据 + 推测机制
* **输出**：`SKILL.md` 阶段 5 的固定模板（定界结论 / 大概原因 / 轨迹表 / 铁证 / 下一步）
* **要求**：每条结论后面必须能指到某个原子的输出；指不到的一律降级为"推测"。

---

## 组合范式

**定位模式（正式特性）**

```text
A1 oplog_pull        → 锁定动作条目，拿到时间锚点
A2 debug_toggle      → 开 60s 窗口
A4→A5→A6 (A7/A8 每步) → 界面复现（或 A3 API 直连）
A11 vpp_rules        → 取一次快照
A9 log_window ×N     → 按现象挑日志（device_logs.md 的映射表）
A12 diff             → 判定"有没有变化"
A13 assert_scan      → 锁首个失败跳点
A2 debug_toggle(off) → 关窗口
A14 report_render    → 出报告
```

**通用兜底（未建档）**：同一条链，只是 `A9` 的选日志依据来自 `features/_generic.md` 的通用断点表，且 A13 的"契约"一栏无基准，只能判"有没有"，不能判"对不对" → 置信度上限中。

**只做学习（建档）**：`A3`（逐个接口打通）+ `A1`（看用户真实操作序列）→ 落 `features/<feature>.md`，不触发 A13/A14。
