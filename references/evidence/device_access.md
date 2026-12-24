# 设备取证手册（Web API / SSH / vppctl / etcdctl）

> 这是**从设备取数**的唯一入口，按访问方式分两部分：HTTP API 和 SSH。
> 文中的接口、路径与字段为脱敏后的通用示例，实际以目标设备为准；账号、Token、密码不进文档。

## 一、HTTP 取数（操作日志 / 开 debug）

### 0. 环境变量（每个环境先确认这三项）

| 项 | 说明 | 示例 |
| :--- | :--- | :--- |
| `DEV_HOST` | 设备管理 IP | `10.x.x.x` |
| `DEV_TOKEN` | JWT，`Authorization: Bearer <token>`，**会过期** | 浏览器登录后从任意 API 请求头复制 |
| `DEV_SSH` | SSH 账号密码 | `<user> / <password>`，由使用者在需要时开通 |

> **Token 获取**：浏览器登录设备 → F12 → Network → 任一 `/api/v1/*` 请求 → 复制 `Authorization` 请求头。
> 不要把真实 token 写进文档或仓库，用完即弃。

---

### 1. 拉操作日志（回溯"用户到底做了什么"）
```bash
curl -k -s "https://$DEV_HOST/api/v1/monitor/operationlog?page=1&size=40&timetype=24h" \
  -H "Accept: application/json, text/plain, */*" \
  -H "Authorization: Bearer $DEV_TOKEN" \
  -H "Referer: https://$DEV_HOST/data/systemlog/operationlog"
```

Windows `cmd` 版本（原文档格式，注意 `^` 续行）：

```bat
curl "https://10.x.x.x/api/v1/monitor/operationlog?page=1&size=40&timetype=24h" ^
  -H "Authorization: Bearer <TOKEN>" ^
  -H "Referer: https://10.x.x.x/data/systemlog/operationlog" ^
  --compressed --insecure
```

**返回结构**

```json
{"count":17,"vals":[{
  "ID":117, "RepeatCount":1, "UUID":"<uuid>",
  "level":"info", "log_source":1,
  "message":"Web界面打开 调试日志 成功，将自动关闭周期设置为60",
  "operatorip":"10.x.x.x", "operatoruser":"admin", "userchar":"super", "vsys":0,
  "time":1700000000
}]}
```

**判读要点**

| 字段 | 怎么用 |
| :--- | :--- |
| `time` | unix 秒，**所有服务端日志的对齐锚点**；设备上 `date -d @<ts>` 转本地时间 |
| `message` | 中文动作描述，直接对应界面操作；找不到对应 message = 该动作根本没到后端 |
| `RepeatCount` | >1 说明前端在重复触发，本身就是线索 |
| `operatorip` / `operatoruser` / `vsys` | 确认是不是同一账号、同一虚拟系统、同一来源 IP |
| `log_source` / `level` | 来源与级别，`log_source=1` 为 Web 操作 |

**用法顺序**：先按 `size=40` 拉最近一批 → 定位用户描述的那个动作 → 记下 `time` 和 `message` → 进第 2 步开 debug。

---

### 2. 打开调试日志（取 agent.log 细节的前置动作）
```bash
curl -k -s -X PUT "https://$DEV_HOST/api/v1/debugconf" \
  -H "Authorization: Bearer $DEV_TOKEN" \
  -H "Content-Type: application/json" \
  -H "Origin: https://$DEV_HOST" \
  -H "Referer: https://$DEV_HOST/system/collection" \
  --data-raw '{"id":"0","val":{"state":true,"lifeCycle":60}}'
```

| 参数 | 含义 |
| :--- | :--- |
| `state` | `true` 开，`false` 关 |
| `lifeCycle` | 自动关闭倒计时（秒），文档给的是 `60` |
| `id` | `"0"` 实测可用（效果看起来是全局开关） `[待确认：是否支持按模块 id 单独开]` |

**三条硬约束**：

1. **60 秒自动关**——顺序必须是"开 debug → 立刻复现 → 立刻取日志"，反过来就白跑。
2. **不开 debug 时 agent.log 只有 info 级轮询噪音**，看不到配置事务细节。
3. 操作日志会留下一条"打开调试日志成功"的记录，可用于证明 debug 确实开了。

