# 特性档案：访问控制策略（示例）

> **示例档案（虚构功能）**：用于演示 `references/archive/domain_template.md` 填好后的样子。文件以下划线开头，不参与门禁 0 校验，也不登记到 `archive/_index.md`。
> 新建真实档案时：复制 `domain_template.md` → 填写 → 存为 `features/<feature_en>.md` → 在 `archive/_index.md` 补行 → 运行 `python scripts/archive_lint.py --fix-index`。

> **档案元数据**
> * **特性英文标识**：`example_acl`（文件名用 `domain_example_acl.md`）
> * **所属功能域**：访问控制策略
> * **适用范围**：通用示例，不绑定具体版本（不写设备 IP / 型号 / 实测计数）
> * **涉及层**：L1 配置面 / L2 控制面 / L3 数据面
> * **关联日志**：`nginx.log`、`agent.log`、`etcd.log`、`vpp.log`（见 `device_logs.md`）

---

## 0. 档案完备度自检（建档前逐项打勾）

| # | 必要条件 | 本示例的填写 | 怎么拿 |
| :-- | :--- | :--- | :--- |
| 1 | **接口清单**（Method + Path + 参数 + 关键响应字段） | 见 §1：3 个接口 | 三阶段捕获会话 `A15` |
| 2 | **业务配置逻辑**（界面动作 → 接口 → 配置对象） | 见 §1：对象 → 策略 → 提交 | 用户口述 + 页面实操 |
| 3 | **三层落地链路**（Agent 模块 / 存储 key / 数据面表现） | 见 §2：策略模块 → etcd 策略树 → vpp 规则加载 | agent.log + etcd + vpp.log |
| 4 | **生效判据**（下发接口 → 查询方式 → 期望值） | 见 §2 生效判据表 | 学习阶段实测 + `evidence/device_access.md` |
| 5 | **状态与枚举字典**（界面状态字段、取值含义） | 见 §3 | 接口响应实测值 |
| 6 | **依赖与前置条件**（先建什么、授权、容量、互斥） | 见 §4 | 实测报错码 + 用户确认 |
| 7 | **关联日志映射**（哪条日志能证明哪一步） | 见 §6 | `evidence/device_logs.md` 映射表 |
| 8 | **适用范围**（版本区间 / 平台类别） | 通用示例 | 建档时记录 |

---

## 1. 配置操作路径（L1 配置面）

| 步骤 | 界面动作 | 后端接口 (Method + Path) | 关键入参 & 依赖 | 预期响应 / 落库对象 |
| :--- | :--- | :--- | :--- | :--- |
| **Step 1** | 新建地址对象 | `POST /api/v1/address-object` | 名称、IP/网段（必填） | `code=0`，生成对象 id |
| **Step 2** | 新建策略并引用对象 | `POST /api/v1/policy` | 源/目的对象 id、动作、优先级 | `code=0`，生成策略 id（`enable=true`） |
| **Step 3** | 点击提交/下发 | `PUT /api/v1/policy/commit` | 是否必须显式提交：是 | 下发成功标志字段 `code=0` |

---

## 2. 三层落地链路（L2 → L3）

| 层 | 承载模块 | 落地形态 | 验证方式 |
| :--- | :--- | :--- | :--- |
| L2 Agent | `policy` 模块 + 事务调度 | 配置事务提交后生成内核/引擎策略对象 | `grep "<策略 id>" /var/log/device/agent.log`，看事务是否 commit |
| L2 存储 | etcd | `/vnf-agent/agent1/config/policy/v1/policy/<id>` | `grep "<key 片段>" /var/log/device/etcd.log` |
| L3 数据面 | vpp ACL / 会话表 | 规则条数、表项 | `grep "rules loaded" /var/log/device/vpp.log`，比对条数 |

**生效判据（下发接口 → 查询方式 → 期望结果）**

| # | 下发接口（Method + Path） | 查询方式 | 期望结果 | 判失败的样子 |
| :-- | :--- | :--- | :--- | :--- |
| 1 | `PUT /api/v1/policy/commit` | `etcdctl get --prefix <key> --print-value-only` | `enable=true`，且策略对象与页面一致 | key 不存在 / 仍是旧值 |
| 2 | 同上 | `grep "rules loaded" /var/log/device/vpp.log` | 规则条数比下发前增加 | 条数无变化 |
| 3 | 同上 | 回读接口 `GET /api/v1/policy/<id>` | 状态字段为已生效 | 状态仍为未生效 |

---

## 3. 生效状态与界面呈现

| 界面字段 | 取值 | 由谁驱动 | 常见误导 |
| :--- | :--- | :--- | :--- |
| `status` | `0 未生效 / 1 生效 / 2 下发中` | 后端返回 | 前端用列表快照，未重新查询导致显示旧值 |
| `enable` | `true / false` | 策略自身开关 | 策略存在但被禁用，行为同未配置 |

---

## 4. 隐性约束与前置条件

1. **依赖对象**：策略引用的地址对象 / 服务对象必须先存在。
2. **互斥 / 优先级**：同命中时优先级数字小的先生效；兜底策略可能排在前面造成遮蔽。
3. **生效延迟**：提交后由事务异步下发，以 `vpp.log` 出现 `rules loaded` 为准。
4. **容量限制**：策略条数上限以设备规格为准。
5. **调试依赖**：需要开 debug 才能看到 Agent 事务细节（60 秒自动关）。

---

## 5. 关键字段与枚举

| 字段 | 类型 | 枚举 / 格式 | 常见处理错误 |
| :--- | :--- | :--- | :--- |
| `id` | string | 策略唯一标识 | 引用不存在的 id |
| `action` | enum | `allow` / `deny` | 动作语义取反 |
| `priority` | int | 数字越小优先级越高 | 与排序字段混用 |
| `enable` | bool | `true` 生效 | 建完未启用 |

---

## 6. 排查入口（直接抄）

```bash
# 配置面：该接口有没有被调用、返回什么
grep "<api path 片段>" /var/log/device/nginx.log | tail -20

# 控制面：模块有没有处理、有没有报错
grep -E "<模块名>|error|panic" /var/log/device/agent.log | tail -40

# 数据面：规则有没有重新加载
grep -E "rules loaded|Loading rules" /var/log/device/vpp.log | tail -10
```

---

## 7. 历史问题记录（越用越准）

| 日期 | 现象 | 首个异常跳点 | 归属 | 根因（确认后填） |
| :--- | :--- | :--- | :--- | :--- |
| （示例） | 策略保存成功但不拦截 | Step 3 提交后 vpp 规则条数未变化 | Agent 控制面 | 事务提交后未触发规则 reload |

> 本节只记**问题模式**（现象 → 跳点 → 归属 → 机制），不记设备 IP、版本号、容器 ID、抓包文件名。
