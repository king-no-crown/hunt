# Chrome DevTools MCP 复现实操手册

> 本文件是 `SKILL.md` **阶段 2 分支 A** 的落地细节。工具签名取自本机 `chrome-devtools-mcp@1.13.0` 实测（共 33 个工具）。

## 0. 什么时候该用（判断逻辑）

**原理**：先问「这个事实的观测点在哪一端」。浏览器 MCP 只能观测**前端进程内部**；服务端事实用 `curl` + SSH 更便宜也更稳。nginx 日志里的那条响应，和浏览器 Network 面板看到的是同一份字节。

```text
1. 服务端证据能单独定案？    → 能 → 走 HTTP/SSH，浏览器不开
2. 不能，缺的是前端内部事实？ → 是 → 开浏览器，只抓缺的那一项
3. 环境不可达？              → 是 → 推演，标注置信度上限
```

| 必须用浏览器 | 用浏览器＝浪费 |
| :--- | :--- |
| 页面动作**没发请求**（要证明"为什么没发"，得看 Console） | 只是想看接口返回了什么（`curl` 一条就够） |
| **JS 运行时异常**（`TypeError`、Promise rejection） | 想看配置有没有落库（查 `config.json` / etcd） |
| 请求体的**客户端原始值**（前端是否改写、是否漏字段） | 想看服务端有没有报错（`agent.log`） |
| **渲染结果**（白屏、显示旧值、不刷新） | 想看数据面有没有生效（`vpp.log` / `vppctl`） |
| **前端状态管理**（是否重发查询、是否复用缓存） | 想确认请求有没有到达（`nginx.log`） |
| **交互前置**（按钮 disabled、校验拦截、遮罩层） | 要造流量（测试流量工具 / `curl`） |
| **多步动态交互**（验证码、动态 DOM、向导） | 单接口的入参出参核对 |

**成本**：一条 `curl` 几十毫秒；开浏览器要登录态 + profile 预热 + 导航，且 `take_snapshot` 拿到的 `uid` 在 DOM 变化后全部失效，重试成本高。

**自检**：决定开浏览器时，写出一句「缺的是哪一项前端事实」。写不出来 → 改用 HTTP/SSH。

---

## 1. 前置条件

MCP server 名为 `chrome-devtools`，stdio 启动：

```
cmd /c npx -y chrome-devtools-mcp@latest
```

验证：Claude Code 里 `claude mcp list` 应显示 `chrome-devtools ... ✔ Connected`。**新装后必须重启会话**，否则工具不在当前上下文里。

默认会另起一个独立 Chrome profile（`~/.cache/chrome-devtools-mcp/chrome-profile`），**不是**用户日常那个窗口；首轮需要在这个 profile 里重新登录测试环境。

---

## 2. 工具速查（够用的一屏）

| 用途 | 工具 | 必填参数 |
| :--- | :--- | :--- |
| 开新页 | `new_page` | `url` |
| 列/选/关页 | `list_pages`、`select_page`、`close_page` | `pageId` |
| 导航/刷新/后退 | `navigate_page` | `pageId`、`type`=url/back/forward/reload |
| 取页面结构（拿 uid） | `take_snapshot` | `pageId` |
| 点 / 填 / 键盘 / 悬停 | `click`、`fill`、`press_key`、`hover`、`type_text` | `pageId` + `uid` |
| 批量填表 | `fill_form` | `pageId`、`elements[]` |
| 上传文件 | `upload_file` | `pageId`、`uid` |
| 等异步落定 | `wait_for` | `pageId`、`text=[...]` |
| 网络请求列表 | `list_network_requests` | `pageId`、`resourceTypes=["xhr","fetch"]` |
| 单个请求详情 | `get_network_request` | `pageId`、`reqid` |
| Console 日志 | `list_console_messages`、`get_console_message` | `pageId` |
| 执行 JS（读状态） | `evaluate_script` | `pageId`、`function` |
| 截图 | `take_screenshot` | `pageId` |
| 弹窗 | `handle_dialog` | `pageId`、`action`=accept/dismiss |

**element uid，不是 CSS selector。** `click`/`fill` 的 `uid` 只能来自最近一次 `take_snapshot` 的输出，形如 `uid=1_12`。

---

## 3. 标准复现循环（照着敲）

```text
# 1. 开页 / 复用
new_page(url="http://test-host/order/list")
  → 返回 pageId（例如 3）
  已有页面时：list_pages → 找到目标页 pageId → select_page(pageId=3)

# 2. 拿结构
take_snapshot(pageId=3)
  → 记下本次要用元素的 uid：新建按钮 uid=1_7、名称输入框 uid=1_9、提交按钮 uid=1_15

# 3. 逐步动作 + 每步取证（关键：不要攒到最后一起看）
click(pageId=3, uid="1_7")                 # 点"新建"
take_snapshot(pageId=3)                    # DOM 变了，uid 全部重取
fill(pageId=3, uid="2_4", value="测试单-001")
click(pageId=3, uid="2_9")                 # 点"保存"
wait_for(pageId=3, text=["保存成功"])
list_network_requests(pageId=3, resourceTypes=["xhr","fetch"])
list_console_messages(pageId=3, types=["error"])
get_network_request(pageId=3, reqid=12)    # 取 POST /api/v1/order/create 的 payload + response

# 4. 复现到异常即停，不要继续走 Golden Path
```

