# OCCT 能力边界技术事实报告

调研日期:2026-12-06。范围:OpenCASCADE Technology(OCCT)作为「汽车注塑件自然语言驱动 CAD 系统」几何内核的能力事实核查。

## 0. 方法与阅读约定

**口径**

- 全文只陈述可核验事实与来源,不给选型建议。
- 标注约定:
  - **【事实】** 有官方文档、源码、issue、论坛原帖或公开基准直接支撑。
  - **【推测】** 由已查证事实推导,但无直接来源断言;不可当作事实引用。
  - **【未找到确证】** 检索后没有找到可引用的来源,明确标注,不做补全。
- 基准数字的取数优先级:同一基准存在「单内核页」与「多内核汇总页」两种视图,汇总页的列是**若干内核并排**、容易误读成 OCCT 的成绩。本报告**一律以单内核页(`/reports/<suite>/opencascade/`)为准**;两处冲突时在此显式记录,不做调和。

**来源质量分级**(影响同一「事实」的可靠度)

- **一级**:OCCT 源码/头文件注释、官方 refman、官方 release notes、OCCT/FreeCAD/CadQuery 的 issue 与 PR、官方论坛中维护者的回复。
- **二级**:第三方公开基准(brep-conformance、next.brep.io、opencascade.js BENCHMARKS)——有可复现方法,但非官方认可。
- **三级**:第三方博客/分析文章(如 cadshift 的内核横评、quaoar.su 的分析文档)。这类文本里有可交叉验证的 API 级断言(可信),也有未注明出处的计数(如「约 25 个开放 bug」),**引用时按三级处理**。

**版本语境**(影响所有结论的有效期)

- **【事实】** OCCT 8.0.0 于 2026-05-07 发布,是多年最大的一次版本跳跃,基准要求 C++17,新增 `BRepGraph`;后续有 8.0.1(2026-07-30)、8.0.2(2026-11-22)。来源:<https://github.com/Open-Cascade-SAS/OCCT/releases>
- **【事实】** 8.1 的里程碑到期日为 2027-01-15,截至调研时完成度约 37%(24/64)。来源:<https://github.com/Open-Cascade-SAS/OCCT/milestones>
- 含义:**下列「能力有/无」的结论必须以 8.0.2 为基线读**。7.x 时代的论坛结论(尤其拔模、圆角)在 8.x 有部分被修掉,后文逐条区分。

**一条与本报告主题相关的仓库状态说明**

- **【事实】** 本仓库 `docs/adr/0009-engine-solidcraft-version-pinning.md` 记录的引擎决策是 solidcraft(纯 Rust,headless CLI/MCP),并明确把「OCCT 系(CadQuery / pythonocc / replicad)」列为 **Considered Options 中被否的选项**,理由是 agent 建模-校验回路需全部自建。见 `docs/adr/0009-engine-solidcraft-version-pinning.md` 与 `docs/research/solidcraft-evaluation.md`。
- **本报告的定位(2026-12-06 裁定)**:引擎已确认以 ADR-0009 的 solidcraft 为准,OCCT 不予采用。因此本文件**不作为选型依据,而是作为 ADR-0009「否决 OCCT 系」这一判断的证据材料**保留——ADR-0009 原文只说 OCCT「更成熟但回路需自建」,未展开其能力边界;本报告补上了这部分可核验事实(拔模/分型/拓扑命名/圆角鲁棒性),使该否决可被复查而非仅凭印象。
- 报告最初按「MVP 用 OCCT」的前提调研,写作时 ADR 编号尚为 0006;现已随 ADR 重编号修正为 0009,正文其余结论不受影响。

---

## A. 参数化模板建模能力

### A1. OCCT 原生支持哪些特征建模能力

先给出一个前置事实,它决定了下面每一条怎么读:

- **【事实】** OCCT 是几何内核/工具库,不是 CAD 系统。它提供 B-rep 几何、布尔、求交、偏移、三角化、STEP/IGES 读写,但**不提供特征树、参数化重建、约束求解器**这一类应用层机制。官方 README 的定位是「a software development platform providing services for 3D surface and solid modeling, CAD data exchange, and visualization. Most OCCT functionality is available in the form of C++ libraries.」<https://github.com/Open-Cascade-SAS/OCCT> ;同义表述见 <https://www.classcad.ch/docs/architecture/classcad_and_smlib/>(「A Kernel Alone Is Not a CAD System」:内核给 B-rep、求交、blend、offset、三角化,但「does not provide application-level CAD behavior: Feature history and parametric rebuild, Stable references across topology changes, assemblies, constraints, drawings」)。
- **【事实】** 检索 OCCT refman 的包清单与建模指南,找不到「特征树 / feature tree」「参数化重建调度」「2D 约束求解器」对应的官方模块;官方论坛对「OCCT 支持参数化建模吗」的答复是「it's not a direct part of the kernel itself」(见 A2)。<https://dev.opencascade.org/doc/occt-7.1.0/overview/html/occt_user_guides__modeling_algos.html> 、<https://occt3d.com/dev/content/parametric-modelling/>
- 因此下表的「支持」一律指**几何算子层面的支持**,不等于「有一个特征命令、可回滚、可改参数重算」。

| 能力 | OCCT 对应 API | 支持程度 | 已知缺陷 / 限制(均出自官方文档或 issue) |
| --- | --- | --- | --- |
| 拉伸 extrude | `BRepPrimAPI_MakePrism` | **原生支持**,稳定 | 文档无重大限制;属「线扫掠」原语 <https://dev.opencascade.org/doc/occt-7.1.0/overview/html/occt_user_guides__modeling_algos.html> |
| 旋转 revolve | `BRepPrimAPI_MakeRevol` | **原生支持**,稳定 | 同上;角度默认 2π |
| 扫掠 sweep | `BRepOffsetAPI_MakePipe` / `MakePipeShell` | **原生支持,但有条件** | `MakePipe` 只支持 **G1 连续**的脊线(「this implementation is limited to spines with smooth transitions」)。`MakePipeShell` 的默认过渡模式 `BRepBuilderAPI_Transformed` **文档明说假设生成自交壳体**(「This mode assumes building a self-intersected shell」);`RightCorner` 仅在相邻两段交线连通且共面时有效;`RoundCorner` 仅在 profile 严格正交于脊线(`WithCorrection=True`)时才保证正确。来源:<https://occt3d.com/dev/doc/refman/html/class_b_rep_offset_a_p_i___make_pipe_shell.html> ;建模指南原文「limited to spines with smooth transitions, sharp transitions are precessed by BRepOffsetAPI_MakePipeShell ... continuity must be G1」<https://dev.opencascade.org/doc/occt-7.1.0/overview/html/occt_user_guides__modeling_algos.html> |
| 放样 loft | `BRepOffsetAPI_ThruSections` | **原生支持,但有条件** | 用 `CheckCompatibility(true)`(默认)统一各截面边数并避免扭转;该机制「often fails」(OCCT 论坛回复原话:the algorithm by default tries to avoid twisting ... Unfortunately, this procedure often fails)<https://occt3d.com/dev/content/brepoffsetapithrusections-reverses-direction-half-wires/> 。另有未修 issue:两同拓扑闭合线放样得到扭转自交面,且 `BRepCheck_Analyzer` 报 valid(体积约为应有值 9%)<https://github.com/Open-Cascade-SAS/OCCT/issues/1315> |
| 抽壳 hollow | `BRepOffsetAPI_MakeThickSolid`(`MakeThickSolidByJoin`) | **原生支持,缺陷明确** | 官方参数说明:`Intersection=true`「has not been completely implemented and therefore is **not recommended for use**」;`SelfInter`「this functionality is **not yet implemented**」;警告「the warnings are the same as for MakeOffsetShape」。来源:<https://dev.opencascade.org/doc/occt-7.3.0/refman/html/class_b_rep_offset_a_p_i___make_thick_solid.html> 。偏置算法本身的约束见 A1 附注 |
| 筋 rib | `BRepFeat_MakeLinearForm` | **有几何算子,无「特征」** | 文档:`creates a rib or a groove along a planar surface`,用 direction1/2 给轮廓加厚 <https://occt3d.com/dev/doc/refman/html/class_b_rep_feat.html> 。但它只是局部算子,没有「筋特征」的语义对象。**旁证**:FreeCAD PartDesign 至今**没有 Rib 工具**,请求仍 open(2022 起)<https://github.com/FreeCAD/FreeCAD/issues/7396> ;「thin extrusion / rib」总 issue 未实现 <https://github.com/mathmati/FreeCAD-RibTool> |
| 拔模 draft | `BRepOffsetAPI_DraftAngle`、`BRepOffsetAPI_MakeDraft`、`BRepFeat_MakeDPrism` | **存在,但有硬限制** | 见 B 节专章 |
| 倒角 chamfer | `BRepFilletAPI_MakeChamfer` | **原生支持,最稳的一类** | 公开基准中 chamfers **171/171** 全通过,含三个距离在角点、相邻圆角旁等用例 <https://springcraft-ai.github.io/brep-conformance/reports/1.0.0/opencascade/> |
| 圆角 fillet | `BRepFilletAPI_MakeFillet` | **原生支持,是 OCCT 最弱的一环** | 见下 |

**圆角的具体缺陷(逐个有来源)**

- **【事实】** 公开基准 brep-conformance(suite 1.0.0,OCCT 8.0.1.1)圆角通过 **418/627(66.7%)**,而倒角 171/171、布尔 1192/1253。来源:<https://springcraft-ai.github.io/brep-conformance/reports/1.0.0/opencascade/>
  - 注:suite 2.0.2(OCCT 8.0.2)单页的 booleans / chamfers / fillets 三项计数与 1.0.0 **完全一致**(1192/1253、171/171、418/627),但 modify(368/490 → 421/612)、constructions(278/448 → 279/448)、parts(40/56)不同,总例数 3487 → 3650。说明**部分用例结果被沿用而非重新测量**;引用分项数字时须标明 suite 版本。<https://springcraft-ai.github.io/brep-conformance/reports/2.0.2/opencascade/>
