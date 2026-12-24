# `hunt-skill` 使用手册

[![Version](https://img.shields.io/badge/version-1.0.0-blue.svg)](CHANGELOG.md)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

设备特性 Bug 回溯复现与定界。面向防火墙 / 网关类网络设备：**Web 配置面 → Agent 控制面 → VPP 数据面**。

流水线细节在 `SKILL.md`，本文件只讲怎么装、怎么用、维护时注意什么。

## 1. 目录结构

```text
hunt-skill/
├── SKILL.md                          # 核心：三层模型 / 原子操作 / 门禁总览 / 三模式 / 报告模板
├── README.md                         # 本文件
├── CHANGELOG.md                      # 版本变更记录
├── LICENSE                           # MIT 许可证
├── .gitignore / .gitattributes       # 仓库配置
├── scripts/
│   ├── api_inventory.py              # nginx.log → 接口清单（三阶段捕获会话的引擎）
│   ├── gate.py                       # 强门禁唯一实现（init/set/approve/check/hook）
│   └── archive_lint.py               # 档案结构校验 + 索引对账（门禁 0 的机械实现）
└── references/
    ├── gates.md                      # 门禁唯一权威：两态判定 / 缺口授权绑定 / 钩子与行为契约
    ├── gotchas.md                    # 已知坑点索引（一句话 + 详情位置）
    ├── report_template.md            # 阶段 5 报告模板
    ├── modes/
    │   ├── learning.md               # 学习模式 5 步
    │   └── positioning.md            # 定位模式五阶段 + 阶段 6 AAR
    ├── archive/
    │   ├── _index.md                 # 特性路由 + 档案状态（正式 / 草稿 / —）+ 门禁 0
    │   └── domain_template.md        # 建档模板：§0 八项完备度 + 生效判据表
    ├── evidence/
    │   ├── atoms.md                  # 原子库，所有阶段由它组合
    │   ├── device_access.md          # Web API / SSH / vppctl / etcdctl 取数
    │   ├── device_logs.md            # 设备日志清单 + 现象→日志映射
    │   └── chrome-devtools-playbook.md  # 浏览器复现的 MCP 调用手册
    └── features/
        ├── _generic.md               # 通用特性（未建档兜底）
        └── _example.md               # 完整档案示例（虚构功能，不参与门禁 0）
```

> **一个特性一个文档**：`features/<特性>.md`。`_generic.md` 是"未建档"那个特性，永远存在。新建档案复制 `references/archive/domain_template.md` 填写，填好的示例见 `references/features/_example.md`。

安装位置：全局 `~/.claude/skills/hunt-skill/`，或项目级 `<项目根>/.claude/skills/hunt-skill/`。

## 2. 能力与原子

| 能力 | 原子 | 说明 |
| :--- | :--- | :--- |
| 操作日志 | `oplog_pull(A1)` | 还原"谁在什么时候点了什么"，`time` 是所有日志的对齐锚点 |
| Agent / VPP 日志 | `debug_toggle(A2)` + `log_window(A9)` | debug **60 秒自动关**，顺序必须是「开 → 复现 → 取日志」 |
| 浏览器复现 | `page_open/page_act/net_dump`（A4–A8） | 走 `chrome-devtools` MCP，自动抓 Network / Console |
| 接口清单 | `api_inventory(A15)` | 从 nginx.log 聚合，带 referer 自动对上页面 |
| 生效判据 | `evidence/device_access.md` | `vppctl` / `etcdctl` 前后快照对比 |

前置依赖：设备管理地址 + JWT Token（浏览器 F12 复制 `Authorization`）、SSH 账号、`chrome-devtools` MCP。

## 3. 门禁：1 道前沿 + 4 道状态机（强门禁）

**门禁规则的唯一权威是 `references/gates.md`，机械实现只有 `scripts/gate.py`。**

* 只有两个状态：`pass` / `blocked`。**没有「部分通过」**。
* 带缺口想放行，必须是用户本人说「带缺口通过」，agent 把原话抄进 `--user-approved`；缺口一变授权立即失效。
* 不通过时脚本 `exit 2` 并把缺口逐条打到 stderr；挂到 Stop 钩子上就是强制返工，不许结束本轮。

| 门禁 | 卡点 | 脚本核对什么 |
| :--- | :--- | :--- |
| **0** 建档 | 学习模式产出档案 / 定位模式引用档案前 | `archive_lint.py` 判 `正式` |
| **1** 开案 | 阶段 1 → 2 | 六项字段齐全 + 复述原话；scenario 必须是 `动作 -> 现象` |
| **2** 复现 | 阶段 2 → 3 | 日志文件真实存在且关键字命中；oplog 锚点；数据面要前后基线 |
| **3** 定界 | 阶段 3 → 4 | 证据文件存在、日志命中、检索记录 ≥3 行、断言编号 |
| **4** 归属 | 阶段 4 → 5 | 归属枚举、直接证据文件、相邻层 ≥2 条、断言编号 |

```bash
python scripts/gate.py init/set/approve/check/status   # 强门禁状态机
python scripts/gate.py hook stop                       # Stop 钩子入口
python scripts/gate.py hook pretool                    # PreToolUse 钩子入口
python scripts/archive_lint.py [--check|--fix-index]   # 档案结构校验（门禁 0）
```

## 4. 实战话术

**学习特性（建档）**
> "用 hunt-skill 进入学习模式，我要测【黑白名单】。"

**报一个问题（定位）**
> "用 hunt-skill 定位：在【黑白名单】加了一条阻断 1.1.1.1 的规则，保存成功、状态显示已生效，但流量还是通的。设备 10.x.x.x，账号 admin，14:50 左右。"

**补充规则（越用越准）**
> "研发确认了：这个特性保存后要等 30 秒定时任务才同步到 VPP，只在 agent.log 出现 `policy sync` 关键字时才算生效。补进黑白名单档案。"

**特性没建档**
> 直接说现象。skill 自动走通用兜底，给"停在哪一层"的结论，并提示建档。

## 5. 维护要点

* **钩子装在用户级 `~/.claude/settings.json`**：`PreToolUse` 拦设备工具、`Stop` 强制返工。状态文件记录 `session_id`，**只对开案的会话生效**；别的会话、陈旧状态（超过 8 小时）、状态文件损坏一律放行，不影响其他工作。行为契约见 `gates.md` §5.1。
* **语义门禁在 `SKILL.md` frontmatter 的 `prompt` 钩子**里：脚本管不了"推测当结论""伪造用户授权"，由模型裁决。
* **`archive/_index.md` 是定位模式的唯一入口**，新增档案必须补行，否则永远走通用兜底。
* **状态列由 `archive_lint.py --fix-index` 写入**，不要手填；`草稿` 就是草稿，标成 `正式` 会让定位跑偏。
* **档案 §2 的生效判据最关键**：写清「下发接口 → 查询方式 → 期望值」，没有它断言 4 无法判定。
* **报错码 / 枚举写清语义即可**，不写会随版本过期的实测计数（设备 IP、型号、条数、容器 ID 等）；`[待确认]` 在定界阶段不能当依据。
* 改 `SKILL.md` 的断言或阶段顺序时，同步改 `archive/domain_template.md` 的段落结构。
* 新能力先进 `evidence/atoms.md` 加原子，再改流程；不要在阶段里塞一次性脚本。

## 6. 已知限制

| 项 | 现状 | 影响 |
| :--- | :--- | :--- |
| `vppctl` 子命令 | 只确认了 `show version` 与部分插件名，具体查询语法以设备实际输出为准 | vpp 侧生效判据只能先用 `vpp.log` |
| 升级任务与组件管理分工 | 升级任务调度与组件安装分属两条日志 | 升级 / 安装类问题需两条日志一起看 |
| `debugconf` 的 `id` | 只用过 `"0"`，是否支持按模块开未知 | 想精细开某模块 debug 时不适用 |
| 日志服务的缓存清理 | 见清理统计行（scanned/removed/cacheSize） | 判"日志丢失"是正常清理还是异常 |
| 实时日志目录可能整体停写 | 曾实测停写而落盘日志仍在写 | 只看实时日志会误判"服务挂了"，需先做日志新鲜度自检 |

## 7. 版本与更新

当前版本：**1.0.0**，变更记录见 [CHANGELOG.md](CHANGELOG.md)。

后续更新流程：

1. 修改文档 / 脚本，更新 `CHANGELOG.md`，并同步修改 `README.md`、`SKILL.md` 中的版本号
2. 提交并推送：
   ```bash
   git add .
   git commit -m "feat: 简要描述改动"
   git tag -a v1.0.1 -m "v1.0.1"
   git push origin main --follow-tags
   ```
3. 版本号规则：修复升修订号（1.0.x），新增能力升次版本号（1.x.0），不兼容调整升主版本号（2.0.0）
4. 本机使用时把本目录复制或链接到 `~/.claude/skills/hunt-skill/`