关闭（复现结束后建议主动关，避免日志被冲掉）：

```bash
curl -k -s -X PUT "https://$DEV_HOST/api/v1/debugconf" \
  -H "Authorization: Bearer $DEV_TOKEN" -H "Content-Type: application/json" \
  --data-raw '{"id":"0","val":{"state":false,"lifeCycle":60}}'
```

---

### 3. 不要混淆：公共接口 vs 特性专用接口
本文件 §1–§2 讲的是**设备公共能力**（操作日志、debug 开关、SSH 取日志），任何特性排查都能用。

**特性专用接口一律写进对应特性档案，不写进本文件。**

**Token 失效判定**：返回 `{"errCode":"<token 错误码>","errMsg":"token expired"}` 即 token 不可用。遇到该错误**不要去猜接口参数**，先换 token。

---

## 二、SSH 取数（服务端日志 / vppctl / etcdctl）

### 0. etcd 怎么连（踩过的坑）
设备上的交互式 shell 可能配置了 `etcdctl` 的认证别名，但**非交互式执行**（`ssh host "cmd"`、脚本、MCP 的 ssh_exec）**不加载 alias**，会报：

```
Error: etcdserver: user name is empty
```

这不是"上锁"，是没带账号。非交互式必须显式带上认证参数（账号密码由使用者提供）：

```bash
ETCD=etcdctl
ETCD_ARGS=(--user="<user>:<password>")
$ETCD "${ETCD_ARGS[@]}" get --prefix / --keys-only
```

| 项 | 值 |
| :--- | :--- |
| 二进制 | `etcdctl` / `etcd`，路径以设备为准 |
| 账号 | 由使用者提供；**密码不要写进档案或报告** |
| 端点 | 以设备实际配置为准 |

> ⚠️ 不要把任何口令文件的内容抄进档案或报告。

### 1. etcd 数据结构（示例）
统一前缀 `/vnf-agent/agent1/`，配置类在 `config/<模块>/v1/<对象>/<id>`。

```text
/vnf-agent/agent1/api/v1/...            # 接口类配置
/vnf-agent/agent1/config/<module>/v1/…  # 配置树，按模块分子树
/vnf-agent/agent1/check/status/v1/...   # 状态检查项
```

```bash
# 取某个对象原文
$ETCD --user="$U" get /vnf-agent/agent1/config/<模块>/v1/<对象>/<id> --print-value-only

# 看某模块有哪些 key
$ETCD --user="$U" get --prefix /vnf-agent/agent1/config/<模块> --keys-only

# 模块分布
$ETCD --user="$U" get --prefix /vnf-agent/agent1/config --keys-only \
  | awk -F/ '{print $5}' | sort | uniq -c | sort -rn | head
```

### 2. vpp 查询
```bash
VPP=vppctl

$VPP show version
$VPP help | grep -iE "policy|session"   # 找插件名，以实际输出为准
```

| 项 | 值 |
| :--- | :--- |
| 可用插件前缀 | 以 `vppctl help` 实际输出为准，不要猜子命令 |
| 不存在的子命令 | 会返回 `unknown input` |
| socket | 以设备实际路径为准 |

### 3. SSH 取服务端日志
```bash
ssh root@$DEV_HOST          # 密码由使用者提供，按需开通
```

拿到 shell 后的标准动作：

```bash
# 1) 先看窗口内有没有内容（确认时间对齐）
grep "$(date +%Y-%m-%d\ %H:%M)" /var/log/device/agent.log | tail -40

# 2) 全量错误
grep -E "\[(error|fatal)\]|panic|fail" /var/log/device/agent.log | tail -60

# 3) 数据面是否重载
grep -E "rules loaded|Loading rules" /var/log/device/vpp.log | tail -20

# 4) 页面 API 序列
grep "$(date +%d/%b/%Y:%H:%M)" /var/log/device/nginx.log | tail -40

# 5) 轮转安全地实时跟
tail -F /var/log/device/agent.log
```

**注意**：

* 优先用 `tail -F`（大 F），`tail -f` 在日志轮转后会静默失效。
* 单个日志上限约 1 MB，**滚得很快**；复现完成后立即取，不要过夜。
* 若使用 `mcp-ssh-live`：先 `ssh_connect(host=..., user=<user>, password=...)`，再用 `ssh_exec` 执行上述命令；长命令用 `ssh_spawn` + `ssh_tail`。

