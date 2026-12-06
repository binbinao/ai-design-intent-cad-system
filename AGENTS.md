# AGENTS.md

面向汽车注塑件的自然语言驱动 CAD 设计系统。半专业用户用自然语言表达设计意图，系统产出可制造的 3D 模型与生产数据。

## Agent skills

### Issue tracker

Issues 与 specs 存放在本 repo 的 GitHub Issues（`binbinao/ai-design-intent-cad-system`，使用 `gh` CLI）。See `docs/agents/issue-tracker.md`.

### Triage labels

使用五个 canonical triage roles：`needs-triage`、`needs-info`、`ready-for-agent`、`ready-for-human`、`wontfix`。See `docs/agents/triage-labels.md`.

### Domain docs

Single-context：repo 根目录 `GLOSSARY.md` + `docs/adr/`。See `docs/agents/domain.md`.

## 约定

- 命名 domain concept 时使用 `GLOSSARY.md` 中的术语，不要漂移到 glossary 明确标注 `_Avoid_` 的同义词。
- 与现有 ADR 冲突时明确指出冲突，不要静默覆盖。
- 本 repo 尚无代码，当前阶段产出以 domain docs（`GLOSSARY.md`、`docs/adr/`）为主。