**取证粒度**：每执行一个用户可见动作 → 一组 `list_network_requests` + `list_console_messages`。攒到最后一次性拉，会因为页面轮询/自动刷新混入无关请求，跳点定位失败。

---

## 4. 取证时用哪个工具（断言定义以 `SKILL.md` 阶段 3 为准，本表只讲工具映射）

| 断言 | 用哪个工具取证 | 看什么 |
| :--- | :--- | :--- |
| 1 触发与可达 | `list_network_requests`（动作前后各拉一次，比对新增条目）、`list_console_messages(types=["error"])` | 有没有新增 XHR/Fetch；有没有 JS 异常（`TypeError`/`Cannot read`） |
| 2 请求与契约 | `get_network_request(reqid).requestBody` | 路径、Query、Body 字段；上游 `id`/`version` 是否带上；是否出现 `null`/`undefined`/`[object Object]` |
| 3 处理与落地 | `get_network_request(reqid)` 的 status + responseBody | HTTP 码、业务 `code`、返回实体里的 `status` |
| 4 生效与展现 | 再拉一次 `list_network_requests`（看有没有新的 GET）+ `take_snapshot`（看页面渲染） | 有无刷新请求；页面文本是否仍为旧值 |

**注意**：`take_snapshot` 看到的是 a11y 文本，能判断"页面上写的是草稿还是待审核"；颜色、置灰、图标这类视觉态用 `take_screenshot` 或 `evaluate_script` 读 `disabled`/`class`。

---

## 5. 登录态与测试环境

三种拿登录态的方式，按顺序尝试：

1. **复用已登录的持久 profile**：默认 profile 会保留 cookie，第一次手动（或 `new_page` 打开登录页后 `fill`+`click`）登录，后续会话仍在。
2. **脚本登录**：`new_page` 打开登录页 → `take_snapshot` 取输入框 uid → `fill` 账号密码 → `click` 登录 → `wait_for(text=["首页"])`。账号密码从用户当前会话上下文里取，不要自己编。
3. **接管用户自己的 Chrome**：用户以 `chrome.exe --remote-debugging-port=9222` 启动后，MCP 用 `--browserUrl http://127.0.0.1:9222` 连接。此方式下才是用户真实登录态，但需要用户先手动操作。

Token 注入场景：若接口走 Header 鉴权而非 Cookie，用 `evaluate_script` 把 token 写进 `localStorage`/`sessionStorage` 后 `navigate_page(type="reload")`。

---

## 6. 常见失败与处置

| 现象 | 原因 | 处置 |
| :--- | :--- | :--- |
| `click` 报 uid 不存在/失效 | 动作后 DOM 重建，旧 snapshot 作废 | 重新 `take_snapshot` 取新 uid |
| 元素在 snapshot 里找不到 | 元素在 iframe、Shadow DOM 或懒加载未渲染 | `wait_for` 等待文本出现；仍不行用 `evaluate_script` 直接查 DOM |
| 点完没反应、也没请求 | 被遮挡层挡住、按钮 `disabled`、或被前端校验拦住 | `take_screenshot` 看遮挡；`evaluate_script` 读 `el.disabled` |
| `list_network_requests` 为空 | 请求发生在导航之前，未保留 | 加 `includePreservedRequests=true` |
| 请求太多分不清哪条是目标 | 页面有轮询/埋点 | 用 `resourceTypes=["xhr","fetch"]` 过滤，并按 URL 关键字定位 reqid |
| 首轮调用超时（30s+） | `npx` 首次下载包 | 提前手动跑一次 `npx -y chrome-devtools-mcp@latest --help` 预热缓存 |
| 弹窗挡住后续操作 | `confirm`/`alert` | `handle_dialog(pageId, action="accept")` |
| 上传文件失败 | 用了 `fill` | 文件域必须用 `upload_file(uid=...)` |

---

## 7. 取证交付物清单

一次合格的分支 A 复现，必须能交出这些东西：

1. **步骤 → 请求** 对照表：每个 Step 的 `reqid`、Method、Path、HTTP 状态码。
2. 异常步的 **Request Payload 原文** 与 **Response Body 原文**（脱敏后可直接进 Bug 单）。
3. 异常步前后的 **Console error 原文**（含堆栈）。
4. 复现到异常时的 **页面快照或截图**。
5. 明确的**终止位置**：说明是在第几步停下，以及为什么判定它是首个异常跳点。
