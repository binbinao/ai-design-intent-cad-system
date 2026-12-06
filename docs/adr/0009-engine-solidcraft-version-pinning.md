# 引擎定案:采用 solidcraft,锁定精确版本

选用 solidcraft(纯 Rust 参数化 CAD 应用,headless CLI/MCP 形态)作为几何引擎,由子进程驱动,几何不进入主应用进程。理由:候选引擎中唯一把 agent 建模-校验回路做成第一公民(MCP `batch`/`expect`/`measure`/`dry_run`、内置 agent skills、严格参数 schema);参数化特征时间线、STEP AP242 导出、质量属性全部命中需求(ADR-0003、ADR-0005 与简化 BOM 的重量估算);代码为 MIT OR Apache-2.0 双许可,商用无限制。我们输出的是概念模型而非模具就绪件,0.x 不成熟的影响可控。事实依据见 `docs/research/solidcraft-evaluation.md`。

## Considered Options

- OCCT 系(CadQuery / pythonocc / replicad):更成熟,但 agent 建模与校验回路需全部自建,4–6 周内无法交付可演示系统。
- 暂缓引擎、先做几何无关的意图层原型:失去端到端验证,无法证明产品价值。

## Consequences

- 锁定精确版本(如 v0.56.0),升级 = 显式动作 + 契约测试通过才放行。
- 每个意图记录记载所用引擎版本,保证设计可复现。
- 官方明言 0.x 命令 schema 与 CAD 结果不跨 release 锁定,故命令契约以本地快照测试固定。
- **锁定必须用 `SOLIDCRAFT_CLI` 环境变量指向二进制绝对路径**:Python 包内的 `locate_cli` 会接受 `PATH` 上「同一 minor 或更新」的 CLI,因此单靠 `pip install solidcraft==0.56.0` 不能保证实际引擎版本(2026-12-06 实测,见 `docs/research/solidcraft-operational-report.md`)。
- **命令集随 minor 漂移已被实测到**:0.56.0 CLI 为 1078 个命令 ID,同日 release 的 0.55.0 web 构建为 1062 且缺 `inspect.thickness`。契约快照必须记录命令总数,作为版本漂移的哨兵。
- 单进程严格「持有单个设计」(`new_tab` 报错),多方案对比只能走 `inspect.parameter_variants` / `check_parameters` / `config.activate`,不能靠两个并存文档。这从架构上印证了 ADR-0010 的「子进程 + 确定性推导器」形态。
