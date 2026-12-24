# 设备日志清单与「现象 → 日志」映射

> 文中的日志名为通用示例，实际以目标设备的日志目录为准。标注 `[待确认]` 的条目请向使用者确认后再作为定界依据。

## 0. 先搞清目录结构与轮转规则

> **⚠️ 实时日志目录会整体停写**（曾实测停写），而落盘日志目录下同名文件仍在正常写。
> **排查前先做新鲜度自检**：`date; tail -1 /var/log/device/agent.log`，若最后一行距今 >2 分钟，改用 `/var/log/device-archive/<同名文件>`，并在报告里记一句「实时日志于 HH:MM 停写，证据取自落盘日志」。

```text
/var/log/device/        ← 本 skill 的默认日志范围
├── agent.log -> .agent.log.1   活动文件（软链指向）
├── .agent.log.1                活动文件本体
├── .agent.log.2                上一份（轮转保留）
└── ... 其余流同构
```

> **范围约定**：默认只看 `/var/log/device`。`/var/crash`（核心转储）需要时由使用者单独提供。

**轮转机制（踩坑点）**：每个流有三份文件——

```text
.agent.log.1   当前活动文件（软链 agent.log 指向它）
.agent.log.2   上一份（轮转后保留）
agent.log -> .agent.log.1
```

* **看实时日志用 `tail -F`（大写 F），不要用 `tail -f`**：`-f` 跟的是 inode，轮转后（软链指向新文件）会静默停止输出。
* 轮转后 `.1` 变成上一份，历史内容在 `.2`。
* 单个流上限约 1 MB，**所以超过一两小时的现场大概率已经被滚掉**——必须"复现完立刻取"。

---

## 1. 日志流清单

> **优先级**：「主力」= 每次定位都要查；「按需」= 命中对应功能域才查。

| 优先级 | 日志 | 归属层 | 内容与判读价值 | 典型用途 |
| :--- | :--- | :--- | :--- | :--- |
| **主力** | `nginx.log` | L1 配置面 | Web 访问日志：IP、时间、方法、URL、状态码、referer、UA | **页面到底发了哪些 API**（最硬的前端证据） |
| **主力** | `agent.log` | L2 控制面 | 主代理进程。格式 `[时间][级别][模块/文件.go:行号]: 消息`，**带 file:line，是推测原因的最佳材料** | 配置事务、REST 处理、各插件 |
| **主力** | `etcd.log` | L2 存储 | JSON 结构化（level/ts/caller/msg），compaction、snapshot、purge | 配置有没有真正落库、etcd 是否异常 |
| **主力** | `logserver.log` | L2 日志服务 | 日志汇聚/上报，清理统计（scanned/removed/cacheSize）、`Next table cleanup interval` | 日志上报丢失、日志服务缓存压力、上报通道是否通 |
| **主力** | `vpp.log` | L3 数据面 | 纯文本，关键行形如 `Loading rules from <规则目录>` + `N rules loaded` | 判断"配置有没有真的下发到数据面" |
| **主力** | `snort.log` | L3 引擎 | IPS/IDS 引擎配置 reload，含 reload 耗时行 | 入侵防御规则是否加载、加载耗时 |
| **主力** | `dpi.log` | L3 引擎 | DPI / 应用识别相关配置与加载 | 应用识别类问题 |
| 按需 | `postgres.log` | L1 存储 | 时序库，连续聚合刷新（session_count/intf_speed/cpu_temp） | 统计类数据不准 |
| 按需 | `frr.log` | L2/L3 路由 | 路由守护进程日志，`路由配置生效成功` | 路由类问题 |
| 按需 | `appmgr.log` | L2 应用 | 应用/组件管理，周期心跳统计（已安装/运行中/心跳正常/心跳超时） | 应用商店、组件安装/运行状态 |
| 按需 | `upgrader.log` | L2 升级 | 任务调度、定时任务执行 | 升级任务 `[待确认：与组件管理的关系]` |
| 按需 | `upgrade-api.log` | L2 升级 | 升级控制器的访问日志与流程 | 升级 API 与流程 |
| 按需 | `asset.log` | L2 资产 | 资产统计周期更新 | 资产数量不对 |
| 按需 | `assetscan.log` | L2 资产 | 资产扫描引擎调度 | 资产扫描不出结果 |

