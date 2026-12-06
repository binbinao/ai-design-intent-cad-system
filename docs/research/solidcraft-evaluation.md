# solidcraft 引擎调研(2026-12-06)

一手来源核实,用于 ADR-0009。由后台调研代理完成,以下为压缩摘要(模型输出,非用户材料);未验证项列于末尾。

## 形态与运行

- 完整参数化 3D CAD 应用(纯 Rust),非库、非服务;四种形态:桌面、浏览器(WASM)、headless CLI、MCP 服务器。README: https://github.com/tangency-labs/solidcraft
- 几何内核不进 Node/主应用进程;服务端驱动 = `solidcraft-cli mcp --headless` 子进程,或 `--http`(环回 MCP Streamable HTTP)。https://raw.githubusercontent.com/tangency-labs/solidcraft/main/docs/mcp.md
- 客户端:Python 包已发布 PyPI(`solidcraft` 0.56.0);TSX 零件库在 `typescript/`,npm 包未发布(registry 返回 Not found)。

## 几何与参数化

- B-rep 精确内核 solidcore(Rust 移植 NVIDIA SMLib / usd-brep,Apache-2.0),解析面/边 + NURBS;默认 mm、单位感知表达式、默认容差 1e-9。NOTICE: https://raw.githubusercontent.com/tangency-labs/solidcraft/main/NOTICE
- 完整参数化:可编辑特征时间线、参数 + 配置、草图约束求解器、面/边命名跨编辑保留。
- 校验基准:76 个公开参考件中 75 个体积/面积/质心/包围盒与解析值或 FreeCAD 一致(docs/oracle.md)。

## 自动化与 AI

- 命令面约 642 个命令 ID;MCP 工具含 `execute`、`batch`(原子/回滚/dry_run/expect 后置断言)、`measure`、`inspect_design`、`export`、`list_commands`/`describe_command`(JSON Schema 契约)。
- 内置 6 个 Agent Skills + 桌面 Agent Chat(ACP / OpenAI-Anthropic 兼容端点);`--param-check strict` 拼错键直接拒绝。
- 官方基准:生成式 Python 客户端 vs 纯 MCP 工具,31 任务成本降 60–66%(docs/python-api.md)。
- 无云端 text-to-CAD 服务;路线是「自带 agent、本地驱动、结果保持参数化可编辑」。

## 格式与许可

- 导出:STEP AP242、IGES 5.3、3MF、STL、OBJ、GLB/glTF、URDF、DXF(视图/草图/钣金展开)、图纸 SVG/PNG。导入:STEP AP203/214/242、IGES、网格体、FreeCAD .FCStd、Rhino .3dm、KiCad、DXF 草图。(docs/capabilities.md、docs/features.md)
- 图纸 PDF 导出未验收(docs/drawing-delivery.md);无 CAM。
- 代码双许可 MIT OR Apache-2.0(LICENSE-MIT / LICENSE-APACHE);品牌/图标另有 LicenseRef-SolidCraft-Brand,fork 以 SolidCraft 名义分发需书面许可。无商用限制。

## 成熟度与风险

- 20,052 stars / 2,883 forks / 363 贡献者 / 29,234 commits;仓库创建 2026-10-07,最近推送 2026-12-06;122 个 release(v0.1.0 → v0.56.0),日更。来源: https://api.github.com/repos/tangency-labs/solidcraft
- 官方自评 "Early but usable for simple parts";0.x minor 版本可能破坏前一版,MCP 文档明言命令 schema 与 CAD 结果不跨 release 锁定;装配自评 4/19,2D 图纸进行中。
- Tangency Labs 为纯开源组织,无公司主体/融资公开信息,无 SaaS 或托管 API。相关仓库:`solidcraft-part-generators`(选型码 → 零件)、`pcbcraft`、`fieldcraft`、`scx`。

## 与本项目的匹配

- 命中:参数化模板(ADR-0003)、意图记录(ADR-0005)、STEP 导出与质量属性(简化 BOM 的重量估算)、agent 建模-校验回路。
- 风险对策:锁定精确版本 + 命令契约测试(ADR-0009)。

## 未验证项

- 第三方评测/报道未能核实(WebSearch 多次返回空);docs.solidcraft.io 抓取不完整,文档质量结论基于仓库内 docs/。
- 未安装运行程序,运行时行为均来自 README/docs 声明。
- LICENSE-APACHE 未逐字核对(MIT 已逐字核对,NOTICE 已引用双许可)。
