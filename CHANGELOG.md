# 更新日志

本项目的所有重要变更都会记录在此文件。

格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## [1.0.1] - 2026-12-24

### Changed

- Rewrote `README.md` in English, with a concise overview of the two modes (Learning / Positioning) and the hard-gate design
- Clarified the project pitch in the README and repository description

## [1.0.0] - 2026-12-24

### 新增

- 首次发布：设备特性 Bug 回溯复现与定界 skill
  - 三层模型：Web 配置面 → Agent 控制面 → VPP 数据面
  - 原子操作库（A1–A16）与组合范式
  - 强门禁：1 道前沿（档案 lint）+ 4 道状态机（开案 / 复现 / 定界 / 归属）
  - 两种工作模式：学习特性（建档）、现象定位（五阶段 + AAR）
  - 脚本：`gate.py`、`archive_lint.py`、`api_inventory.py`
  - 参考资料：门禁细则、设备取证手册、日志映射、浏览器复现手册、建档模板与示例档案

[1.0.0]: https://github.com/king-no-crown/hunt/releases/tag/v1.0.0
[1.0.1]: https://github.com/king-no-crown/hunt/releases/tag/v1.0.1