**进程与日志的对应关系**（示意）：

```text
agent-init
├── vpp        → vpp.log
├── agent      → agent.log
├── nginx      → nginx.log
├── snort      → snort.log
└── dpi        → dpi.log
```

---

## 2. 「现象 → 首查日志」映射表

| 用户描述的现象 | 首查 | 次查 | 判层要点 |
| :--- | :--- | :--- | :--- |
| 页面保存/点击报错、接口 4xx/5xx | `nginx.log` + agent.log(restapi) | `postgres.log` | nginx 有请求但 agent 无记录 → 网关/路由；agent 有 exception → 控制面 |
| 配置保存成功但功能不生效（最典型） | `agent.log`(对应模块 + 事务调度) | `vpp.log` 规则加载、`etcd.log` | 三处比对：事务完成？etcd 有 key？vpp 条数变了？ |
| 策略/黑白名单不拦截、放行异常 | `vpp.log` | `agent.log`(策略模块)、操作日志 | 规则条数与顺序是否符合预期 |
| 入侵防御不告警 / 误报 | `snort.log` | `vpp.log`、`logserver.log` | 规则集是否 reload、报文是否进引擎 |
| 应用识别不准 / DGA 误判 | `dpi.log` | `appmgr.log` | 特征库版本与加载情况 |
| 路由不生效、断网 | `frr.log` | `vpp.log`、`agent.log` | 路由是否生效成功、vpp 是否装了 FIB、Agent 有无下发报错 |
| 日志上报丢失、日志平台收不到 | `logserver.log` | `etcd.log` | 缓存积压 / 定期清理丢弃 |
| 升级失败、应用安装失败 | `upgrade-api.log` + `upgrader.log` | `appmgr.log`、`etcd.log` | 任务是否领取、心跳是否超时 |
| 资产数量/清单不对 | `asset.log` + `assetscan.log` | `postgres.log` | 扫描周期、统计口径 |
| 设备卡死、进程异常退出 | `agent.log` | `snort.log`、`vpp.log` | 对应流是否停止输出、有无 panic；core 文件不在实时日志范围 |
| 配置丢失、回滚、恢复出厂后异常 | `etcd.log` | `agent.log`(事务调度) | 事务是否提交、revision 变化 |
| 界面数据不刷新/显示旧值 | `nginx.log`（有没有发查询请求） | agent.log(对应查询模块) | 没发请求=前端；发了返回旧=缓存/后端 |
| 配置导出 / 导入 | `agent.log` 的导出服务模块（提交任务 / worker 处理 / 导出成功+耗时） | `nginx.log`（触发与下载）、产物文件本体 | **导出内容不对时先比对产物与列表接口** |

---

### 2.1 门禁 2 要求的「必查日志覆盖表」

上表的**首查列**就是 `--required-log` 的来源。每份必查日志都要在覆盖表里留一行，**空着等于没查**：

```text
日志名 | 已查 | 时间窗 | 命中/为空/不可得 | 命中行数 | 本地证据文件
appmgr.log | 已查 | 10:44-10:48 | 命中 | 116 | .hunt/evidence/gate2/appmgr_1044_1048.txt
upgrade-api.log | 已查 | 10:44-10:48 | 不可得 | 0 | -
upgrader.log | 已查 | 10:44-10:48 | 为空 | 0 | -
```

三条硬规则：

1. **首查优先**：映射表里写"首查 A + B，次查 C"的，A、B 必须都查；只查 C 不算完成。
2. **为空也要写，而且要附切片**：查了没内容，写 `为空` + 该日志在窗口内的原始切片文件。脚本会核对切片里确实不含关键字、且时间戳覆盖锚点 ±120s——**"为空"不能口头声明**。
3. **不可得是缺口**：日志已轮转写 `不可得`，自动进缺口清单，必须用户确认后才能推进。

> `vpp.log` 这类无时间戳日志用 `--no-timestamp-log` 声明豁免窗口校验，但仍要给切片、仍会核对不含关键字。

