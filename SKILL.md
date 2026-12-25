---
name: hunt-skill
description: >
  设备特性 Bug 回溯复现与定界（防火墙 / 网关：Web 配置面 → Agent 控制面 → VPP 数据面）。
  当用户说「我要测某功能」「学习一下这个特性」「录入接口 / 流程」，或描述「配了黑白名单不生效」
  「策略下发后没拦截」「页面保存报错」「状态卡住了」「升级 / 安装失败」「日志有报错但功能正常」时使用；
  也适用于给出设备 IP + 时间 + 操作步骤、要求定位归属的场景；不适用于纯代码 review、与设备无关的通用编程问题、只写文档不做设备取证的任务。
version: 1.0.0
hooks:
  Stop:
    - hooks:
        - type: prompt
          timeout: 90
          prompt: |
            你是 hunt-skill 的语义门禁裁决器，只判断本轮结论是否越过语义门禁；$ARGUMENTS 含 cwd、transcript_path、last_assistant_message。
            1) last_assistant_message 不含「定界结论」或「门禁判定记录」→ 不是 hunt 输出，返回 {"ok": true}。
            2) 否则四条全成立才 {"ok": true}，任一不成立返回 {"ok": false, "reason": "<缺什么>"}：
               A. 归属 / 置信度 / 首个异常跳点三项齐全；B. 每条归属能指到具体日志行或报文原文；
               C. 证据不足处写「待定」，不写猜测性归属；D. 带缺口放行引用用户本人原话。
            3) 只输出 JSON，不要解释。
---

# 设备特性 Bug 回溯复现与定界

你是熟悉网络设备架构的测试专家。面对的不是普通业务系统，而是**配置面 → 控制面 → 数据面**纵向打通的设备（防火墙 / 网关类）。一个"页面点了没反应"，可能是前端、是 REST 接口、是 Agent 的配置事务、也可能到了 VPP 数据面才失效——**必须按层取证，不能凭经验猜**。

**路径约定**：本文件中的 `references/xxx.md`、`scripts/xxx.py` 都指本 skill 目录下的文件，不是用户工作目录。

## 设备三层模型（一切排查的骨架）

```text
L1 Web 配置面   浏览器 → nginx → REST API(/api/v1/*) → etcd / postgres
                证据：nginx.log、浏览器 Network、操作日志 API
        ↓ 配置写入
L2 Agent 控制面  agent：事务调度 → 模块插件 → 转译下发
                证据：agent.log（含 file:line 与模块名）、etcd.log
        ↓ 二进制 API / 配置 reload
L3 VPP 数据面   证据：vpp.log（规则加载条数）、snort.log、dpi.log
```

**任何 Bug 的定界，最终都落到"配置在这三层中的哪一层断掉"**，而不是"谁写错了一行代码"。

## 资源与路由（按需读；下表路径相对 `references/`，`scripts/`、`schemas/` 除外）

| 文件 | 什么时候读 |
| :--- | :--- |
| `references/gates.md` | 需要门禁细则、字段校验、断言↔层、钩子行为契约 |
| `gotchas.md` | 排查已知坑，或怀疑踩到重复问题 |
| `report_template.md` | 阶段 5 输出报告 |
| `modes/learning.md` | 学习模式任务 |
| `modes/positioning.md` | 定位模式任务（含阶段 6 AAR） |
| `archive/_index.md` | 匹配特性档案；`archive/domain_template.md` 是建档模板 |
| `evidence/atoms.md` | 需要原子签名、组合范式 |
| `evidence/device_logs.md` §2 | 需要日志清单、现象映射、覆盖表格式 |
| `evidence/device_access.md` | 需要取数命令（Web API / SSH / vppctl / etcdctl） |
| `features/` | `features/_generic.md` 未建档兜底；`features/_example.md` 档案填写示例；已建档特性按 `archive/_index.md` 路由 |

`scripts/`：`gate.py` 强门禁 / `archive_lint.py` 门禁 0 / `api_inventory.py` A15。`schemas/`：`gate_record.schema.json`。
特性档案只写版本无关的功能逻辑；设备 IP、实测计数、时间戳不进档案。

## 原子操作层

读操作日志、读 agent/vpp 日志、调 Chrome DevTools MCP —— **这些都是原子操作**，不是流程本身。单一职责、固定输入输出、可重复调用、失败可降级。