- **【事实】** 失败集中在:圆角跨越并集结果(after-a-union 3/20)、近乎平边(nearly-flat-edge 3/13,报「There are no suitable edges for chamfer or fillet」)、筋宽正好等于圆角直径(rib-radius-exactly-half-width 0/9)、圆角吞掉微小面(round-swallowing-a-tiny-face 0/12)、抽壳后圆角(shell-after-fillet 13/20 通过,7 例 shell failed)。同一页。
- **【事实】**「两个圆角相切相接、中间没有线面残留」长期失败(OCCT 老 tracker #0025478,「Fillets can not touch」,10 年未修)<https://occt3d.com/dev/tickets/0025478/> 。该问题在 **8.1.0** 由 PR #1293 修(引入 `ChFi3d_RemoveConsumedFaces`,在 `ChFi3d_Builder::Compute()` 中删除被完全消耗的面并重新缝合)<https://github.com/Open-Cascade-SAS/OCCT/pull/1293> 。
- **【事实】** 但 8.1.0 的修复只覆盖「一次操作里两个对边圆角相接」;**分两次操作、后一个圆角把边完全包圆**的情形仍未修(FreeCAD issue #5561 的 2026-12-02 评论:「This was not fixed」)<https://github.com/FreeCAD/FreeCAD/issues/5561>
- **【事实】** 8.0.2 的修复方向仍是「圆角/偏移可靠性:missing obstacle edges and exhausted edge searches are handled before curve adaptors are constructed」这类打点修,不是算法重构。<https://github.com/Open-Cascade-SAS/OCCT/releases>(V8_0_2 条目)

**A1 附注:偏置/抽壳的官方约束(直接决定 `shell` 能不能用)**

`BRepOffsetAPI_MakeOffsetShape` 的官方警告(抽壳的底层是它):

1. 所有面必须是 **C1 及以上连续**;
2. 偏移量必须足够小,否则自交,「some offset surfaces may "turn inside out"」;
3. **「The algorithm may fail if the shape S contains vertices where more than 3 edges converge.」**;
4. 受曲面求交算法限制;
5. **C0 连续的 B-spline 直接抛 `Geom_UndefinedDerivative`**。

来源:<https://occt3d.com/dev/doc/refman/html/class_b_rep_offset_a_p_i___make_offset_shape.html>

- **【事实】** 另一条常被忽略的硬限制:公开基准里 `shell` 类别 24 例中 13 例被标 **unsupported,原因是「a shell with no open face is not supported」**——即**全封闭实体不能直接抽壳,必须先指定至少一个要移除的面**。来源:<https://springcraft-ai.github.io/brep-conformance/reports/1.0.0/opencascade/>(modify 段 `shell cases 24 result 11 13 unsupported`)
- **【事实】** 同一限制在论坛被独立复现:「BRepOffsetAPI_MakeThickSolid doesnt seem to like open shells, it prefers closed solids. I have been giving it an **empty list of faces to remove, however only a surface offset appears not a solid**.」<https://occt3d.com/dev/content/thick-solid-shell/>
- **【推测】** 对电子件外壳这类「盒体 + 开口」的件,这条限制通常不成问题(外壳本就有开口面);但对「要做出内腔的封闭体」,必须先构造开口或改用布尔挖腔。此条为推导,官方文档未直接这样表述。

### A2. OCCT 有没有「特征树 / 建模历史」概念?

结论:**没有应用层的特征树;有「单次算法内的形状演化历史」和「可选的文档框架 OCAF」。**

**(a) 内核层面只有「单步历史」,没有「特征序列」**

- **【事实】** 每个建模算法(继承 `BRepBuilderAPI_MakeShape`)暴露 `Generated(S)` / `Modified(S)` / `IsDeleted(S)`,即「输入子形状 → 输出子形状」的映射。来源:<https://dev.opencascade.org/doc/occt-7.5.0/refman/html/class_b_rep_builder_a_p_i___make_shape.html>
- **【事实】** 这些映射可汇聚成 `BRepTools_History` 对象(`Generated` / `Modified` / `IsRemoved`),但**只对 vertex / edge / face / solid 四类形状记录关系**,且只覆盖**一次**算法调用。来源:<https://occt3d.com/dev/doc/refman/html/class_b_rep_tools___history.html> ,头文件注释「The relations are kept only for shapes of types vertex, edge, face, and solid.」
- **【事实】** OCCT 官方论坛对「OCCT 支持参数化建模吗」的答复是:「This is possible with Open CASCADE ... To do so you need to use OCAF (and its part called topological naming). **Particular implementation will depend on how you will organize your OCAF-based data model. That is why it's not a direct part of the kernel itself.**」<https://occt3d.com/dev/content/parametric-modelling/>

**(b) 参数化重建的实现范式:每层自己维护 + 全量重算**

- **【事实】** OCAF 的定位:reference-key(标签)驱动的数据框架 + `TDF` 文档树 + `TFunction`「函数机制」。官方描述:「Function services aggregate data necessary for regeneration of a model. The function mechanism – available in the package TFunction – provides links between functions and any execution algorithms, which take their arguments from the data framework, and write their results inside the same framework.」<https://occt3d.com/dev/doc/overview/html/occt_user_guides__ocaf.html>
- **【事实】** OCAF 明确要求应用侧自己填「拓扑演化」:「After any modification of source boxes the application must automatically rebuild the naming entities: recompute the named shapes of the boxes (solids and faces) and fuse the resulting named shapes ...」并且「The 'correct' history of a used modeling operation serves the basis of naming mechanism. **It should be provided by the algorithm supporting the operation.**」<https://dev.opencascade.org/doc/occt-7.4.0/overview/html/occt_user_guides__ocaf.html>
- **【事实】** 三个生态样本分别走了三条路:
  - **FreeCAD**:不用 OCAF。官方开发者原话:「in the initial version we used OCC's document framework OCAF and its viewer but after a year or two we got into a dead end because documentation about OCC was very poor and we couldn't get it to work to extend OCAF with our own feature types. So, we decided to only use OCC's modeling capacities but develop our own application/document framework.」<https://devtalk.freecad.org/t/what-freecads-document-improved-or-added-compared-to-occs-ocaf/6454> ;机制是 `App::DocumentObject` 的 `OutList`/`InList` + 拓扑排序重算 <https://freecad.github.io/SourceDoc/d1/d2d/group__DocumentObjectGroup.html> ,`Document::recompute()` 里 `boost::topological_sort` <https://github.com/FreeCAD/FreeCAD/blob/23d8820582dfe8cdc011995855ded95266eec6e2/src/App/Document.cpp>
  - **CadQuery / build123d**:根本没有「重建」概念——模型就是一段 Python 脚本,**改参数 = 重跑脚本**。旁证:build123d 社区为「缓存已建几何」专门开了 POC issue,讨论如何用 `inspect.getsource()` 判断是否需要失效缓存,并指出「Unless the function is 'pure' and doesn't depend on other(non-cached) functions and global variables」才有可靠性 <https://github.com/gumyr/build123d/issues/801> ;CadQuery 侧对应的是「Modeling Context」讨论(是否存够信息随时重生成 vs 存每个状态的模型)<https://github.com/CadQuery/cadquery/discussions/1112>
  - **pythonocc**:`pythonocc-core` 提供 OCAF 的 SWIG 封装(`TDocStd_Application` 等),即把 OCAF 原样暴露,不做应用框架 <https://github.com/tpaviot/pythonocc-core/blob/master/NEWS>
- **【事实】** 8.0 新增的 `BRepGraph` 把「历史」变成图的一层,可 `Absorb()` 吸收 `BRepTools_History`,并跟踪 Modified/Generated/Deleted/Replaced;`BRepGraph_LayerParametric` 是「图拥有的参数化生成器」基类(已有 box / plane / loft 等具体层)。来源:<https://github.com/Open-Cascade-SAS/OCCT/discussions/1170> 、<https://occt3d.com/dev/doc/refman/html/class_b_rep_graph___layer_history.html> 、<https://occt3d.com/dev/doc/refman/html/class_b_rep_graph___layer_parametric.html>
- **【推测】** `BRepGraph` 是 OCCT 官方第一次在内核里给出「可重建的参数化层」原型,但它 2026-05 才发布,具体层只有很少几种原语,离「任意特征序列 + 回滚」还有距离。此判断为推导,官方未宣称它是通用特征树。

### A3. 成熟参数化模板方案的逐一查证

| 方案 | 是什么 | 成熟度(可核验) | 许可证 | 服务端 headless |
| --- | --- | --- | --- | --- |
| **CadQuery** | 基于 OCCT 的 Python 参数化 DSL,`Workplane` 流式 API + selector | **2.8.0,2026-06-20 发布**;changelog 明确「Free function API is not considered experimental anymore」,并已迁到 OCP 7.9 <https://github.com/CadQuery/cadquery/releases/tag/v2.8.0> 、<https://github.com/CadQuery/cadquery/blob/master/changes.md> | **Apache-2.0** | **可以**。纯 Python 进程,无 GUI <https://cadagen.com/en/blog/build123d-vs-cadquery> |
| **build123d** | CadQuery 派生后重构的「Pythonic」B-rep 框架,代数式 + builder 双风格 | **0.14.0,2026-12-04**;1.0 里程碑仍 open(14 个未闭 issue,87%)<https://github.com/gumyr/build123d/milestones> ;0.14.0 自带 breaking changes(空形状语义、`Plane.rotated` 语义)且宣告 **0.15.0 换内核绑定 `OCP` → `nanocct`** <https://github.com/gumyr/build123d/releases/tag/v0.14.0> | **Apache-2.0** | **可以**,且官方提供 `novtk` wheel(无 VTK 依赖) <https://github.com/cadquery/ocp-build-system> |
| **FreeCAD PartDesign + Expression Engine** | 完整特征树(Pad/Pocket/Revolution/Groove/Loft/Pipe/Thickness/Draft/Fillet/Chamfer)+ 表达式引擎(可绑 Spreadsheet 单元格,单位感知) | **1.x 已发布**;TNP 缓解算法并入 1.0 <https://github.com/FreeCAD/FreeCAD-documentation/blob/main/wiki/Release_notes_1.0.md> ;表达式引擎文档 <https://github.com/FreeCAD/FreeCAD-documentation/blob/main/wiki/Expressions.md> | **LGPL-2.1-or-later** <https://github.com/FreeCAD/FreeCAD/blob/main/src/App/Application.cpp> | **可以**:`freecadcmd script.py`,无 Qt/Coin3D/OpenGL,不需要 `DISPLAY` <https://reqrefusion.github.io/FreeCAD-Documentation-html/wiki/Headless_FreeCAD.html> 。已有第三方把它包成常驻 worker 的 MCP(<https://github.com/pitbuild/freecad-mcp-headless>),说明「单进程常驻 + 改参数 + `doc.recompute()`」这条路可行 |
| **OCAF / TDF** | OCCT 官方应用框架:文档树、属性、引用键、拓扑命名、撤销、持久化 | **是官方组件但非「参数化方案」**;官方措辞是「particular implementation will depend on how you organize your OCAF-based data model」<https://occt3d.com/dev/content/parametric-modelling/> 。FreeCAD 用过又放弃(见 A2) | **LGPL-2.1 + OCCT 例外** | **可以**(纯 C++,无 GUI 依赖),但需要自己写 feature driver |

**关于 OCAF 是否就是「官方参数化方案」的判断**

- **【事实】** OCAF 提供的是**参数化的基础设施**:reference-key 解决「几何会变、附加数据要跟住」的问题(官方原话:「When the geometric model is parameterized ... the geometry is highly subject to change. In order to maintain the attachment of application data, the geometry must be distinguished from other data.」),`TFunction` 解决「依赖与重算」,`TNaming` 解决「面/边跨重建的身份」。
- **【事实】** 但它**不含**特征类型库、不含特征序列编辑器、不含「改一个参数自动重算下游」的成品调度器;官方示例(nail = cone + 2 cylinders)是手写 3 步:建数据树 → 写接口 → 写函数驱动 <https://occt3d.com/dev/doc/overview/html/samples__ocaf_func.html>。
- **【事实】** 社区对其可用性的评价偏负面且一致:FreeCAD 拓扑命名项目负责人称 TNaming「is rather cumbersome to use」「rather difficult to debug」「poor documentation on OpenCasCade's part」<https://devtalk.freecad.org/t/freecad-ocaf-and-reinventing-the-wheel/3655> ;另一帖称其是「black box」「poorly documented and rather cryptic」<https://devtalk.freecad.org/t/python-topological-namer-tracker/2955> 。
- **【推测】** 因此把 OCAF 理解为「官方提供的参数化底座」比「官方参数化方案」更准确;选它等于选「自己实现特征系统,但复用其命名与持久化」。

**OCCT 8 的替代品**:`BRepGraph`(见 A2)是官方给「参数化 + 历史」的新载体,但截至 8.0.2 具体参数化层只有 box/plane/loft 等少数生成器。

---

## B. 拔模角(draft angle)

### B1. OCCT 有没有原生 draft 特征?三个 API 各是什么

**结论:有三个不同层次的 API,没有一个等同于商业内核里的「拔模特征」。**

**(1) `BRepOffsetAPI_MakeDraft` —— 只生成拔模曲面,不生成实体**

- **【事实】** 构造函数要求 `Shape` 必须是 `Wire`、`Face` 或**带自由边界的** `Shell`,否则抛 `Standard_NotDone`;结果类型是 `TopoDS_Shell`。来源:<https://dev.opencascade.org/doc/occt-7.1.0/refman/html/class_b_rep_offset_a_p_i___make_draft.html>
- **【事实】** 官方 tracker 明确回复过「用错了 API」:「BRepOffsetAPI_MakeDraft algorithms **does not create solid objects, only surfaces**.」<https://occt3d.com/dev/tickets/0023283/>
- **【事实】** 社区因此认为它难以接回实体:「Requires free boundaries of the face to be drafted, so it would probably be very complicated to connect the drafted surface back to the original solid」<https://devtalk.freecad.org/t/placing-a-draft-on-a-surface/567>

**(2) `BRepOffsetAPI_DraftAngle` —— 在已有实体上拔模,限制最硬**

- **【事实】** 只处理 **planar / cylindrical / conical** 三类面。来源:<https://dev.opencascade.org/doc/occt-7.4.0/refman/html/class_b_rep_offset_a_p_i___draft_angle.html>
- **【事实】** 官方警告原文:「**Do not use shapes, which with a draft angle added to a face would modify the topology.** This would, for example, involve creation of new vertices, edges or faces, or suppression of existing vertices, edges or faces.」——即**拔模不允许改变拓扑**。
- **【事实】** 相切传播是强制行为:「Any face, which is continuous in tangency with the face to be tapered, will also be tapered. **These connected faces must also respect the above criteria.**」——相切邻居也必须满足「非平面/柱/锥」或「不改拓扑」的条件。
- **【事实】** 逐面 `Add()`,必须查 `AddDone()`;失败后需 `Remove()` 才能继续,但 `Remove()` 本身有缺陷:失败的 face 未被加入内部 map,`Remove()` 会抛 `Standard_NoSuchObject` 且不清 `badShape`,此后每次 `Add()` 都因 `badShape` 非空而抛异常,只能 `Clear()` 重建。来源:2012 年在 OCE 仓库的报告与源码定位(作者 wmayer,FreeCAD 维护者)<https://github.com/tpaviot/oce/issues/325> ,同帖讨论 <https://devtalk.freecad.org/t/placing-a-draft-on-a-surface/567>
  - 该 OCE issue 以「fix would be touchy、希望提交给 OCCT 官方」为由关闭,**未修**。<https://github.com/tpaviot/oce/issues/325>
  - **【未找到确证】** 现行 OCCT(7.4 / 8.x)是否仍存在此行为:官方 refman 仍只写「`AddDone` 返回 false 时用 `ProblematicShape()` 取问题面、用 `Remove()` 撤销」,未提及该缺陷;检索不到对应的 OCCT 官方 issue 或修复记录。**按「缺陷仍在、未获确认已修」处理。**

**(3) `BRepFeat_MakeDPrism` —— 「带拔模的拉伸/挖槽」,是三者中最接近注塑用法的一个**

- **【事实】** 语义:在基体 `Sbase` 的某个面 `Pbase` 上,以 `Skface` 为草图面,按角度 `Angle` 做凸台或凹槽,方向**自动取基面法向**;可 `Perform(Height)` / `Until` / `From,Until` / `ThruAll`。来源:<https://dev.opencascade.org/doc/occt-7.5.0/refman/html/class_b_rep_feat___make_d_prism.html>
- **【事实】** 限制:**必须有支撑基体**(「Requires a support, so it cannot be used for the first solid of a cast part」)<https://devtalk.freecad.org/t/placing-a-draft-on-a-surface/567>;**不支持草图内的孔/内轮廓**——CadQuery 将其标记为 `OCC kernel issue`,建议「make two dprism and cut the inner dprism from the outer one」<https://github.com/CadQuery/cadquery/issues/1080>
- **【事实】** FreeCAD 的 PartDesign Draft 工具自 0.13 起可用;当时的实现说明明确对应的是 `BRepOffsetAPI_DraftAngle` 的语义(「opencascade does have a draft feature where you can have a **selection of faces, a neutral plane and specify a draft angle**」),工具参数也是 Draft angle / Neutral plane / Pull direction,而非 DPrism <https://tracker.freecad.org/view.php?id=303> 、<https://github.com/FreeCAD/FreeCAD-documentation/blob/main/wiki/PartDesign_Draft.md> 。其 wiki 明确警告:「The Draft tool will only work on faces that are **not tangentially connected** to other faces. A common mistake is to attempt to apply draft to a face that already has a fillet applied to it.」

### B2. 拔模失败的原因与频率

**频率:【未找到确证】。** 检索不到任何公开的失败率/百分比统计(官方发布说明、tracker、论坛、基准都没有)。brep-conformance 里 draft 相关样本量太小且过于规整:`draft` 24 例全部通过(中位 16.3 ms);而 `draft-until-faces-meet`(**拔模面一直延伸到与相邻面相交**)整行被标为 `refused`,原因是 `draft: failed: draft failed`,中位 1.57 ms(快速失败而非超时)。`molded/drafted-boss-and-rib` 仅 1 个用例。也就是说「小角度、有限高度」的拔模在基准里没问题,「拔到面相交」这一档没有一个通过——但这仍不足以推断真实件上的失败率。
  - **取数说明**:该页的行格式为「cases N · result P · F · 类别 · why 原因 · median time」,而 `draft-until-faces-meet` 这一行的数字列本身有歧义(`result 24 refused`,未给出 refused 的计数)。**能确证的只有「该行的失败原因是 `draft failed`、且中位耗时 1.57 ms」**;「24 例全失败」是按同页其它行(shell / shell-rounded-box 等)的写法类推,属**推定**。

**失败原因:【事实】以下每条都有具体来源。**

| 失败模式 | 证据 | 状态 |
| --- | --- | --- |
| 拔模导致拓扑变化 → 直接不允许 | 官方文档警告(B1-2) | 设计限制,不会修 |
| 面与相切邻居混合(圆角旁、孔旁) | FreeCAD wiki 警告 + `PartDesign Draft` 只接受非相切面;issue「Make PartDesign Draft work on faces that ARE tangentially connected」**open,2023 至今**,2026-09 评论在 OCC 8.1.0.dev 上仍复现 <https://github.com/FreeCAD/FreeCAD/issues/9762> | 未修 |
| 拔模面是「双锥」,与内圆柱面产生多段不相连交线,取不到需要的那段 | OCCT tracker #0032857,由 FreeCAD 用户报告,调试到 `Draft_Modification_1.cxx:921` <https://occt3d.com/dev/tickets/0032857/> | 未修 |
| 一般性「draft on face fails」 | OCCT tracker #0028739,2017 提交、2017-08 确认复现,**状态 new/open** <https://occt3d.com/dev/tickets/0028739/> | 未修 |
| 大角度(如 45°)+ 圆角矩形端面,随机产生伪面/无效实体 | FreeCAD #34293(2026-11),定位到 `Draft_Modification::Perform()`:椭圆方向取反 → 参数区间变成 `0 - 1.5π`,校验循环被跳过 → 走长弧;「one must note that this behavior is very randomized」<https://github.com/FreeCAD/FreeCAD/issues/34293> | 未修(有人准备 upstream 补丁) |
| 带孔实体拔模后几何破裂 | 用户实测贴,回复归因 OCCT 内核限制 <https://www.reddit.com/r/FreeCAD/comments/1o3zsxo/creating_a_draft_on_an_object_with_a_hole_breaks/> | — |
| 拔模面与已有特征相交处失败 | FreeCAD #5649 / OCCT #0032857 同源 | 未修 |
| **「拔模到相邻面相交为止」这一档在公开基准里整行 refused** | brep-conformance 用例名 `draft-until-faces-meet`,原始行 `cases 24 result 24 refused why draft: failed: draft failed median time 1.57 ms`。可确证:失败原因 `draft failed`、中位 1.57 ms(快速失败)。不可确证:具体失败例数(该行数字列有歧义)。同基准普通 `draft` 用例 24 例全部通过。 | 基准事实,非 issue |

**业界绕过方案:有,而且是主流做法。**

- **【事实】** 把拔模做进基础几何,而不是事后加特征——这是 FreeCAD 用户的明确经验。OCCT/FreeCAD issue #8160 中,用户原话:「I do use drafts too. However, **I prefer to use the taper at the feature generation when possible. I find it a lot more robust.** With drafts, as any other dress up feature, changes after-the-fact often break the design.」<https://github.com/FreeCAD/FreeCAD/issues/8160>
- **【事实】** 这条路线在工具层面已被固化:FreeCAD 0.20 起 Pad/Pocket 对话框直接带 taper angle <https://github.com/FreeCAD/FreeCAD-documentation-docusaurus/blob/main/src/pages/release-notes/release-0.20.md> ;build123d 0.14 把 `taper` 语义改为「先直拉伸,再做 draft」,并注明「sharp concave corners stay sharp, sides are planes and cones where they were B-splines」——即用「拉伸 + 拔模」组合替代真锥形拉伸 <https://github.com/gumyr/build123d/releases/tag/v0.14.0>
- **【推测】** 对本项目的直接含义:**模板里把拔模写进基础几何的构造参数(锥度随高度线性变化),而不是在成品实体上调用 `DraftAngle`**,能绕开 B1/B2 里绝大多数失败模式;代价是几何构造模式被固定,「事后改拔模角」需要重跑构造而非改一个特征参数。此为推导,无来源直接断言。

### B3. 分型面(parting line / parting surface)与 undercut

**结论:OCCT 没有分型面/分型线/undercut 检测的原生能力;只有「按边/线切分实体」这一个零件级算子。**

**(1) `BRepFeat_SplitShape` 确实存在,但它只是「切」**

- **【事实】** 官方描述:wires 或 edges「are cut out and projected to a plane outside or inside the basis shape」,重建后给出 `Left()` / `Right()` 两侧。来源:<https://occt3d.com/dev/doc/refman/html/class_b_rep_feat___split_shape.html>
- **【事实】** 它**不做**分型方向判定、不做 face 分类、不做 undercut 检测。build123d 用它实现的只是 `split()` / `split_by_perimeter()`(按周长边切面/壳)<https://build123d.readthedocs.io/en/latest/_modules/topology/two_d.html>
- **【事实】** 没有 `BRepFeat_` 前缀之外的分型模块。商业模具模块的分型面/型芯型腔/滑块/镶件在 OCCT 中**没有对应包**;检索到的 OCCT-based 模具项目(Mould3r)是自己用布尔「从两块毛坯里减掉零件和浇注系统」,不是调用内核的分型 API <https://github.com/kalvadra/mould3r-alpha>

**(2) 分型方向分析 / undercut 检测:业界都是自建**

- **【事实】** 算法本身是公开的确定性流程:按 `sign(n · d)` 把面分为上半/下半,取跨类边链成环,即分型线。<https://algorithm.tamnd.com/parting-line-generation/> (引 Fu/Nee/Fuh 2002)
- **【事实】** OCCT 生态里的实现都是「自建」:
  - `dfm-agent`(Python,自述用 cadquery 造测试件):解析 STEP → 自动算最优拔模方向 → 按 face normal 分类 Core/Cavity/Undercut → 推导闭合平面分型环;并用一份实际开过的 GrabCAD 侧抽芯模具验证分型面 z=0 对齐 <https://github.com/Vivek-Boora/dfm-agent>
  - `Palmetto`(MIT,自述):基于 Analysis Situs 的 AAG 特征识别 + Intel Embree 射线法体素 undercut 检测 <https://github.com/connorkapoor/Palmetto>
  - `FreeCAD-DFM-Workbench`(LGPL-2.1,alpha):拔模角、壁厚、undercut、尖角,失败面高亮 <https://repolode.com/en/repo/ryankembrey/FreeCAD-DFM-Workbench>
  - `vcad-kernel-dfm`(Rust):`draft_deg < -0.5` 判 undercut,属纯法向启发式 <https://docs.rs/crate/vcad-kernel-dfm/latest/source/src/rules/mold.rs>
  - `Mould3r`(C++/wxWidgets + OCCT):不做 undercut 判定,直接假定毛坯已分半,用布尔把零件与浇注系统从两半毛坯里减掉 <https://github.com/kalvadra/mould3r-alpha>
- **【推测】** 上列四项均为**小型/单人项目**(多数 star 数为 0–1、无公开用户群),不能作为「业界成熟方案」的证据;它们的价值在于证明「这条路可行」而非「这条路已有成品」。此为推导。
- **【事实】** 商业侧的分型/undercut 也不是内核 API,而是模具模块:SolidWorks 的 Draft Analysis / Undercut Analysis / Parting Line / Shut-off / Tooling Split 是一串独立工具 <https://help.solidworks.com/2026/english/solidworks/sldworks/c_Mold_Design_Tools_Overview.htm> ;TopSolid'Mold、VISI Mold、Cimatron 同类 <https://www.topsolid.com/en/products/topsolidmold> 、<https://pmtechnologies.com/visi/mold/>
- **【事实】** Analysis Situs 把「面可达性(undercut)」「厚度」「间隙」放在**商业 DFM 扩展**里,开源核心不含;且明确「Analysis Situs SDK would not report any issues based on the proportions, angles or absolute values ... such "implicit" DFM rules have to be defined at the level of the client application」<https://www.analysissitus.org/featuresext/features_dfm-about.html>
- **【推测】** 因此「分型面」这一项不是「OCCT 比商业内核差」的问题,而是「所有内核都不提供、由模具应用层自己实现」的问题;OCCT 的差距在于**没有现成模具模块可买/可借用**,而 Parasolid 生态有 SolidWorks/NX/TopSolid 这些成品。此对比为推导。

---

## C. 与自由特征叠加(逃生舱)

### C1. OCCT 布尔运算的鲁棒性

**结论:布尔是 OCCT 相对最强的一环(公开基准 95.1%),但失败模式明确且可复现。**

- **【事实】** brep-conformance 1.0.0:OCCT 8.0.1.1 booleans **1192/1253(95.1%)**,整体 81.0%(3487 例);<https://springcraft-ai.github.io/brep-conformance/reports/1.0.0/opencascade/> 。suite 2.0.2(OCCT 8.0.2)整体 80.4%(3650 例),其中 `parts`(支架/壳体/注塑件等整件类)**40/56**。<https://springcraft-ai.github.io/brep-conformance/reports/2.0.2/opencascade/>
  - **取数冲突(显式记录,不调和)**:2.0.2 汇总页 `parts` 一行写作「44」+ 四个 100%,但那四列是 springrep / cadrs / next.BREP / kentron,**不含 OCCT**;OCCT 单页为 40/56。两处连「parts 的用例总数」都不一致(44 vs 56),原因未能确定。本报告一律采用单页数,并把该冲突留在原处。
- **【事实】** 失败/超时的具体类别(同上页面,均为 result 数 < cases 数):
  - `overlap/spheres` 34/40(体积/矩偏差超限)
  - `tolerance/spheres-overlapping-by-a-hair` 33/40
  - `touching/along-a-line` 23/32
  - `sequences/drilled-plates` 15/20(**5 例 `classify` 超过 120 s 超时**)
  - `coincident/thread-*` 系列全部失败且中位耗时 85–114 s
  - `scale/far-from-origin-*`、`scale/microns-to-metres-*` 多例失败——**远离原点/跨尺度是明确的脆弱区**
- **【事实】** 官方对输入的前置要求:「Each group can contain any number of shapes, but each shape should be **valid in terms of `BRepCheck_Analyzer` and `BOPAlgo_ArgumentAnalyzer`**.」<https://occt3d.com/dev/doc/refman/html/class_b_rep_algo_a_p_i___boolean_operation.html>
- **【事实】** 已知的失败根因类别(有 OCCT 官方开发者参与的公开分析文档):
  - **共面/重合几何**是首要问题。FreeCAD #15599(圆锥 360° 与 pad 的 common 失败)分析结论:「it's a problem with **co-planar faces**. And this is a general problem with OCC we very frequently see with boolean operations.」<https://github.com/FreeCAD/FreeCAD/issues/15599> ;同帖指出 7.6.3→7.7.2→7.8.1 均存在,规避办法是**把圆锥绕轴转 90°** 让接缝错开 <https://github.com/FreeCAD/FreeCAD/pull/15931>
  - 官方分析文档列举了 4 个「无法解析的面重叠干扰」issue:#25714(fuse 结果拓扑非法)、#25082(Windows/Linux 结果不同)、#25755、#25771;并指出「the only meaningful robustness criteria can be formulated as follows: Boolean Operation has to return a topologically correct result on the topologically correct inputs」<https://quaoar.su/files/papers/cascade/2025-03-Booleans.pdf>
  - **fuzzy 不是万能药**:官方指导是「measure the value of the gap ... slightly increase it ... and pass it to the algorithm」;fuzzy 值大于某些边长度会反而变坏(论坛实测:1e-3 → 大量错误,1e-7 → 正确)<https://occt3d.com/dev/content/boolean-operations-search-robust-process/> 。官方 fuzzy 说明见 <https://web.archive.org/web/20210818115902/https://dev.opencascade.org/content/fuzzy-boolean-operations>
  - **验证工具的选择**:`BRepCheck_Analyzer` 无法检布尔特有缺陷;`BOPAlgo_ArgumentAnalyzer` 会误报;建议只在出现 warning 时跑 `BRepAlgoAPI_Check`(它组合两者)<https://occt3d.com/dev/content/boolean-operations-search-robust-process/>

### C2. 「在参数化几何上叠加手工特征,再改参数重生成」

**结论:这个模式有人做过,而且 FreeCAD 把它做成了正式模型;但关联保持(命名)是全部难点。**

- **【事实】** FreeCAD 的 `PartDesign::Body` 有 `BaseFeature` 属性:「an external shape used as the first PartDesign Feature in the Body」,可以是一个**导入的 STEP 实体**,后续 PartDesign 特征叠加其上;因为 link 是参数化的,源对象变化时 clone 会重算 <https://github.com/FreeCAD/FreeCAD-documentation/blob/main/wiki/PartDesign_Body.md> 、<https://robertmassaioli.github.io/freecad-docs/part-design/tools/clone/>(「Because the link is parametric, the clone recomputes every time the source changes shape or placement」)
- **【事实】** `SubShapeBinder` 用于跨 Body 引用外部几何,并且「A SubShapeBinder that is not nested in a Body can be used as the Base Feature for a new Body」<https://github.com/FreeCAD/FreeCAD-documentation/blob/main/wiki/PartDesign_SubShapeBinder.md>
- **【事实】** 但「关联丢失」在这条路上是常态,而不是例外:FreeCAD wiki 直言「In PartDesign, if a feature is supported on a face (or edge or vertex), the feature may break if the underlying solid changes size or orientation, as the original face (or edge or vertex) may be internally renamed.」<https://github.com/FreeCAD/FreeCAD-documentation/blob/main/wiki/Topological_naming_problem.md>
- **【事实】** 另一条被实际采用的工程化对策:**不存持久命名,存三维点,重建时按距离重新解析**。CADStudio 的做法:「Picked edges/faces are stored as 3-D points; on each rebuild the nearest sub-shape is resolved (OCCT `BRepExtrema` distance), sidestepping the topological naming problem.」<https://github.com/ghadinehme/CADStudio>
- **【事实】** CadQuery 侧的对应做法是**按几何属性选**(方向/位置/最近点),而不是按 ID:`NearestToPointSelector`、`>Z`、`|Z` 等;官方文档明示「If a face is not planar, selectors are evaluated at the center of mass ... can lead to results that are quite unexpected」,非线性边不被方向选择器选中 <https://cadquery.readthedocs.io/en/stable/selectors.html> ;维护者原话:「there's **no guarantee** from the CAD kernel or from CadQuery that you will always get them in the same order」<https://github.com/CadQuery/cadquery/issues/1081> ;「I believe this is the way the underlying CAD kernel works. We can't always guarantee IDs will be the same, and **the order in which objects are returned can vary.**」<https://github.com/CadQuery/cadquery/issues/1333>
- **【事实】** CadQuery 的 `tag()` 也不跟随变换:「The tag isn't modified when the copy happens while doing the translate. As you have discovered, it still points to the original object.」<https://github.com/CadQuery/cadquery/issues/1040>

### C3. 拓扑命名问题(topological naming problem)

**(a) 它在 OCCT 层面是什么**

- **【事实】** B-rep 的形状身份是**内存指针**(`TopoDS_TShape`),重建会生成全新对象、全新指针;`TopoDS_Shape` 本身只是「TShape + Location + Orientation」的轻量句柄。公开分析:「Only the memory pointers ... are available for no additional efforts ... The only drawback of this approach is also self-evident: **it is not persistent.** A modeling recipe (called a "history tree" in the feature-based systems) which operates with the transient IDs of a model could not be reevaluated because such reevaluation will create a brand new model with entirely different transient IDs inside.」<https://quaoar.su/blog/page/indexing-the-topology-of-opencascade>
- **【事实】** 因此内核**必须**额外提供「持久命名」层。OCCT 的答案是 OCAF 的 reference-key + `TNaming_NamedShape`(记录 old→new 的演化,枚举为 `TNaming_PRIMITIVE` / `GENERATED` / `MODIFY` / `DELETE` / `SELECTED`,另有第六个 `TNaming_REPLACE`),并且**明确要求算法侧提供完整演化信息**:「The 'correct' history of a used modeling operation serves the basis of naming mechanism. It should be provided by the algorithm supporting the operation.」<https://dev.opencascade.org/doc/occt-7.4.0/overview/html/occt_user_guides__ocaf.html> ;枚举的第六项见 <https://secondmouseau.github.io/OCCTSwift/reference/Document.html>
- **【事实】** 对比:Parasolid 把这件事做进内核——有 tag 持久化规则(实体被切分时其中一个保留原 tag、合并时保留其中一个的 tag、收缩时保留原 tag)以及可配置的 attribute 与 attribute callback(可决定分裂时属性是删除/留一边/复制到两边)<http://www.q-solid.com/Parasolid_Docs_V35/chapters/fd_chap.011.html> ;ACIS 有自动化的「History Streams」(「Tracking of modification for each ENTITY is automated by ACIS」),OCCT 侧对应描述是「Supported at the level of modeling API. The history of modifications can be mapped to OCAF ... However, **tracking the chain of modifications for each topological entity should be done manually by a programmer** (using `BRepTools_History` class).」<https://quaoar.su/files/papers/cascade/ACIS_OCCT_comparison_v2.0.pdf>

**(b) 影响多大**

- **【事实】** 这是 FreeCAD 长期第一大痛点。官方 wiki:「This issue affects all objects in FreeCAD but is especially notable when building solids with the PartDesign Workbench, and when dimensioning those solids with the TechDraw Workbench」「The topological naming problem **most often affects and confuses new users**」<https://github.com/FreeCAD/FreeCAD-documentation/blob/main/wiki/Topological_naming_problem.md>
- **【事实】** 它会导致下游特征**静默算错**,而不仅是报错:FreeCAD wiki 说「break or be incorrectly computed」;brep-conformance 里也有同类现象(扭转放样被 `BRepCheck_Analyzer` 判 valid,#1315)。

**(c) FreeCAD 社区怎么解决的**

- **【事实】** 采用 realthunder 的算法(原在其 LinkStage 分支),核心是用 OCCT 的 `BRepBuilderAPI_MakeShape` 及其派生提供的映射做四步命名:
  1. 输入输出都出现且已有名字的元素 → 直接沿用;
  2. 生成/修改的元素 → 通过 `Mapper` 查询历史赋名;
  3. 剩余未命名元素 → 用**上层已命名元素**的索引式名字(如面 `F1` 的未命名边 → `F1;:U1`);
  4. 仍无名字 → 用**下层已命名元素**的组合(如 `(edge1,edge2,edge3);:L`)。
  来源:<https://github.com/realthunder/FreeCAD_assembly3/wiki/Topological-Naming-Algorithm>
- **【事实】** 这套算法在 **FreeCAD 1.0** 正式合入(历时一年多移植):「The long-standing Topological naming problem has finally been addressed ... The TNP problem is **not completely solved** and further improvements will follow in the next version.」<https://github.com/FreeCAD/FreeCAD-documentation/blob/main/wiki/Release_notes_1.0.md>
- **【事实】** 官方对它的定位是「缓解」而非「解决」,有三条明确目标:识别并报错、给出候选修复、少数情况自动修复;并特意澄清「has been widely described as "fixing the topological naming problem." This has unintentionally misled many users」<https://github.com/FreeCAD/FreeCAD-documentation/blob/main/wiki/Topological_naming_problem.md>
- **【事实】** 工程代价:FreeCAD 曾评估 OCAF/TNaming 后放弃并自研(见 A2 引文),自研过程中又因 TNaming 难调试而另写替代品(见 A3 引文)。**这条路径的时间成本是「一个专职小组 × 一年多」。**

---

## D. 输出与生产数据

### D1. STEP 导出能力与 AP242/PMI

- **【事实】** `write.step.schema` 取值:1/AP214CD(旧默认)、2/AP214DIS、3/AP203、4/AP214IS、**5/AP242DIS**;并且「For the parameter `write.step.schema` to take effect, method `STEPControl_Writer::Model(Standard_True)` should be called after changing this parameter」。来源:<https://github.com/Open-Cascade-SAS/OCCT/blob/c1f6a132/dox/user_guides/step/step.md> 。注意 8.x 的 `DESTEP_Parameters` 默认值已改为 **AP214IS** <https://github.com/Open-Cascade-SAS/OCCT/blob/0ebbbedb/src/DataExchange/TKDESTEP/DESTEP/DESTEP_Parameters.hxx>
- **【事实】** AP242 是**部分支持**,官方原话:「STEP Application Protocol 203 and **some parts of AP242** are also supported.」<https://occt3d.com/dev/doc/overview/html/occt_user_guides__step.html>
- **【事实】** PMI/GD&T 只能走 XDE/XCAF 通道(`STEPCAFControl_Writer`),且必须先把 schema 设成 AP242DIS,否则「the pmi is not being written」<https://occt3d.com/dev/content/how-do-i-write-step-gdts/>
- **【事实】** XDE 支持 **semantic**(机器可读)与 **tessellated**(人可读)两种 GD&T 表现;支持 dimension / geometric tolerance / datum <https://occt3d.com/dev/doc/overview/html/occt_user_guides__xde.html>
- **【事实】** **semantic PMI 导出是开源部分;presentation PMI 需要自己造几何**:「After using STEPCAFControl_Writer to export PMI data, the exported file only contains semantic PMI but no presentation PMI」;解决方式是给每条标注建三角化几何,再 `XCAFDoc_DimTolTool::SetGDTPresentations`。官方回复同时确认:「All STEP related parts are open-source. We are providing PMI-Vis module for the visualization of PMI, but **storage and exchange is open source.**」<https://occt3d.com/dev/content/missing-presentation-pmi-step-export-stepcafcontrolwriter/>
- **【事实】** 读取侧有已知缺口:GD&T 只在挂在 shape / shape group 上时才导入,constructive geometry 不翻译;annotation plane、polyline、tessellated wireframe 可读,但样式与 character-based presentation 丢弃(见 STEP 指南 GD&T 段落)。
- **【事实】** 8.0 起 STEP 读写**按实例线程安全**:「STEP read and write are safe with one instance per thread」,**IGES 读并发不支持**。<https://github.com/Open-Cascade-SAS/OCCT/releases>(V8_0_0_beta2 条目);参数需用 per-thread 的 `DESTEP_Parameters` 而非全局 `Interface_Static` <https://occt3d.com/dev/doc/overview/html/occt_user_guides__de_wrapper.html>

### D2. GProp 精度:够不够估注塑件重量

- **【事实】** 体积/质量属性 API:`BRepGProp::VolumeProperties(S, props)`、带 `Eps` 的自适应版本、以及 `VolumePropertiesGK`(自适应 Gauss–Kronrod)。`GProp_GProps::Mass()` 在密度 1 时返回**体积**;`MatrixOfInertia()` 返回质心坐标系下的惯性张量。来源:<https://dev.opencascade.org/doc/occt-7.5.0/refman/html/class_b_rep_g_prop.html> 、<https://occt3d.com/dev/doc/refman/html/class_g_prop___g_props.html>
- **【事实】** `Eps` 的语义是**逐面的相对误差上限**,返回值是**整体形状的相对误差估计**,不是严格误差界;而且「**WARNING: if Eps > 0.001 algorithm performs non-adaptive integration**」<https://dev.opencascade.org/doc/occt-7.5.0/refman/html/class_b_rep_g_prop.html>
- **【事实】** 默认重载在特定几何上会算出明显错误值:一个 10000×10000×10 的棱柱,`VolumeProperties` 报体积 7.935e8(应为 1e9)、质心 (5298.9, 5197.0, 5);该例最终用 `VolumePropertiesGK(..., IFlag=True)` 解决 <https://occt3d.com/dev/content/suspect-volume-properties/> 。另一独立复现:默认重载把切分后的体积测得比原实体**大 14 mm³**,改用 `Eps=1e-6`/`1e-8` 自适应后残差降到 <0.001 mm³ <https://cad-agent.valpatel.com/docs/volume-precision.md>
- **【事实】** GK 变体的**惯性**有反例:圆柱 r=25 h=100,解析 Izz=6.1359e7,`VolumeProperties` 与之相符,`VolumePropertiesGK` 给出接近 0 的量级 <https://github.com/tpaviot/pythonocc-core/issues/1290> ——即「体积可信、惯性要交叉验证」。
- **【事实】** 官方警告:`VolumeProperties` 要求形状「must be **exempt of any free boundary**」,且「these conditions of coherence are **not checked** by this algorithm, and **results will be false** if they are not respected」<https://dev.opencascade.org/doc/occt-7.5.0/refman/html/class_b_rep_g_prop.html>
- **【事实】** 公开基准把「体积/面积/一阶矩/二阶矩」作为通过判据的一部分(如 `overlap/spheres` 因 second moment 偏差超限而失败),说明这些量在 1e-7 量级是被认真校验的 <https://springcraft-ai.github.io/brep-conformance/reports/1.0.0/opencascade/>
- **【推测】** 对「概念模型重量估算」这个用途:体积 × 密度,误差来源主要是**模型本身的简化**(缺筋缺 boss 比积分误差大几个数量级),用 `Eps=1e-6` 的自适应重载即可,不必上 GK;但必须校验「实体闭合、无自由边」,否则结果静默为假。此判断为推导。

### D3. 能不能算「拔模方向上的投影面积」(锁模力估算)

**结论:没有原生「投影面积」函数;要自己用 HLR 拼。**

- **【事实】** 检索不到 OCCT 的 `ProjectedArea` 类 API。可行路径是 HLR:`HLRBRep_Algo` + `HLRAlgo_Projector`(定方向)+ `Update()` + `Hide()`,再用 `HLRBRep_HLRToShape::OutLineVCompound()` 取**外轮廓(silhouette)**边,然后自行闭合成 wire、算 2D 面积。来源:<https://occt3d.com/dev/doc/refman/html/class_h_l_r_b_rep___algo.html> 、论坛实操 <https://occt3d.com/dev/content/help-needed-projection-shape-plane/>
- **【事实】** 三个必须知道的坑:
  1. **`OutLineVCompound()` 不保证给出闭合 wire**:「I've looked into HLR_Algo and HLRBRep_HLRToShape but no filter grabs just the silhouette of the shape ... there doesn't seem to be a guarantee that the outline of my projection will form a complete wire.」<https://occt3d.com/dev/content/silhouette-solid/>
  2. **沿轴对称轴投影会极慢**:两圆柱融合体,沿其中一个轴看需 0.582 s,偏 0.03° 只要 0.015 s,**差约 40 倍**;15 段圆柱组成的机械腿从 0.11 s 变 4.15 s,12 条腿的装配「several minutes」<https://github.com/Open-Cascade-SAS/OCCT/issues/1276>
  3. **精确 HLR 慢但准,多面体 HLR 快但离散**:`HLRBRep_PolyAlgo` 需先有三角化,「you reduce computation time but obtain polygonal segments」;且有第三方结论「the polygonal variant of the HLR algorithm that is known to be **more reliable** than the "curved" version」<https://dev.opencascade.org/doc/occt-7.2.0/refman/html/class_h_l_r_b_rep___poly_algo.html> 、<https://quaoar.su/files/papers/quaoar/2025-04-Outline_v1.2.pdf>
- **【推测】** 对锁模力估算(只需要包络投影面积、允许百分之几误差),「三角化 + `HLRBRep_PolyAlgo` + 轮廓面积」是更稳的选择;精确 HLR 的退化视角问题在「零件主脱模方向正对特征轴线」时恰好最容易触发。此为推导。

### D4. 三角化/网格导出(STL / 3MF)

- **【事实】** 三角化:`BRepMesh_IncrementalMesh(shape, linDeflection, isRelative, angDeflection, isInParallel)`,或 `IMeshTools_Parameters`(Deflection / Angle / Relative / MinSize / InParallel / ControlSurfaceDeflection)。两个偏置「both constraints are enforced, with the stricter one controlling subdivision」。<https://occt3d.com/dev/doc/overview/html/occt_user_guides__mesh.html>
- **【事实】** 注意边界:「if a given value of linear deflection is less than shape tolerance then the algorithm will **skip this value** and take into account the shape tolerance」;角度偏置文档建议 12–20°(0.21–0.35 rad),API 默认 0.5 rad。同上。
- **【事实】** STL:官方支持,`StlAPI_Writer`(ASCII/二进制)或 `RWStl`;STL 无颜色/装配。来源:DE_Wrapper 支持格式表 <https://occt3d.com/dev/doc/overview/html/occt_user_guides__de_wrapper.html>
- **【事实】** OCCT **开源部分原生支持的格式**只有:STEP、XCAF(.xbf)、BREP、IGES、OBJ、STL、PLY(只写)、glTF/GLB、VRML。**3MF 不在其中**。3MF 只在商业组件里、且是**只读**(Assimp bridge):「Assimp bridge (.blend, .3ds, .3mf, .dae, .x3d and many more) — read support」<https://github.com/Open-Cascade-SAS/OCCT/discussions/1157> ;同结论见格式表 <https://github.com/Open-Cascade-SAS/OCCT/discussions/1210>
- **【事实】** 要写 3MF 得自己接 `lib3mf`:build123d 的实现就是「3MF ✅ merged in PR #1141 using lib3mf / Mesher.write_stream」<https://github.com/gumyr/build123d/issues/1024>
- **【事实】** 另一处易踩的坑:OCCT 多个导出器**不支持输出到 `std::ostream`**,所以无法直接写进内存 buffer(STEP 可以,STL/GLTF 不行)——同帖的兼容表。

---

## E. 服务端部署

### E1. 能否 headless 跑在 Linux?有没有 GUI 依赖?

**结论:能;建模链路无 GUI 依赖,可视化链路才有。**

- **【事实】** OCCT 是 C++ 库集合,可按模块裁剪构建。官方文档给出用 `USE_*` 开关关闭第三方依赖;社区实测结论:「it is possible to build OCCT **without any 3rd party dependencies**」,并用 `BUILD_ADDITIONAL_TOOLKITS` 只构建所需 toolkit <https://occt3d.com/dev/tickets/0032268/> 。构建文档 <https://github.com/Open-Cascade-SAS/OCCT/blob/master/dox/build/build_occt/building_occt.md>
- **【事实】** 8.0 起 **VTK 默认不再启用**(「VTK is no longer enabled by default」),进一步降低服务端依赖 <https://github.com/Open-Cascade-SAS/OCCT/releases/tag/V8_0_0>
- **【事实】** 一个最小建模链路的链接集:`TKernel TKMath TKBRep TKG2d TKG3d TKGeomBase TKGeomAlgo TKTopAlgo TKPrim TKBO TKShHealing TKFillet TKBool TKOffset` + STEP 相关 `TKSTEPBase TKXSBase TKSTEPAttr TKSTEP209 TKSTEP` <https://github.com/RoberAgro/primer_open_cascade/blob/master/docs/open_cascade_minimal_working_example.md>
- **【事实】** 只有显示链路需要 X:`Viewer3d` 在 Linux 需要 X server 或 Xvfb;纯几何/数据交换不需要。官方维护者回复:「On Linux, to instanciate the `Viewer3d` class, you need to have a x server installed, or an x server emulator (like xvfb)」<https://github.com/tpaviot/pythonocc-core/issues/1302> ;离屏出图用 `OffscreenRenderer` + `PYTHONOCC_OFFSCREEN_RENDERER_DUMP_IMAGE=1` <https://github.com/tpaviot/pythonocc-core/issues/1298>
- **【事实】** Wayland 无原生支持,官方维护者称「the opencascade internal core needs a major refactoring」<https://github.com/tpaviot/pythonocc-core/issues/1298>(对纯 headless 无影响)

### E2. Docker 镜像与 Python 绑定现状

**Python 绑定(两条并行的路,都活跃)**

| 绑定 | 最新版本 | 许可证 | 说明 |
| --- | --- | --- | --- |
| **pythonocc-core** | **8.0.1.2(2026-10-14)/ 8.0.1.3(2026-11)** | **LGPL-3.0** | conda-forge 提供 py3.10–3.14、Linux/Win/macOS 预编译包;下载量 1.7M <https://anaconda.org/conda-forge/pythonocc-core> ;NEWS <https://github.com/tpaviot/pythonocc-core/blob/master/NEWS> 。注:许可证元数据两处不一致——conda 标 `LGPL-3.0-or-later`,OCCT 官方 wrappers 注册表标 `LGPL-3.0-only` <https://open-cascade-sas.github.io/OCCT-Samples/wrappers/python/pythonocc/> |
| **cadquery-ocp(OCP)** | **8.0.1.1.0(2026-10)** | 包装层 **Apache-2.0**,但内含 OCCT 头文件/生成源码 → **LGPL-2.1 + OCCT 例外** | PyPI 有 wheel(py3.11–3.14,win/mac/linux x64+arm64),另有 **novtk** 变体;CadQuery / build123d 都用它 <https://pypi.org/project/cadquery-ocp/> 、<https://github.com/cadquery/ocp-build-system> |
| **OCCT 官方合规异议** | — | — | OCCT 版权方于 2026-11 对 OCP 发起合规 issue:仓库缺少 `LICENSE_LGPL_21.txt` / `OCCT_LGPL_EXCEPTION.txt`,`cadquery-ocp-stubs` 声明为 Apache-2.0 属错误声明;「The Open CASCADE Exception applies only to the **object code** form」<https://github.com/CadQuery/OCP/issues/234> |

**Docker 镜像**

- **【事实】** OCCT 仓库里有 `docker-build-push.yml` 工作流 <https://github.com/Open-Cascade-SAS/OCCT/actions/workflows/docker-build-push.yml>
- **【未找到确证】** 官方镜像的**具体 registry 地址与 tag 命名**没有在官方文档/README 中查到可引用的说明。检索中出现的镜像均非官方:
  - `JohannesVerherstraeten/docker-opencascade`(非官方,Alpine/Ubuntu,7.7.0)<https://github.com/JohannesVerherstraeten/docker-opencascade>
  - `starling-cloud/docker-pythonocc`(非官方)<https://github.com/starling-cloud/docker-pythonocc>
  - `okanpin/opencascade_wasm_sample`(非官方,WASM 示例,7.5.0)<https://hub.docker.com/r/okanpin/opencascade_wasm_sample>
- **【推测】** 现实可行路径是「官方 conda-forge 包 + 自建 Dockerfile」或「cadquery-ocp wheel + slim 基础镜像」,而不是依赖某个官方镜像。

### E3. 并发/多进程安全性

**结论:没有「全局不可用」,但规则很窄;规则写错的后果是静默错几何,不是崩溃。**

- **【事实】** 官方论坛的定性表述:「You should be able to run OCCT algorithms on **different threads in different contexts (different objects)**, but **methods on an object should not be called from different threads.**」并承认「there are some issues under the hood ... (like static variables)」<https://occt3d.com/dev/content/thread-safety-overview/>
- **【事实】** `TopoDS_Shape` 是深/浅拷贝语义不同的句柄:`BRepBuilderAPI_Copy`(及 `BRepTools_CopyModification`)会克隆 `Geom_Surface`/`Geom_Curve`/`Poly_Triangulation`;而 `TNaming_CopyShape::CopyTool`(无参 `deepCopy()`)只新建拓扑、**共用同一批几何 Handle**,不能防并发竞争 <https://secondmouseau.github.io/OCCTSwift/thread-safety.html>
- **【事实】** 已修复的历史全局状态:
  - 圆角/倒角重建路径曾用文件级 `static`(`STATIC_SOLIDINDEX` 等)在 `TopOpeBRepBuild_Builder::SplitSolid`/`FillSolid` 间传状态 → 并发圆角返回**静默错误实体**;修复方式改成 `thread_local`(upstream PR #1374)<https://secondmouseau.github.io/OCCTSwift/thread-safety.html>
  - `TopTrans_SurfaceTransition` 曾用 static state,8.0.0-rc5 改为 instance-safe <https://github.com/Open-Cascade-SAS/OCCT/releases>(rc5 条目)
  - 8.0 前多个线程同时创建/销毁独立 OCCT 对象会 `SIGSEGV`,涉及 `BRepCheck_Analyzer`、`HLRBRep_Algo`、`BRepPrimAPI_Make*`、`TopExp::MapShapesAndAncestors`;PR #1180 引入 mutex/atomic 修掉,并保护了 `Resource_Unicode`、`Plugin::Load`、`Units`/`UnitsAPI` 全局 <https://github.com/Open-Cascade-SAS/OCCT/pull/1180>
- **【事实】** 并发 STEP 的边界:8.0 起「STEP read and write are safe with one instance per thread (default parameter set). **IGES read is not supported concurrently - serialize it.**」<https://github.com/Open-Cascade-SAS/OCCT/releases>(beta2 条目)
- **【事实】** 仍有明确不安全区:`GeomAdaptor_Curve/Surface` 自带 B-spline 缓存且会在 `const` 求值时原地重建 → **一个 adaptor 不能跨线程共享**(OCCT 自己的并行代码用 `ShallowCopy()` 每线程一份);OCCTSwift 实测在无锁内核上「eight threads on one shared adaptor read wrong points in 97 of 97 completed runs」<https://secondmouseau.github.io/OCCTSwift/thread-safety.html>
- **【事实】** OCCT 内部并行是可用的:`BOPAlgo_Options::SetParallelMode(true)`、`BRepMesh_IncrementalMesh::SetParallelDefault(true)`、`BRepCheck_Analyzer(..., /*parallel*/ true)`;但 STEP/IGES reader 与 `BRepBuilderAPI_Sewing` 是串行的,没有并行开关 <https://www.libcascade.xyz/docs/package/guides/multi-threading>
- **【事实】** 并行不是免费的:OCCT 论坛实测 10 个模型并行跑比单线程「too slow」<https://occt3d.com/dev/content/occt-run-separate-threads-multithreading-too-slow/> ;社区建议用 jemalloc/TBB 避免分配器锁竞争 <https://secondmouseau.github.io/OCCTSwift/thread-safety.html>
- **【推测】** 对本项目最稳的并发模型是**进程级隔离**(每个重建任务一个 worker 进程,一进程一 document),而不是线程级共享形状;这与 pythonocc/CadQuery 的对象模型也一致。此为推导,非来源断言。

### E4. 计算性能量级

**可用的一手数字(全部标注测量条件)**

| 任务 | OCCT 耗时 | 机器/条件 | 来源 |
| --- | --- | --- | --- |
| 盒体切一个圆柱通孔 | **4.414 ms** | Xeon E5-2695 v4 @2.10 GHz,单线程,取两次 pass 最快值 | <https://next.brep.io/blog/the-same-parts-three-kernels> |
| 板上切 36 个圆柱孔 | **80.751 ms** | 同上 | 同上 |
| 连续 10 次钻孔切除 | **56.668 ms** | 同上 | 同上 |
| 盒体 12 条边全圆角 r=1 | **12.138 ms** | 同上 | 同上 |
| 圆柱内抽壳(去顶面) | **3.483 ms** | 同上 | 同上 |
| 半圆环切边圆角 | **refused**(失败) | 同上 | 同上 |
| 布尔 fuse(两球) | 3.18 ms(原生 LTO) | Apple M2 Pro | <https://github.com/taucad/opencascade.js/blob/main/BENCHMARKS.md> |
| 布尔 cut 网格 | 27.60 ms(原生 LTO) | 同上 | 同上 |
| loft thru sections | 0.56 ms(原生) / 0.91 ms(Python build123d) | 同上 | 同上 |
| pipe+shell sweep | 0.17 ms(原生) / 0.32 ms(Python) | 同上 | 同上 |
| 全边圆角 | 3.27 ms(原生) / 4.76 ms(Python) | 同上 | 同上 |
| 40 个盒 fuse | 66.62 ms(原生) / 53.92 ms(Python) | 同上 | 同上 |
| 三角化(增量) | 79.58 ms(原生) / 73.66 ms(Python) | 同上 | 同上 |

**「200×150×60 电子件外壳(含筋/boss/卡扣)」这一具体件【未找到确证】。** 最接近的邻近数据:

- **【事实】** brep-conformance 的 `housings/*` 类别(单例,含 enclosure / gearbox / motor-mount / pillow-block / valve-body,判据为体积/面积/矩的 1e-7 一致性,**耗时为整个用例的建模+校验**):enclosure **40.7 ms**、valve-body 25.5 ms、gearbox 26.3 ms、motor-mount 34.5 ms、pillow-block 36.2 ms <https://springcraft-ai.github.io/brep-conformance/reports/2.0.2/opencascade/>
- **【事实】** 注塑类样本(OCCT 8.0.2 单页):`molded/drafted-boss-and-rib` **9.19 ms 通过**、`molded/snap-fit` **6.06 ms 通过**、`molded/bottle-cap` **32.7 s 后 classify 超时(失败)**。<https://springcraft-ai.github.io/brep-conformance/reports/2.0.2/opencascade/>
  - 注:汇总页 `reports/2.0.2/` 的 bottle-cap 一行显示「1/1 1.07 s … 1/1 754 ms …」,但那四列是 springrep / cadrs / next.BREP / kentron,**OCCT 根本不在该行**;OCCT 的 bottle-cap 成绩只能从单页读,即 classify 超时失败。
- **【事实】** 同一基准里耗时最长的失败/慢例说明长尾真实存在:`overlap/cylinders-crossing` 中位 **27.5 s**、`degenerate/equal-cylinders-just-missing` **55.5 s**、`patterns/holes-in-one-operation` **26.5 s**、`gears/meshing-pair` 中位 **135 s** <https://springcraft-ai.github.io/brep-conformance/reports/1.0.0/opencascade/>
- **【推测】** 按上述数字的量级推断:一个 20–50 个特征的中等外壳,单次全量重建在 **0.1–1 s** 量级(C++ 原生);Python 绑定因每次调用跨 SWIG/pybind 边界,实际会显著高于原生(sample 03 fuse 7.61 ms vs 原生 3.18 ms 即 2.4×),再乘上 LLM 迭代次数,单次会话的累计计算成本不可忽略。此推算为推导,**不能当作已验证指标**。

---

## F. 对比商业内核

### F1. 拔模:Parasolid / ACIS 的 API 形态与 OCCT 的差距

这是全文里**最实质的一条能力差距**,因为可直接对比 API。

**Parasolid 有两级拔模,而且第二级 OCCT 完全没有对应物**

- **【事实】** `PK_FACE_taper`:对给定 faces 用 isocline 曲面替换原曲面;每个面必须给一个 reference entity(**edge / face / surf** 三种),reference edge 保持不动、其余边被改动;支持 **step tapering**(一条边给一组 step reference edges);返回 `tracking`(拓扑跟踪)与 `results` <http://www.q-solid.com/Parasolid_Docs_V35/headers/pk_face_taper.html>
- **【事实】** `PK_BODY_taper`:**按 parting body 把实体劈成上下两半,分别用 `angle_above` / `angle_below` 双向拔模**,reference edges 各自保持;单侧拔模时把另一侧 count 置 0、角度置 0;parting body 必须**完全切开**实体且**不能有通孔** <http://www.q-solid.com/Parasolid_Docs_V35/chapters/fd_chap.068.html> 、<http://www.q-solid.com/Parasolid_Docs_V35/headers/pk_body_taper.html>
- **【事实】** 配套的分析阶段:`PK_FACE_imprint_cus_isoclin` 生成并「imprint」isocline 曲线,同时**报告哪些面是 steep**;isocline 的定义是「面法向与脱模方向夹角 = 90° − 拔模角」的等值线 <http://www.q-solid.com/Parasolid_Docs_V35/chapters/fd_chap.21.html>
- 对照 OCCT:**【事实】** 没有 `BRepOffsetAPI` 级别的「按分型体双向拔模」;`DraftAngle` 需要逐面调用、手工给 neutral plane、且禁止拓扑变化(B1-2);**【事实】检索不到** OCCT 对应的 isocline 生成 / imprint API,即 draft 分析只能自己采样面法向算角度(旁证:连 FreeCAD 的 Draft 工具都只有「选面 + 中性面 + 拔模角」,没有 isocline 分析)。
- **【事实】** ACIS 侧同样有 drafting 能力,且 ACIS-OCCT 对照文档把 OCCT 的短板总结为:「1. Limited availability of **direct modeling, feature recognition and advanced surface modeling** techniques. 2. **The robustness of OpenCascade leaves much better to be desired.** 3. OpenCascade does not provide an alternative to the cellular topology of ACIS and remains limited with traditional B-rep」<https://quaoar.su/files/papers/cascade/ACIS_OCCT_comparison_v2.0.pdf>

### F2. 分型:所有内核都不做,但生态差别很大

- **【事实】** SolidWorks(Parasolid)的模具流程是 Draft Analysis → Undercut Analysis → Parting Line Analysis → Parting Lines → Shut-off Surfaces → Parting Surfaces → Ruled Surface → Tooling Split,每个都是独立应用层工具 <https://help.solidworks.com/2026/english/solidworks/sldworks/c_Mold_Design_Tools_Overview.htm>
- **【事实】** OCCT 生态没有对应成品;检索到的 OCCT 模具实现都是自建布尔/自建轮廓(Mould3r、dfm-agent、Palmetto、FreeCAD-DFM-Workbench,见 B3)
- **【推测】** 因此「分型」这一项的差距不是内核算法差距,而是**可购买的成品模块差距**。若走 OCCT,这部分工作量必须自己出;若走 Parasolid/ACIS,可以买 CAD 厂商的模具模块或自己用 `PK_BODY_taper` 做一半。此为推导。

### F3. 鲁棒布尔与圆角:有量化,但缺直接横评

- **【事实】** Parasolid 有专门的**融合修复与预校验**:`PK_BODY_fix_blends`(自动修 blend)、`PK_EDGE_check_blends`(提交前预检)、4 种 profile(含 G2)、3 种 overflow 策略;ACIS/ShapeManager 有 `MIxTaperReblend`/`MIxTweakReblend`(上游改动后重 blend)与 `MIxDiagBlendEdgesFailed`(结构化诊断),还有 `NMxTagMgrBlend` 做拓扑跟踪 <https://cadshift.com/blog/fillet-kernel-comparison-solidworks-inventor-freecad/>
- **【事实】** OCCT 侧对照:**没有 blend repair 等价物**,**没有 pre-validation**(不能先问「这个圆角会不会失败」),`BRepFilletAPI_MakeChamfer` 的某些错误在 try/catch 之前就崩(Windows 无 crash protection,`SignalException` handler 仅 Linux);截至 7.5.0 约 25 个开放的 fillet/chamfer bug,且存在版本间回归(7.3 能用 → 7.4 崩 → 7.6 修回)。同上来源。
  - **来源质量提示**:该文是厂商博客(cadshift),属**二手**;其中「无 blend repair / 无 pre-validation」两项可由 OCCT API 列表交叉确认(检索不到 `fix_blends` / `check_blends` 对应类),但「约 25 个开放 bug」「7.3→7.4 回归」等具体计数**未在 OCCT 官方 tracker 逐条核实**,引用时应降级为「二手待核」。
- **【未找到确证】** **Parasolid / ACIS / CGM 未出现在 brep-conformance 的对比表里**(该基准现有 9 个内核:springrep、cadrs、next.BREP、kentron、opencascade、solidcraft、arris、cad-kernel、anvil-brep),因此**没有同一套用例下的 OCCT vs Parasolid 量化对比**。任何「OCCT 比 Parasolid 差 X%」的说法目前都缺一手数据。<https://springcraft-ai.github.io/brep-conformance/>
- **【事实】** 可以引用的间接量化:CGM 被公开分析指出「**CGM lacks support for multi-threading. It's not thread-safe.** Its parallel processing support is based on multiprocessing」<https://www.engineering.com/spatial-acis-cgm-and-the-future-of-geometric-modeling-kernels/> ——说明商业内核也并非全面占优。

### F4. 授权成本量级(仅列公开可查的)

| 内核 | 公开的计费方式 | 来源 |
| --- | --- | --- |
| **Parasolid** | 分 Communicator / Editor / Designer 三档;**开发许可通常无 license fee**,只有维护费;商用后按**净收入百分比**计;<br>**具体费率未公开**,需联系 Siemens | <https://cadmech.com/wp-content/uploads/2020/10/Siemens-SW-PLM-Components-e-Book.pdf> |
| **ACIS** | 有公开的分档年费:**净收入 0–2.5M 收 7%**,2.5–5M 6%,5–10M 5%,10–25M 4%,25–50M 3%,50M+ 2%(按增量分段);**额外平台 $2,625/年/平台**(Linux x86_64 / macOS 等) | <https://www.intellicad.org/hubfs/Agreements/ITC_and_Spatial_License_Agreements_2015_12_14.pdf> |
| **CGM** | **未公开**;公开分析称 DS/Spatial「will be pricing it **higher than ACIS**」 | <https://www.engineering.com/spatial-acis-cgm-and-the-future-of-geometric-modeling-kernels/> |
| **OCCT** | **LGPL-2.1 + OCCT 例外**,免费;闭源商用需满足 LGPL §6(声明、提供 OCCT 源码、允许用户替换库);静态链接/AppStore/WASM 需另行取得商业许可 | <https://github.com/open-cascade-sas/occt/blob/master/dox/introduction/introduction.md> 、<https://occt3d.com/dev/tickets/0033865/> |
| OCCT 商业许可 | 价格未公开;官方对「WASM/静态链接豁免」的答复是「OCCT offer that type of exception commercially」 | 同上 |

**关于 LGPL 与 SaaS 的一条关键区分**

- **【事实】** 纯 SaaS(软件不交付给用户、只提供结果)一般不触发 LGPL 的分发义务:「If you merely run it in a SaaS/cloud service without distributing software to users, LGPL-3.0 generally imposes no source-disclosure obligations」<https://www.counsoft.com/en/licence/lgpl-3.0.html>
- **【事实】** 但 OCCT 官方给的是更强的要求清单,且明确「If the application is distributed in a form that does not allow the user to modify OCCT part (e.g. the application is linked to OCCT statically or is distributed via AppStore ...), the application should be provided separately in a modifiable form」<https://github.com/open-cascade-sas/occt/blob/master/dox/introduction/introduction.md>
- **【推测】** 本项目的形态(Web 应用 + 服务端几何计算,STEP 作为产物交付)在 LGPL 上风险较低,因为交付物是 STEP 文件而非链接了 OCCT 的可执行体;但若将来出桌面版/插件版,或把几何算到浏览器 WASM,许可模型会发生质变。此为推导,**不构成法律意见**。

### F5. OCCT 的具体短板清单(与商业内核比)

按「有明确来源」的程度排序:

| 短板 | 严重度判断依据 | 来源 |
| --- | --- | --- |
| **无双向拔模(按分型体劈开后上下分别拔模)** | Parasolid `PK_BODY_taper` 原生有,OCCT 无对应 API | <http://www.q-solid.com/Parasolid_Docs_V35/chapters/fd_chap.068.html> |
| **无 isocline 曲线/拔模分析 API** | Parasolid `PK_FACE_imprint_cus_isoclin` / `PK_SURF_make_cus_isocline` 原生有 | <http://www.q-solid.com/Parasolid_Docs_V35/chapters/fd_chap.21.html> 、<http://www.q-solid.com/Parasolid_Docs_V35/chapters/fd_chap.26.html> |
| **无内核级持久拓扑命名** | Parasolid tag persistence + attribute callback;ACIS History Streams 自动;OCCT 需手工 `BRepTools_History` / OCAF | <http://www.q-solid.com/Parasolid_Docs_V35/chapters/fd_chap.011.html> 、<https://quaoar.su/files/papers/cascade/ACIS_OCCT_comparison_v2.0.pdf> |
| **无 blend 修复 / 无 blend 预校验** | Parasolid `PK_BODY_fix_blends`、`PK_EDGE_check_blends`;OCCT 均无 | <https://cadshift.com/blog/fillet-kernel-comparison-solidworks-inventor-freecad/> |
| **圆角在多点相交处系统性失败** | 同源对比 + 公开基准 66.7% | 同上、<https://springcraft-ai.github.io/brep-conformance/reports/1.0.0/opencascade/> |
| **无特征识别 / 无 direct modeling** | ACIS 有,OCCT 无(需 Analysis Situs 补) | <https://quaoar.su/files/papers/cascade/ACIS_OCCT_comparison_v2.0.pdf> |
| **无 cellular topology / 无体素化** | ACIS 有;OCCT 仅传统 B-rep | 同上 |
| **无 G2 连续圆角 / 无 setback corner / 无 conic 截面圆角** | 公开基准里这些用例全为 `unsupported` | <https://springcraft-ai.github.io/brep-conformance/reports/1.0.0/opencascade/> |
| **3MF 不支持(仅商业组件只读)** | 官方格式表 | <https://github.com/Open-Cascade-SAS/OCCT/discussions/1210> |
| **AP242 仅部分支持** | 官方原文 | <https://occt3d.com/dev/doc/overview/html/occt_user_guides__step.html> |
| **无 2D 约束求解器** | 需 PlaneGCS(LGPL)或 SolveSpace(GPL) | <https://quaoar.su/blog/page/geometric-constraint-solver-01-motivation> |
| **无模具/分型模块** | 商业模具软件均为应用层工具,OCCT 生态无成品 | <https://www.topsolid.com/en/products/topsolidmold> |

---

## G. OCCT 能力边界总结表

| 能力项 | 支持程度 | 风险等级 | 关键来源 |
| --- | --- | --- | --- |
| 拉伸 / 旋转 | 原生支持 | 低 | <https://dev.opencascade.org/doc/occt-7.1.0/overview/html/occt_user_guides__modeling_algos.html> |
| 扫掠(简单路径,G1) | 原生支持 | 低 | 同上 |
| 扫掠(尖角/变截面/扭曲) | 原生支持,易自交 | **高** | <https://occt3d.com/dev/doc/refman/html/class_b_rep_offset_a_p_i___make_pipe_shell.html> |
| 放样 loft | 原生支持,需 CheckCompatibility | 中 | <https://github.com/Open-Cascade-SAS/OCCT/issues/1315> |
| 布尔 fuse/cut/common | 原生支持(95% 级) | 中(共面/远原点/长尾慢) | <https://springcraft-ai.github.io/brep-conformance/reports/1.0.0/opencascade/> |
| 布尔 fuzzy 容差 | 原生支持 | 中(需实测 gap,过大反坏) | <https://occt3d.com/dev/content/boolean-operations-search-robust-process/> |
| 倒角 chamfer | 原生支持(171/171) | 低 | <https://springcraft-ai.github.io/brep-conformance/reports/1.0.0/opencascade/> |
| 圆角 fillet(单边/常规) | 原生支持 | 中 | 同上 |
| 圆角(多点相交 / 相邻相切 / 吞面) | 部分,8.1 修一部分 | **高** | <https://github.com/Open-Cascade-SAS/OCCT/issues/1177> 、<https://github.com/FreeCAD/FreeCAD/issues/5561> |
| 圆角 G2 / setback / conic 截面 | **不支持** | 中(如需要) | <https://springcraft-ai.github.io/brep-conformance/reports/1.0.0/opencascade/> |
| 抽壳 / 中空 | 原生支持,约束多 | **高**(须指定开口面、须 C1、3 边以上顶点易失败) | <https://occt3d.com/dev/doc/refman/html/class_b_rep_offset_a_p_i___make_offset_shape.html> |
| 筋 rib | 仅几何算子(`MakeLinearForm`),无特征 | 中(需自建语义) | <https://occt3d.com/dev/doc/refman/html/class_b_rep_feat.html> 、<https://github.com/FreeCAD/FreeCAD/issues/7396> |
| 拔模(简单平面/柱/锥面) | 原生支持(`DraftAngle`) | 中 | <https://dev.opencascade.org/doc/occt-7.4.0/refman/html/class_b_rep_offset_a_p_i___draft_angle.html> |
| 拔模(带孔/相切圆角/大角度/双锥) | 部分,多个未修 bug | **高** | <https://github.com/FreeCAD/FreeCAD/issues/9762> 、<https://github.com/FreeCAD/FreeCAD/issues/34293> 、<https://occt3d.com/dev/tickets/0032857/> |
| 拔模(按分型体双向) | **不支持**,需自建 | **高** | 对比 <http://www.q-solid.com/Parasolid_Docs_V35/chapters/fd_chap.068.html> |
| 拔模分析 / isocline | **不支持**,需自建 | 中 | 对比 <http://www.q-solid.com/Parasolid_Docs_V35/chapters/fd_chap.21.html> |
| 分型线(边链成环) | 需自建(可用 `BRepFeat_SplitShape` 切) | 中 | <https://occt3d.com/dev/doc/refman/html/class_b_rep_feat___split_shape.html> |
| 分型面 / 型芯型腔 / 滑块 | **不支持**,需自建 | **高** | <https://www.topsolid.com/en/products/topsolidmold> 、<https://github.com/kalvadra/mould3r-alpha> |
| undercut 检测 | **不支持**,需自建(射线/法向启发式) | 中 | <https://www.analysissitus.org/featuresext/features_dfm-about.html> |
| 特征树 / 参数化重建 | **不支持**,需自建(或 OCAF / BRepGraph) | **高** | <https://occt3d.com/dev/content/parametric-modelling/> |
| 持久拓扑命名 | 部分(`BRepTools_History` 单步;OCAF TNaming 全量但难用) | **高** | <https://occt3d.com/dev/doc/refman/html/class_b_rep_tools___history.html> 、<https://devtalk.freecad.org/t/freecad-ocaf-and-reinventing-the-wheel/3655> |
| 2D 草图约束求解 | **不支持**,需 PlaneGCS(LGPL) | 中 | <https://quaoar.su/blog/page/geometric-constraint-solver-01-motivation> |
| STEP AP203 / AP214 | 原生支持 | 低 | <https://github.com/Open-Cascade-SAS/OCCT/blob/c1f6a132/dox/user_guides/step/step.md> |
| STEP AP242 | **部分支持** | 中 | <https://occt3d.com/dev/doc/overview/html/occt_user_guides__step.html> |
| AP242 PMI/GD&T 语义导出 | 原生支持(须 XCAF + AP242DIS) | 中 | <https://occt3d.com/dev/content/how-do-i-write-step-gdts/> |
| AP242 PMI 图形表现(presentation) | 需自建三角化标注 | 中 | <https://occt3d.com/dev/content/missing-presentation-pmi-step-export-stepcafcontrolwriter/> |
| 体积/面积/惯性(GProp) | 原生支持,需选对重载 | 中(默认重载有反例) | <https://occt3d.com/dev/content/suspect-volume-properties/> |
| 投影面积(锁模力) | **不支持**,需 HLR 自建 | 中(退化视角慢 40×) | <https://github.com/Open-Cascade-SAS/OCCT/issues/1276> |
| 三角化 | 原生支持 | 低 | <https://occt3d.com/dev/doc/overview/html/occt_user_guides__mesh.html> |
| STL 导出 | 原生支持 | 低 | <https://occt3d.com/dev/doc/overview/html/occt_user_guides__de_wrapper.html> |
| 3MF 导出 | **不支持**(需 lib3mf) | 低(非必需) | <https://github.com/Open-Cascade-SAS/OCCT/discussions/1210> |
| glTF / OBJ / PLY / VRML | 原生支持 | 低 | 同上 |
| Headless Linux 运行 | 原生支持(裁模块构建) | 低 | <https://occt3d.com/dev/tickets/0032268/> |
| Python 绑定 | 成熟(pythonocc-core / OCP,均跟到 8.0.1) | 低 | <https://anaconda.org/conda-forge/pythonocc-core> |
| 官方 Docker 镜像 | **未找到确证** | 低 | <https://github.com/Open-Cascade-SAS/OCCT/actions/workflows/docker-build-push.yml> |
| 多线程(独立形状并行) | 支持,规则窄 | 中 | <https://occt3d.com/dev/content/thread-safety-overview/> |
| 多线程(共享形状/adaptor) | **不安全**,会静默出错 | **高** | <https://secondmouseau.github.io/OCCTSwift/thread-safety.html> |
| 并发 STEP 读写 | 支持(一线程一实例) | 低 | <https://github.com/Open-Cascade-SAS/OCCT/releases> |
| 并发 IGES 读 | **不支持** | 低(不常用) | 同上 |
| 中型件单次重建耗时 | 数十 ms ~ 1 s 量级 | 中 | <https://next.brep.io/blog/the-same-parts-three-kernels> 、<https://springcraft-ai.github.io/brep-conformance/reports/2.0.2/opencascade/> |
| 长尾(极慢/超时)案例 | 存在(中位 27.5 s ~ 135 s;个别用例 120 s 超时) | **高**(对交互式产品) | <https://springcraft-ai.github.io/brep-conformance/reports/1.0.0/opencascade/> |
| 许可(LGPL-2.1 + 例外) | 明确,SaaS 风险低 | 低 | <https://github.com/open-cascade-sas/occt/blob/master/dox/introduction/introduction.md> |

---

## H. 明确标注「未找到确证」的项

1. **OCCT 拔模的失败率/频率**:无任何公开百分比。只能定性说「多个未修 bug、且现象随机」。
2. **200×150×60 汽车电子外壳(含筋/boss/卡扣)的重建耗时**:无可引用的实测。只有邻近类别数据(`housings/*` 25–41 ms、`molded/drafted-boss-and-rib` 9 ms),口径与本项目件型不完全一致。
3. **OCCT 官方 Docker 镜像的具体地址与 tag 规范**:仅确认仓库存在 build-push workflow。
4. **OCCT vs Parasolid / ACIS / CGM 在同一套基准下的量化对比**:brep-conformance 未收录这三个商业内核,故无一手横评数据。
5. **CGM 与 Parasolid 的具体费率**:Parasolid 只披露「净收入百分比、开发期无 license fee」;CGM 无公开数字。
6. **`BRepGraph` 能否在实践上承担「任意特征序列 + 回滚」**:8.0 才发布,具体参数化层仅 box/plane/loft 等少数,无第三方实践报告。
7. **OCCT 对「注塑件专用几何」(卡扣 snap-fit、螺柱 boss 带根圆、筋根圆角)的原生支持**:无专门特征;基准里 `molded/snap-fit`、`molded/drafted-boss-and-rib` 各只有 1 个用例,样本不足以支撑结论。

---

## I. 关键结论速览(供快速定位,详细依据见上文)

1. **OCCT 没有特征树**;参数化必须由应用层维护「特征序列 + 每步形状演化历史」。三条已验证的路线是:自建文档框架(FreeCAD)、纯脚本重跑(CadQuery/build123d)、OCAF(官方底座,但社区一致评价「难用、难调、文档差」)。OCCT 8.0 的 `BRepGraph` 是官方的第四种尝试,尚不成熟。
2. **拔模是 OCCT 最实质的短板之一**:`MakeDraft` 只出曲面;`DraftAngle` 禁止拓扑变化且只支持平面/柱/锥;`MakeDPrism` 需要基体且不支持草图内孔。带孔、带相切圆角、大角度的拔模有多个 2017–2026 年仍未修的 bug,且现象随机;公开基准里「拔模到与相邻面相交」那一档(`draft-until-faces-meet`)整行被判 `draft failed`。业界做法是把拔模做进基础几何(`taper at feature generation`),而不是事后加 dress-up。
3. **分型线/分型面/undercut 全部需要自建**。这不是 OCCT 独有的缺口——商业侧同样是应用层工具(SolidWorks Mold Tools 是一串独立命令)——但 OCCT 生态**没有可购买的成品模具模块**,而 Parasolid 生态有。Parasolid 的 `PK_BODY_taper`(按分型体双向拔模)是 OCCT 完全没有的对应能力。
4. **布尔是 OCCT 相对最强、圆角最弱**。公开基准(suite 1.0.0,OCCT 8.0.1.1):布尔 1192/1253 = 95.1%、倒角 171/171 = 100%、圆角 418/627 = 66.7%、整体 81.0%(3487 例)。共面几何、远离原点、跨尺度、重合螺纹是明确的脆弱区;长尾慢例(27.5–135 s)对交互式产品是真实风险。
5. **拓扑命名问题是真的,而且代价被低估**:内核里形状身份是内存指针,重建即失效;OCCT 只提供单步 `BRepTools_History`,持久命名要靠 OCAF TNaming(难用)或自建(FreeCAD 用了一个专职小组一年多,且官方声明「not completely solved」)。FreeCAD 1.0 的算法可作为参考实现:沿用未变元素 → 用 `Mapper` 查生成/修改 → 用上层已命名元素索引 → 用下层已命名元素组合。
6. **输出侧基本够用**:STEP AP203/214 稳,AP242「部分支持」、PMI 语义可导出(需 XCAF + AP242DIS)、PMI 图形表现需自建;体积/面积/惯性有 API 但默认重载在 B-spline 与切分体上有反例,须用 `Eps≤0.001` 的自适应重载并校验实体闭合;投影面积无原生 API,要 HLR 自建且退化视角会慢 40×;3MF 不支持(需 lib3mf),STL/glTF/OBJ/PLY 原生。
7. **服务端可行**:可裁模块构建到无第三方依赖、无 GUI;pythonocc-core 与 cadquery-ocp 都跟到 8.0.1 且活跃;并发模型必须是「一进程/一线程一份独立形状」,共享形状或 adaptor 会**静默**读错点。
8. **许可上 SaaS 友好**:OCCT 是 LGPL-2.1 + 例外;纯 SaaS 不触发分发义务,但静态链接 / AppStore / WASM 需另取商业许可;pythonocc-core 是 LGPL-3.0,OCP 包装层 Apache-2.0 而 OCCT 部分仍是 LGPL(版权方 2026-11 已就此提出合规 issue)。
