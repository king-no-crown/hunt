# 模式一：学习特性（5 步）

> 由 `SKILL.md` 的「工作模式路由」进入。本文件只在**学习模式**任务中读取。
> 路径约定：本文件中的路径都相对 **skill 根目录**。

**目标**：把「用户真实操作过的流程」变成可复用的特性档案，含三层映射与生效判据。

---

1. **读模板 + 过门禁 0**：`references/archive/domain_template.md` 严格按结构填槽，先跑 §0 完备度自检。
   > **门禁 0**：结构完备、无 `[待补充]` / `[待确认]` / `[待实测]` 等占位符，且与 `archive_lint.py` 判定一致 → `正式`；否则填 `草稿`，定位模式按未建档处理（置信度上限「中」）。细则见 `references/gates.md` 的「门禁 0」节。

2. **接口捕获会话（`api_inventory(A15)`）**：三阶段——用户操作（agent 不打断）→ 捕获并推断语义（`python scripts/api_inventory.py nginx.log --normalize --detail`）→ 输出四列表给用户确认。细节见 `references/evidence/atoms.md` 的 A15。

3. **生效判据实测（必须学死）**：
   * 按下发前后各取一次快照：`vppctl` 与 `etcdctl`（**需认证**），查询方式见 `references/evidence/device_access.md`。
   * 两次差异 = 该特性的「期望值」。把 **下发接口 + 查询命令 + 期望结果** 三件套写进档案 §2。
   * 接口返回成功但查询不到对应状态时，标 `[待补充]`，禁止推测填槽。

4. **落盘**：`references/features/<特性>.md`，同步更新 `references/archive/_index.md` 路由行；新学到的查询命令补进 `references/evidence/device_access.md`。

5. **确认单**：把 §0 自检结果 + 四列接口表 + 生效判据三件套一起交给用户，再提**最多 2 个**盲区问题。

---

## 模式一的完成判据

- [ ] `archive_lint.py` 判 `正式`（或明确填了 `草稿` 并说明缺口）
- [ ] 档案 §2 的「下发接口 → 查询命令 → 期望结果」三件套齐全
- [ ] `references/archive/_index.md` 已新增/更新对应行
- [ ] 用户确认单已给出，盲区问题不超过 2 个