### 2.2 找不到日志时的检索顺序（固定，不许跳）

1. **锁定候选**：按 §2 映射表，取出主力日志 + 该功能域对应的日志
2. **时间窗全量扫**：`grep -Hn "<HH:MM" /var/log/device/*.log`，看这个分钟到底哪些文件有输出
3. **关键字反查**：拿接口名 / 模块名 / 文件名 / sid / 配置项名，`grep -ril "<关键字>" /var/log/device/*.log`
4. **留检索记录**：列出「查了哪些文件、哪些命中、哪些为空」——**空的也要写出来**

三条经验：

* **实时日志该窗口无输出时先验证是不是停写**：`date; tail -1 /var/log/device/<file>`，超过 2 分钟没更新 → 改用 `/var/log/device-archive/` 下同名落盘文件，并在报告注明「实时日志于 HH:MM 停写，证据取自落盘日志」。
* **debug 开了也可能没有 debug 级日志**：若 `grep -c "\[debug\]"` 为 0，说明该模块本就不输出 debug 级，如实记录即可——不要因此判"证据不足"。
* 只查 `nginx.log` 就断言"缺后端日志"= 没查，不是没有。**这是最容易犯的错。**

## 3. 时间对齐方法

三条链路的时间戳格式不同，必须换算成同一时间轴再比对：

| 来源 | 格式 | 换算 |
| :--- | :--- | :--- |
| 操作日志 API | unix 秒（`time` 字段） | 设备上 `date -d @<ts>` 得到本地时间 |
| `agent.log` / `nginx.log` | `YYYY-MM-DD HH:MM:SS`（本地时间） | 直接比对 |
| `etcd.log` | ISO8601 `YYYY-MM-DDTHH:MM:SS.ffffff+0800` | 去掉 T 和时区后比对 |
| `vpp.log` | **多数行无时间戳** | 只能靠"最后一次 rules loaded"与复现时刻的先后关系判断，必要时先 `wc -l` 记行号再看新增行 |

**实操**：先在操作日志里锁定 `time`，再在 agent.log 里 `grep "<同一分钟内的时间前缀>"`，误差控制在秒级。

---

## 4. 取日志的常用命令

```bash
# 实时跟（轮转安全）
tail -F /var/log/device/agent.log

# 只看错误与关键事件
grep -E "\[(error|warn|fatal)\]|panic|fail" /var/log/device/agent.log | tail -50

# 按时间窗（示例：14:50 这一分钟）
grep "2026-12-02 14:5[0-9]" /var/log/device/agent.log

# 数据面规则加载历史
grep -E "rules loaded|Loading rules" /var/log/device/vpp.log | tail -20

# 页面 API 调用序列（复现窗口内）
grep "02/Dec/2026:14:5" /var/log/device/nginx.log | awk '{print $4,$6,$7,$9}'

# 内存/句柄异常
ls -la /var/log/device/ && df -h /var/log/device
```

## 5. 不知道日志在哪个文件时：全量检索

**判"没有日志"之前必须先跑这两条**，并把结果写进报告。

```bash
# 1) 时间窗全量扫：这个分钟到底哪些文件有输出（先滤掉轮询噪音）
for f in /var/log/device/*.log; do
  n=$(grep -c "19:28:" "$f" 2>/dev/null)
  [ "$n" -gt 0 ] && echo "$f  $n 行"
done

# 2) 关键字反查：接口名 / 模块名 / 文件名 / sid / 配置项名
grep -ril "<关键字>" /var/log/device/*.log

# 3) 看某个文件在该窗口的非轮询行
grep -E "19:28:" /var/log/device/agent.log | grep -viE "poll|heartbeat|aggregate|cleanup|request stats"
```

**检索记录的写法**（报告「铁证」里要体现）：

| 检索范围 | 命令 | 结果 |
| :--- | :--- | :--- |
| agent.log 时间窗 | `grep "19:28:" agent.log` | 命中 3 行（导出服务模块） |
| 全量关键字 | `grep -ril <关键字> *.log` | 仅 nginx.log |
| 其它主力日志 | 时间窗全扫 | 无相关行 |
