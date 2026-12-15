# SSMT4-Linux 资源仓贡献者指南

## 所有开发必读的 Git 规范

开始任何开发前，必须阅读并遵守本仓库的 [Git 与 GitHub 规范](CONTRIBUTING.md)。AI 新建的临时分支（如 `codex/*`）完成后必须先合入对应开发分支。功能工作直接归入 `development`，修复和测试分别经 `feature`、`test` 归入 `development`。验收通过后必须合入本地 `master` 并核实提交已纳入，不能只交付临时分支。只有明确获准同步或发布时，才能通过本地 `release` 将验收快照合入 `main`。
