# 部件族模板采用 solidcraft-generator/2 格式

参数化模板不自定义格式,直接采用引擎上游的 `solidcraft-generator/2` 规范:一个 generator 是一个目录(`generator.toml` + 一份普通参数化设计 `.sc` + 可选脚本与 CSV 表),用户参数即 generator 参数,配置表一行对应一个型号,`[[template]]` 声明订货码模式。

> **术语更正(2026-12-06)**:`.sc` 不是一种文本 DSL,而是 ZIP 容器(内含 `container.json` + `document.json`)或纯 JSON 设计文件。官方原文描述为「modelled once in SolidCraft」——模型在引擎的 GUI 或命令接口里建立,而非手写源码。本 ADR 及 `docs/mvp-decisions.md` 中出现的「手写 `.sc`」应理解为「通过引擎接口生成 `.sc` 设计文件」。详见 `docs/research/sc-language-report.md`。

理由:ADR-0010 定的形态是「确定性推导器把意图记录执行为引擎命令序列」。若模板用 `generator/2`,这个推导器就是现成的 `generator.insert`,整块工作量省掉;还白拿 `generator.check`——它会跑声明的 `[[example]]`,对每个订货码做 parse → print-back → insert → measure,与声明值对照校验。手写推导器等于重新实现一遍这些,且没有对照校验的保护。另一个决定性细节:**插入后仍保持参数化**(官方表述 "Inserted parts stay parametric"),这正是 ADR-0005 要求的「几何是可再生成的投影」。

代价是绑死在 0.x 的格式上,且格式带硬限制——`generator.toml` ≤256 KiB、脚本 ≤32 KiB、单表 ≤5000 行、≤32 表、≤32 模板、≤32 示例,不许 `..` 与绝对路径、无网络无外部程序。对两个部件族的概念模型,这些限制远未触及。格式漂移的风险已被 ADR-0009 的「锁精确版本 + 契约测试」覆盖。

考虑过的替代方案:**自建模板 IR 再导出到 generator/2**——保留了换引擎的可迁移性,但要多写一层转换与它自己的测试,而 MVP 尚未验证产品价值,不值得为「一年后可能换引擎」预付三周。**完全自建格式 + 自写推导器**——放弃 `generator.check` 的对照校验,而那是成本最低的正确性保障。

## Consequences

- 模板资产(`.sc` 文件与 `generator.toml`)与引擎版本绑定。升级引擎时模板属于「契约测试」范围。
- 部件族的参数 schema 以 `generator.toml` 的 `[parameters]` 类型声明为准,不另立一套参数类型系统。
- `generator.*` 命令集本身也是版本敏感的(命令面已实测随 minor 漂移),模板目录需随引擎版本做快照测试。
- 若未来要换引擎,`generator/2` 目录里的「参数 schema + 配置表 + 订货码模式」仍是可迁移的部分,只有 `.sc` 模型文件需要重写。