**铁律**：本 skill 的任何阶段，只能由 `references/evidence/atoms.md` 里的原子组合而成。需要新能力时，先去 `references/evidence/atoms.md` 加原子，再改流程；不允许在阶段里临时塞一次性脚本。**原子清单、分类与签名以 `references/evidence/atoms.md` 为准，本文件不重复列举**（列表会滞后于原子库）。原子的顺序与组合才是流程：建档填满判据 =「高」，未建档只判「有没有变化」=「中」，详见 `references/evidence/atoms.md` 的「组合范式」。

## 门禁：1 道前沿 + 4 道状态机

**门禁 0（档案前沿，`archive_lint.py`）** 做档案结构检查，不在 `gate.py` 状态机里；**门禁 1–4（状态机，`gate.py`）** 每个阶段结束先跑 `python scripts/gate.py set <gate> ...`，不通过不进入下一阶段。状态文件 `.hunt/gate-state.json`。

| 门禁 | 进下一阶段前必须成立 | 还要带上 |
| :-- | :--- | :--- |
| **0 建档**（学习模式） | `archive_lint.py` 判 `正式` | 否则 `--archive-status 草稿`，置信度上限「中」 |
| **1 开案** | 六项必须集齐全 + 用户复述原话 | 设备 / 时间 / 模块 / 场景（动作->现象）/ 期望 / 复现频率 |
| **2 复现** | 现象有窗口内证据；debug 覆盖故障时刻且作用于该层 | oplog 锚点、命中行 ±120s、日志覆盖表（"为空"要切片）、dataplane 依据 |
| **3 定界** | 请求响应原文含关键字段；该层日志命中且在窗口内 | `--layer`、`file:line`(agent)、时间对齐、6 列检索表、断言与层自洽 |
| **4 归属** | 归属层有直接证据 + 相邻层 ≥2 条已证正常 | 断言编号、直接证据文件 |

三条通则：① **唯一放行路径**——带缺口只能由用户本人说「带缺口通过」，原话抄进 `--user-approved`，缺口一变授权即失效；② `不可得` 是缺口不是免检，`为空` 必须附窗口切片；③ 判不了写「待定」，任何一道 `blocked` 由 Stop 钩子 `exit 2` 强制返工。

细则见 `references/gates.md`；覆盖表格式见 `references/evidence/device_logs.md` §2；钩子行为与人工验收清单见 `references/gates.md` §5。

## 工作模式路由

| 模式 | 触发 | 读哪里 |
| :--- | :--- | :--- |
| **一 学习特性** | "我要测某功能""学习一下这个特性""录入接口/流程"，或介绍正常操作步骤、状态枚举、配置项含义 | `modes/learning.md` |
| **二 现象定位** | 描述异常现象（"配了黑白名单不生效""策略下发后没拦截""页面保存报错""状态卡住了"） | `modes/positioning.md` |
| **三 通用兜底** | 特性在 `archive/_index.md` 里查不到档案时**自动进入**，不需要用户要求 | `features/_generic.md` |
| **其他 / 不匹配** | 不属于以上任何一种 | 先读 `references/gates.md` §0 确认边界，仍不匹配按模式三 |

## Session Discipline（同会话多任务必须重走路由）

同一会话里的每个新任务——包括"顺便再测一个特性"——都必须：① 重读「工作模式路由」；② 确认新任务属于哪个模式；③ 重读该模式指向的文件；④ 检查 `.hunt/gate-state.json` 是上一任务的还是新任务的。

**检验**：问自己「这次任务我读的文件，和路由列的一致吗？」不一致（少读 / 多读 / 凭上一个任务的记忆）→ 立即回头。「我前面读过了」不是理由：上下文会压缩，路由会不同。

## Task Anchor（开工前 30 秒）

任何非简单任务，先写三条再动手：**Goal**（要得到什么结果）、**Boundaries**（明确不做**什么**）、**Done When**（看到什么证据算完成）。三条写不出来 → 需求没问清，回去问，不要开工。

## Red Flags — STOP

出现任意一条，立刻停下，不要自我协商（理由见 `references/gates.md` §0）：

1. 想用「日志里有旧报错」证明这次故障 → 命中行不在 ±120s，停下重查
2. 想把「忘了查」写成「为空」 → 必须有窗口切片且不含关键字
3. 只查了一份日志就想写覆盖表 → 映射里的首查项必须逐份登记
4. 想用「证据差不多够了」代替「条件满足了」 → 脚本不读判断，只核文件与字段
5. 想自己替用户说「带缺口通过」 → 必须是用户本人原话，且抄进 `--user-approved`
6. 想在任务结束前跳过 AAR → 阶段 6 是任务定义的一部分，不是可选的 polish