---

### 4. 定位「某特性的状态到底存在哪」—— grep 法
id、策略、规则之间的跳转关系，80% 藏在配置文件和日志里，**先 grep 再问人**：

```bash
# 1) 配置文件里捞特性名（最快，能一次看到所有相关文件）
grep -ril "<特性名>" /etc/device | head -20

# 2) 找"绑定/映射"文件（引擎 binder、模板 tmpl 等）
grep -rn "<规则集绑定字段>" /etc/device/security/ips/<引擎绑定文件>.lua

# 3) etcd 里捞值（key 名里往往没有特性名，值里有）
etcdctl --user="$U" get --prefix / --print-value-only | grep -i <特性名>

# 4) 日志里反查模块名
grep -i "<特性名>" /var/log/device/agent.log | tail -20
```

**思路**：规则引擎的 `when` 条件 id 与 etcd 里的配置对象 id **不是同一个维度**。页面或接口返回的 policy id 在 etcd 查不到时，不要认定数据丢了——去引擎的 binder / 映射文件里找它，通常能对上规则文件路径。

### 4.1 查看入侵防御日志的真实落地（postgres）

IPS 告警最终落在 postgres 的 `ips_logs` 表（不是时序库；时序库里的告警 measurement 通常为空）。连接参数与账号见设备日志服务配置（由使用者提供）。

```bash
psql -h 127.0.0.1 -p <port> -U <user> -d <db> \
  -c "select id,created,policy_id,gid,sid,msg,hit_profile from ips_logs order by id desc limit 10"
```

判读要点：`policy_id` 是命中的策略 id（不是规则引擎的规则集 id），拿它去 etcd 的策略配置树比对，就能判断流量到底走的哪条策略。
`alert_time` 字段可能为 0（显示 1970），页面按 `created` 过滤，不影响展示。

### 4.2 模拟流量回放后的 pcap 判读

每次回放会在 pcap 目录落一个抓包文件。它是 **VPP trace 转成的 pcap（linktype 280）**，tcpdump 读不了，但里面每条记录就是一个 VPP 节点的报文快照，含节点名、`sw_if_index`、五元组、HTTP 原文。

```bash
python3 - "$PCAP_FILE" <<'PY'
import struct, collections, re, sys
fn = sys.argv[1]
d = open(fn, 'rb').read(); off = 24
nodes = collections.Counter(); pids = collections.Counter()
while off + 16 <= len(d):
    ts, tu, incl, orig = struct.unpack('<IIII', d[off:off+16]); off += 16
    p = d[off:off+incl]; off += incl
    e = p.find(b'\x00', 8); nodes[p[8:e].decode('latin1', 'replace')] += 1
    t = ''.join(chr(x) if 32 <= x < 127 else '.' for x in p)
    m = re.search(r'policy_ids: (\d+)', t)
    if m: pids[m.group(1)] += 1
print(dict(nodes)); print(dict(pids))
PY
```

- 出现引擎节点（如 memif 节点）= 进过引擎；没出现 = 没进引擎（部分路径如 IPv6 可能全程无 memif）。
- 会话跟踪的 `policy_ids` 字段 = 该会话命中的策略 id，直接决定用哪个规则集。

### 5. 待补充

| 项 | 状态 | 影响 |
| :--- | :--- | :--- |
| 部分 vpp 插件的具体子命令 | 以设备实际输出为准 | 写不出精确的 vpp 查询命令 |
| 是否存在策略命中计数查询 | 未确认 | 判"下发正确但没命中"时缺一环 |

---

## 三、一次完整取证的时序（跨两种取数方式）
```text
T+0    拉操作日志 → 找到动作 time、message，记下来
T+1    PUT debugconf state=true lifeCycle=60
T+2    复现操作（浏览器分支 A / API 分支 B）
T+5    SSH: grep 该时间窗 agent.log；grep nginx.log；grep vpp.log "rules loaded"
T+30   PUT debugconf state=false
T+35   汇总：操作日志 time ↔ agent.log 时间 ↔ nginx.log 时间 三者对齐，写进报告
```

时间窗建议取"操作发生前后各 2 分钟"，太宽会被轮询噪音淹没。
