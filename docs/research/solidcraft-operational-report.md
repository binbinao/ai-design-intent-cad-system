# solidcraft 能力事实报告（v0.56.0）

调研日期：2026-12-06
调研对象：`tangency-labs/solidcraft`（https://github.com/tangency-labs/solidcraft）
核实基准 commit：`ba80a25f5c898d44ef43a1e15c9eacd34dac7369`（main，2026-12-06）
发布版本：`v0.56.0`（2026-12-05 发布）

## 方法与实测环境

本文档区分三类陈述：

- 【事实】：有可点击的来源（仓库原文 / 官方 docs / release notes），或我在本机实测并记录了命令与输出。
- 【推测】：由已核实的事实外推，未在文档或实测中直接确认。
- 【未找到确证】：在仓库 `docs/`、`README.md`、`ROADMAP.md`、release notes 或实测中均未找到。

实测环境：macOS（darwin 27.2.0），Apple M4；`solidcraft-cli 0.56.0`（从 v0.56.0 release 下载，584 MB 单文件二进制）；Python 包 `solidcraft==0.56.0`（PyPI，纯 Python wheel 588 KB）。所有 `solidcraft-cli` 调用均为真实执行，输出为原始 JSON。凡标注「实测」的数据均附命令行为；单机单次测量的绝对数字仅供量级参考，不代表官方基准。

> **先说一条与既定认知不符的事实。** 本次实测 `solidcraft-cli commands` 在 v0.56.0 返回 **1078 个命令 ID**（其中 776 个在当前设计状态下 `enabled`），MCP `list_commands {compact:true}` 同样返回 1078。并非 642。
> 来源：实测 `solidcraft-cli commands | jq length` → `1078`；`jq '[.[]|select(.enabled)]|length'` → `776`。
> 命令目录本身没有版本化快照可比对，因此「642」大概率来自更早的版本或某个过滤后的子集；【推测】不能作为当前事实使用。

---

## A. 参数化重算的成本与语义

### A.1 全量重建还是增量重算

【事实】**增量重算：从「第一个受影响的特征」开始重算到时间线末尾，并带评估缓存。**

- 用户文档原文：「Change Parameters (`parameters.change`). The timeline rebuilds from the first feature that uses them.」
  来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/book/src/guide/parameters.md
- 能力清单原文：「The timeline rebuilds incrementally; features can be edited, suppressed, renamed, reordered and deleted.」
  来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/capabilities.md
- 架构文档：L2 `doc` 层负责「the feature timeline and its incremental evaluation」。
  来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/architecture.md
- 语义边界（官方明确）：「An edit still recomputes the edited feature and **every later feature whose starting model changed**; in these parts every later feature works on the edited body, so early edits recompute almost everything, as they must.」
  即：**不是**「只重算直接依赖」，而是「受影响的特征及其所有下游」。对串联式零件（绝大多数注塑件）来说，改早期参数 ≈ 重算全链。
  来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/perf.md（"Recompute performance" 一节）

【事实】**评估缓存**（`docs/perf.md` 同节）：每个特征按「自身输入 + 文档上下文（构造平面、钣金/塑料规则、组件）+ 起始模型摘要」做键缓存；同一输入的结果永不重算；缓存上限 4096 条结果 / 64 MiB，跨 preview、scratch session 共享。`set_parameter` 的回复显式给出 `recomputed`（重建了几个特征）与 `restored`（复用了几个旧结果）。
来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/mcp.md（`set_parameter` 工具条目）

【事实】可引用的官方性能数据（`docs/perf.md`，"Recompute performance"，release build，机器负载约 45，作者自述 ±50% 波动，用 `solidcraft-cli bench-edit` 测得）：

| 设计 | 改动位置 | 构建 | 单次编辑 | 设回原值 |
|---|---|---|---|---|
| sample plate（20×20 pattern，10 特征） | 早期参数 `width` | 1764 ms（重算 10） | 1691 ms（重算 10） | 0 ms（重算 0） |
| sample plate（同上） | 晚期参数 `d9` | 1699 ms（10） | 812 ms（重算 1） | 0 ms（0） |
| oracle 58 phone stand（6 特征） | 早期 `d1` | 140 ms（6） | 140 ms（重算 5） | 0 ms |
| oracle 59 enclosure base（11 特征） | 晚期 `d8` | 11179 ms（11） | 5742 ms（重算 1） | 0 ms |
| oracle 62 heat sink（6 特征） | 早期 `d1` | 643 ms（6） | 697 ms（重算 5） | 0 ms |

另有冷重建数据（`docs/perf.md`，"Cold geometry rebuilds after 0.3.1"，0.3.1 时代，Windows）：公开的 21 特征 sensor enclosure 冷重建中位数 11.96 s → 8.85 s。

【事实】**本次实测的重算耗时（v0.56.0，Apple M4，单机）**：

1. 21 特征注塑盒（官方 `examples/acceptance/sensor_enclosure.json`，含 shell、fillet、snap fit、4 个 boss、pattern）：
   `solidcraft-cli run ... --save se.sc` 全量构建 **0.744 s**；
   `parameters.change {"wall":"1.5 mm"}` → `{"recomputed": 20, "restored": 1, "errors": []}`，进程总耗时 **0.36 s**；
   `parameters.change {"board_w":"80 mm"}` → `{"recomputed": 20, "restored": 1}`，**0.354 s**。
2. 3 特征简单壳件：改早期参数 `Len` → `{"recomputed": 3}`；把值改回 → `{"recomputed": 0, "restored": 0}`（缓存命中，耗时 < 0.1 s）。
3. `bench-open se.sc`（不带模型缓存）→ `{"step":"evaluate","adopted":false,"ms":388.4,"recomputed":21}`；带模型缓存 → `{"adopted":true,"ms":3.8,"recomputed":0}`。

⚠️ **注意**：`docs/perf.md` 里的历史数字（sensor enclosure 冷构建 8.85 s）与 0.56.0 实测（0.74 s）差一个数量级，两者不可混用。引用性能时必须以版本 + 命令为准。

【未找到确证】官方没有给出「改一个参数 → 重算 N 个特征 → 耗时」的通用模型，也没有分特征类型的单特征成本表。唯一可用的官方口径就是 `recomputed` 计数 + 自己 `bench-edit`。**结论：调用方应把「重算多少个特征」当作可观测指标来读取，而不是假设「只算受影响特征」。**

### A.2 `batch` 的 `dry_run` 语义

【事实】**`dry_run` = 建模但不提交（不是「只校验命令合法性」）。**

官方原文（`docs/mcp.md`，"Test risky edits with `batch` (`dry_run` and `expect`)"）：

> "Every step runs normally so `measure`, `inspect.clearance`, `inspect.interference`, and `expect` evaluate the simulated model, and SolidCraft then **unconditionally restores its checkpoint**, leaving the design and undo history untouched."

> "Disk-writing commands (`save`, `export`, `render.start`, etc.) and `rollback: false` are refused in dry runs before any step executes."

来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/mcp.md

【事实】实测确认（`solidcraft-cli mcp --headless`，同进程内）：

- 先 `solid.box`（40×30×10）→ `measure` 体积 12000 mm³。
- `batch {commands:[parameters.add W=1.2mm, solid.shell thickness=W], dry_run:true, verbose:false, expect:{bodies:1}}`
  返回 `{"dry_run":true,"ok":true,"completed":2,"rolled_back":true,"expectation":{"ok":true,"measured":{"volume_mm3":2867.712,...}}}`。
- 再 `measure` → 体积仍为 **12000 mm³**，设计未被修改。
- `batch {commands:[file.export ...], dry_run:true}` → `isError:true`，错误文案：`` `file.export` has disk or external side effects and cannot run in a `dry_run` batch ``。
- `batch {..., dry_run:true, rollback:false}` → `isError:true`，`` `dry_run: true` always rolls back the design and cannot be combined with `rollback: false` ``。

【事实】**可以用于「假设性重算」**。实测「壁厚 1.2 → 1.5，重量会变成多少，但不改变设计」：

```
batch {commands:[{parameters.change {changes:{Wall:"1.5 mm"}}}, {measure {summary:true}}],
       dry_run:true, verbose:false, report:true}
```

返回 `report.bodies.changed[0]` 含 `volume_mm3:{before:11968.51, after:14803.50, delta:2834.99}`、`mass_g:{before:15.439, after:19.0965, delta:3.657}`、`area_mm2`、`center_of_mass` 各 before/after/delta 与 `distance_mm`；`report.features` 给出 `newly_in_error` 等；`report.tolerance` 声明比较容差（`relative: 1e-?`、`absolute: 1e-9`）。
随后 `measure` 确认设计未变（11968.51 mm³）。

### A.3 `expect` 后置断言能断言什么

【事实】**只有三个量：`volume_mm3`、`bodies`、`bbox`（外加 `tol`）。不能断言质量、表面积、参数值、某个面。**

官方原文与示例（`docs/mcp.md`）：

```
"expect": {"volume_mm3": 59824.9, "tol": 0.002, "bodies": 1,
           "bbox": {"min": [0,0,0], "max": [140,90,30]}}
```

- 每个键可选，但 `volume_mm3` / `bodies` / `bbox` 至少要有一个。
- `tol` 相对体积，默认 `0.002`（0.2 %）。
- bbox 每个坐标必须落在 **0.05 mm** 内。
- 通过后回复增加 `"expectation": {"ok", "measured": {volume_mm3,bodies,bbox}, "expected", "mismatch": [...]}`。
- 不满足时工具结果为 `isError: true`，**设计保留为已构建状态**（可 undo），由调用方决定回滚/改特征/继续。
- `expect` 是**工具参数**，不是 `batch` 的某个 step 的键（step 里带 `expect` 会被当成未知键）。
- 非法 `expect`（未知键、类型错、负 `tol`、bbox 少坐标）在任何步骤执行前拒绝。

来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/mcp.md

【事实】实测拒绝质量断言：`expect:{"mass_g":5.0}` → `isError:true`，文案：`` expect: unknown key `mass_g`; its keys are: volume_mm3, tol, bodies, bbox ``。

【事实】实测不满足时的完整文案：
`expectation not met: volume: measured 12785.3982, expected 123456 (-89.64 %). The design is kept as built: inspect it, then fix it (timeline.edit, undo) or carry on.`

【推测】若需要断言质量/表面积/参数，唯一路径是 `dry_run:true` + 在 batch 里插一个 `measure`/`inspect.measure` step 读结果，或用 `report:true` 读 before/after；`expect` 本身不覆盖。

### A.4 `measure` 能返回哪些质量属性

【事实】`measure`（MCP 工具）/ `inspect.measure`（同名引擎命令）每个 body 返回：

`area_mm2`、`bbox {min,max}`、`center_of_mass [x,y,z]`、`density_g_cm3`、`mass_g`、`volume_mm3`、`faces`/`edges`/`vertices`、`face_types{plane:…}`、`kernel{faces,edges,shells,vertices}`、`closed`、`material`、`measured_by`（实测为 `"smlib"`）、`notes`。
`total` 汇总体/面/边/点/体积/质量，并给出 `open_bodies_skipped`；`unmeasured_bodies` 单独列出无法测量的体与原因。

来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/mcp.md（`measure` 条目）
实测输出（`solidcraft-cli exec --in pcase.sc inspect.measure '{}'`）确认上述全部字段。

- **体积**：有（仅闭合、朝向一致的体；开放曲面为 null/省略）。
- **表面积**：有（`area_mm2`）。
- **质心**：有（`center_of_mass`；另有 `inspect.center_of_mass` 命令按密度加权汇总）。
- **惯性矩**：**`measure` 不返回**。惯性张量在另一条命令 `assembly.mass_properties` 中，字段为 `inertia_world_kg_mm2` / `inertia_local_kg_mm2`（3×3，绕质心，单位为 kg·mm²，对角线为惯性矩、非对角线为取负的惯性积，符合 URDF 约定），并对每个 occurrence 与刚体组给出 `mass_kg`、`center_of_mass_mm`、`center_of_mass_local_mm`。实测单零件设计上可正常返回该张量。
  来源：https://github.com/tangency-labs/solidcraft/blob/main/crates/engine/src/schema/mass_properties.rs
- **包围盒**：有（`bbox`，世界坐标 mm）。
- **精度声明**：**没有针对 `measure` 的精度声明**【未找到确证】。可引用的相关口径只有：参考件校验的相对容差 1e-3（体积/面积）、质心与包围盒「在零件尺寸的 1e-3 内」；以及 `expect` 的默认 0.2 % / 0.05 mm。
  来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/oracle.md
- **实测精度旁证**：40×30×20 壳件（壁厚 1.2）实测体积 `11968.512000000002`；解析值 `80·60·20 − 77.6·57.6·18.8 = 11968.5120`，误差 < 1e-12 相对。
- **性能旁证**（官方）：「Measuring a body of 5000 faces (a modelled thread): 13 s to 0.8 s.」
  来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/robustness.md

---

## B. 多方案分支 / 对比

### B.1 有没有「配置(configuration)」机制

【事实】**有，且是一等公民，语义接近 SolidWorks 的 configuration，并额外支持有序规则（rules）。**

命令面（`docs/configurations.md`）：`config.configure`、`config.column`、`config.row`、`config.activate`、`config.preview`、`config.table`、`config.rule`、`config.rules`。

- 列的类型：参数、特征抑制、物理材料、body 外观、component 外观、语义 face 外观。
- 行：`config.row {name, values, from(复制), rename, index(排序), delete}`；行有稳定 id，重命名保 id。
- 切换：`config.activate {row}` —— 「sets its parameter values and suppressions」，**一次可撤销操作**（undoable）；`config.table` 返回 `active` 与 `matches`（当前设计是否仍等于活动行的值，手工改动会使其变 false）。
- 预览：`config.preview {row}` 在 **scratch 设计**上重建，返回 `parameters`/`preview`/`trace`/`errors`，「leaves the current geometry, active row, and undo history unchanged」。
- 规则：`config.rule` 支持 `always` / `parameter`（eq ne lt le gt ge）/ `all`/`any`/`not` 复合条件；效果为 `drive_parameter`、`drive_suppression`、`parameter_range`（含端点，`1 cm == 10 mm`）、allowed values。上限 2048 条规则、8 层嵌套、64 节点。
- 联动：`component.insert_design {configuration: 行名或 id}` 可让同一源文件的不同行作为不同组件插入装配（例：螺栓 `M6x20` 与 `M6x30` 同源）。

来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/configurations.md

【事实】实测完整链路（`pcase.sc`，参数 `Wall=1.2 mm`）：
`config.configure {params:["Wall"]}` → `config.row {name:"Thin", values:{"param:Wall":"1.0 mm"}}` → `config.row {name:"Thick", values:{"param:Wall":"2.0 mm"}}` → `config.table` 返回 3 行（Default/Thin/Thick）含 `id` 与目标元数据 → `config.activate {row:"Thick"}`（返回 `active:"Thick","matches":true`）→ 保存后 `inspect.measure` 体积由 11968.51 变为 **19392.0 mm³**，`Wall` 表达式变为 `"2.0 mm"`；`config.preview {row:"Thin"}` 返回 `parameters[Wall].value = 1.0` 且不改当前设计。
注意：`config.row` 要求列先用 `config.configure` 建好，否则报 `` `param:Wall` is not a column (config.column adds one) ``。
另注意：`config.activate` / `config.preview` **不返回质量属性**，只返回参数与 trace；要拿体积/质量需随后 `inspect.measure`（或改用 `inspect.parameter_variants`）。

### B.2 能否把设计状态快照到磁盘再恢复（而非重跑命令序列）

【事实】**能，且是官方主路径：`file.save` 默认把「已评估的模型」一并写入设计容器，重开时不重建。**

- `file.save` 参数：`format?: container|json`、`compression?: fast|compact`、`cache_level?: 1..9`、**`cache?: bool`（默认 true）**，文档原文：「`cache?: bool` (the evaluated model, so the design opens without rebuilding; default: true; left out, without waiting, while an imported …)」。
  来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/mcp.md（`save` 条目）/ 实测 `solidcraft-cli commands --id file.save`
- 机制文档：「Open takes the model as the design's evaluation (`Model::adopt`) when the key matches and every feature's fingerprint … is the one the opened document gives it now. **Nothing is evaluated**」；指纹不匹配则按时间线重算，仅此而已。环境变量 `SOLIDCRAFT_NO_MODEL_CACHE` 可强制不用缓存。
  来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/design-container.md
- 实测（21 特征注塑盒）：`bench-open se.sc` → `{"step":"evaluate","adopted":true,"ms":3.81,"recomputed":0}`；`SOLIDCRAFT_NO_MODEL_CACHE=1 bench-open` → `{"adopted":false,"ms":388.4,"recomputed":21}`。**约 100× 差距。**
- 另有 `document.export` / `document.import` 控制方法，把整份设计的 JSON 交给宿主保管、再原样装回（时间线与参数都保留，装回后是「已保存」状态、无 undo）。这两个是 **control method，不是命令**，因此不能在 `execute`/`batch` 里调用（实测 `unknown command 'document.export'`）。
  来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/control-protocol.md

【事实】还有一个独立的、面向分析工具的只读快照：`solidcraft-exchange` crate / `solidcraft-cli export-snapshot`，输出 schema 1 的 JSON（参数、材料、每 body 的焊接网格与带名字/类型的面边角、特征时间线），支持 `--param name=value` 覆盖、`--suppress F<ID>`、`--edits`（suppress/partition/split_face）。**它不能反向装回成设计**，是单向导出。
来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/formats/exchange-snapshot.md

### B.3 能否在一个进程/会话里同时持有两个变体做对比

【事实】**不能持有两个独立设计。** headless 会话严格单设计：

- 实测 `execute document.list` → 只有一个 document；`new_design {new_tab:true}` → `isError:true`，文案：`` invalid parameters for `file.new`: `new_tab` needs the desktop window, which has design tabs; **this host holds one design** ``。
- 文档口径：「The server holds **one active design**, including its parameters and history, until the process exits. Use `new_design` or `open` between independent jobs… Use **separate server processes** for independent concurrent jobs; do not interleave edits to different designs on one connection.」
  来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/mcp.md（"Reuse a headless session from another program"）
- `--http` 模式下多个客户端共享的是**同一个**设计会话（见 E.2），不是各自一份。

【事实】**但「同时比较多个变体」有专门的一等命令，不依赖两个活的文档**：

1. `inspect.parameter_variants {variants:[{name, set:{参数:值}}]}` —— 「Rebuilds a **separate copy** for each candidate」；1–12 个变体，每个最多 16 个参数；返回 `baseline`（volume/mass/bodies）与每个变体的 `metrics{volume_mm3, mass_g, bodies, …}`、`ms`、`ok`、`diagnostics{failed, warned, joints_lost, joints_flipped, sketches_failed, sketches_flipped}`。设计本身与 undo 历史不变。
   实测（`Wall` 1.0 / 1.5 两变体）：`baseline 11968.51 mm³ / 15.439 g`；`Lighter 10044.0 mm³ / 12.957 g (19.7 ms)`；`Thicker 14803.5 mm³ / 19.097 g (22.8 ms)`。
   来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/book/src/guide/parameters.md
2. `inspect.parameter_sweep {parameter, values|from/to/steps}` —— 单参数扫描，最多 200 值，每值报 `ms`、`ok`、`failed`/`warned` 特征、`joints_lost`、`sketches_flipped` 等回归；不修改设计。
3. `check_parameters {set:{...}, report?, bodies?, summary?}`（MCP 工具，非引擎命令）—— 「one `edit.checkpoint`, every value set in one `parameters.change {changes}` (**one rebuild**), the reports read, then `edit.restore_checkpoint`」；返回 `values`、`recomputed`、`measure`（与 `measure` 工具同构）、`errors`、`warnings`、`cylinders`、`restored:true`。官方说明它替代「set→measure→body_topology→set back」的 4–5 次调用与最多 16 s 的重建。
   实测：`check_parameters {set:{Wall:"1.5 mm"}, summary:true}` → `measure.total.volume_mm3 = 14803.5`，`restored:true`；随后 `measure` 回到 11968.51。
   来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/mcp.md
4. 配置行切换（B.1）：同一设计内切换行，等价于「同一份设计的多个参数组」，但同一时刻只有一个生效。

【推测】若确实需要两个「活的」变体并行交互（例如并排旋转对比），只能开两个 `solidcraft-cli mcp` 子进程（各持一份设计），或者用一个进程 + 两种 `--in` 文件交替 `open`（有重开成本）。官方文档没有推荐此用法。

---

## C. 失败行为

### C.1 建模命令失败时返回什么

【事实】**返回自然语言字符串，没有结构化错误码。** 分类只有「前缀约定」与「JSON-RPC 层错误」两类。

- 引擎失败（参数错、特征失败）→ MCP 工具结果 `isError: true`，第一块 content 是引擎消息文本。文档原文：「an engine failure (bad command parameters, a feature that fails) is a tool result with `isError: true` and the engine's message, which the model can read and correct.」
- 工具名/参数不符合工具 schema → JSON-RPC `-32602`。
- `--structured` 模式下额外给 `structuredContent: {result: <字符串>, notes?}`。**实测 `structuredContent.result` 仍是一个字符串**，不是对象：

```json
{"content":[{"type":"text","text":"invalid parameters for `solid.fillet`: [0,0,0] is where 3 edges meet: give a point along one edge, such as its midpoint"}],
 "isError":true,
 "structuredContent":{"result":"invalid parameters for `solid.fillet`: [0,0,0] is where 3 edges meet: …"}}
```

来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/mcp.md（"Errors"）

【事实】实际文案的可解析前缀（实测收集）：

| 前缀 | 含义 | 实测样例 |
|---|---|---|
| `invalid parameters for \`<cmd>\`:` | 参数语义错（几何上不成立/找不到对象） | `` invalid parameters for `solid.fillet`: no edge at [0, 0, 0]: the nearest edge is 28.825 mm away `` |
| `not supported yet:` | **内核明确不支持该情形**（不是参数错） | `` not supported yet: the round of radius 50 mm on the edge at (40.000, 0.000, 0.000) would cut through the material behind it into the hollow at (38.800, 0.000, 1.200) and open the part; the largest radius that fits is 4.097056 mm `` |
| `unknown command \`x\`` | 命令 ID 错（含拼写建议） | `` unknown command `sketch.rect` (did you mean `sketch.text`?) `` |
| `expectation not met:` | `expect` 断言不满足 | 见 A.3 |
| `features fail after this batch that did not fail before it:` | batch 步骤全成功但导致既有特征失败 | 见 C.3 |

- 进程退出码：`solidcraft-cli exec` 失败时 **exit 1**，错误写 stderr（实测）。`eval` 遇到「有体测不出来」也 exit 1，`--allow-errors` 可强制 0。
- batch 的结构化程度最高：`failed.index` / `failed.command` / `failed.error`、`rolled_back`、`undone`、`applied`、`not_run`、`results`。**这是唯一带「步骤定位」的结构化失败信息。**

【事实】内核侧其实有一套 54 种 `ErrorKind` 的类型化错误模型（`ErrorKind` 为 `#[repr(u16)]`、`#[non_exhaustive]`、稳定 code + snake_case 名），但它是 **solidcore 内部 / Rust API 层**，且该设计文档状态为「Draft, adopted in principle」；**没有任何字段出现在 MCP 载荷里**。
来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/rfcs/0024-error-model.md

【事实】**有错误分类文档**：`docs/robustness.md` 有「Known limitations（counted as "not supported", with a clear message）」小节，明确列出两类「按 not supported 计数、给出明确消息」的限制：① shell 壁厚超过实际壁厚或台阶；② 两个曲面之间、或终止在非平面上的 fillet/chamfer。同页还有 1000 seed 模糊测试的失败统计。
来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/robustness.md

⚠️ **对确定性推导器的实际含义**：错误只能靠字符串匹配（前缀 + 正则抽数字，如 `the largest radius that fits is 4.097056 mm`）。官方没有稳定错误码，也没有 schema 描述错误对象。**一旦 release 改变措辞，任何基于文案的分支都会静默失效**——这与 ADR-0009 的版本锁定直接相关。

### C.2 `dry_run` + `expect` 做「生成前预检」是官方推荐范式吗

【事实】**是。** `docs/mcp.md` 的 "Workflow patterns" 第一节标题就是 **"Test risky edits with `batch` (`dry_run` and `expect`)"**，原文：

> "Before committing a multi-step edit—such as fillets, shelling, or boolean cuts—test it in a single `batch` call with `dry_run: true`, `verbose: false`, and an `expect` check. … Once the simulated numbers match, **replay the same `commands` without `dry_run: true`** (rollback on error remains enabled by default)."

来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/mcp.md

配套还提到：加 `report: true` 可拿到「这次编辑到底改了什么」（新增/删除/改名的 body、每个体的体积/质量/质心/包围盒前后差、转向或镜像但体积未变的体、新失败的特征、新冲突的关节），且都是回滚前测得的。

另有 `workflow prompts` 中的 `check-parameters`（"sweep driving parameters without mutating the saved design"）和 `diagnose-feature`，属于官方内建的预检/诊断提示词。
来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/mcp.md（"Resources, subscriptions, prompts"）

### C.3 失败会不会污染设计状态

【事实】**单条 `execute` 失败：设计不变。** 文档：「Failures leave the design unchanged.」（`execute` 工具条目）

【事实】**`batch` 原子性保证的是「已完成的步骤被撤销」，不是「整个设计回到一致状态」。** 精确语义（`docs/mcp.md` `batch` 条目）：

- 默认 `rollback: true`；「Run steps in order, **stop at the first error** and undo the completed steps.」
- `rolled_back` **只在「请求了回滚 **且** 设计确实回到 batch 起点」时为 true**（已完成的步骤被撤销，或一步都没跑）；`rollback:false` 或「设计回不去」时为 false。
- 回复给出 `undone`（撤销了几步）、`applied`（哪些步骤的改动留在设计里）、`not_run`（从未发送的步骤）。

实测确认（40×30×10 箱 → fillet r3 → shell 1.2 → fillet r999 失败）：
`{"ok":false,"completed":2,"rolled_back":true,"undone":2,"applied":[],"failed":{"index":2,"command":"solid.fillet","error":"not supported yet: …"}}`；随后 `inspect_design` 显示只剩原始 Box，体积 12000 mm³，`undo:1`。

【事实】**有两条明确的「不原子」例外，都会留下脏状态：**

1. **`parameters.change` 让既有特征失败时，步骤仍然「成功」**，`batch` 不报错，只在回复的 `failing` 里列出失败特征。原文：「Steps can all go through and still leave a feature failing: a `parameters.change` that makes an earlier feature fail goes through and lists the feature only in its own `errors` (#24349).」
   实测：`batch {commands:[parameters.change {wall:"20 mm"}]}` on 21 特征注塑盒 → `isError:true`，文案 `` features fail after this batch that did not fail before it: Lid lip (invalid value: offset source vanished); Lid lip (sketch `Lid lip` failed: …). The design is kept as built: inspect it, then fix it (timeline.edit, undo) or carry on. ``；随后 `inspect_design` 显示 body 体积已变成异常值（Case 257948 mm³），时间线里 2 个特征带 `error`。**设计没有被回滚。**
2. **`expect` 不满足时**，设计保留为已构建状态（undoably），由调用方决定。

【事实】跨客户端并发时的原子性：`--http` 下「concurrent HTTP requests are dispatched serially in strict FIFO order so the session is never corrupted」，但官方建议多客户端编辑同一设计时把多步编辑包进单个原子 `batch`（默认 `rollback:true`），并用 `document.revision` 协调读写。

【事实】`check_parameters` / `inspect.parameter_variants` / `inspect.parameter_sweep` / `config.preview` 都在**副本或 checkpoint** 上工作，明确「不留改动」；`check_parameters` 若 checkpoint 恢复失败会返回 `restored:false` + `restore_error` 并警告「试过的值还在设计里，保存前先改回去」——这是唯一被文档承认的脏状态风险点。

---

## D. 3D 预览路径

### D.1 浏览器 WASM 形态的实际成熟度

【事实】**是真实可用的完整 WASM 应用，不是 demo。本次在浏览器里跑通了建模与导出。**

- 官方入口：https://solidcraft.io/app（重定向到 `app.solidcraft.io`），另有 `app-rc`、`app-edge` 两个通道，可离线（service worker）。
  来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/downloads.md
- 自托管：`cargo xtask` 产出 `solidcraft-web-<ver>.zip`（静态站点）。
- 浏览器内 JS API（`docs/browser-api.md`）：`window.solidcraft.execute(command, params)`、`.request(method, params)`、`.commands()`、`.inspect({measure:true})`、`.buttons()`；调用与桌面控制通道同一套命令 ID、参数、handler 与 undo 历史，「No separate engine or server is started」。
  来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/browser-api.md

【事实】我于 2026-12-06 在 Chrome 中打开 `https://solidcraft.io/app` 实测（该通道当时构建为 **v0.55.0**，右上角可见）：

- `window.solidcraft` 存在；`solidcraft.commands()` 返回 **1062** 个命令（同机 0.56.0 CLI 为 1078）。
- `solidcraft.execute('solid.box', {length:30,width:20,height:10,body_name:'T'})` 成功，`ms: 89.3`。
- `solidcraft.inspect({measure:true})` 返回完整体积/面积/包围盒/质心/拓扑（6000 mm³，`measured_by:"smlib"`）。
- `solidcraft.execute('solid.draft', {faces:[[30,10,5]], angle:'2 deg', neutral:{origin:[0,0,0],normal:[0,0,1]}})` 成功。
- `solidcraft.execute('view.apply', {camera:{target, yaw, pitch, distance}})` 成功（可编程控制相机）。
- `solidcraft.execute('file.export', {path:'/T.glb', format:'glb'})` → 1764 bytes；`{path:'/T.step'}` → 12508 bytes（写入浏览器虚拟 FS）。
- `solidcraft.request('ui.inspect')` 返回 `adapter: "BrowserWebGpu · …"`；`navigator.gpu` 存在（WebGPU 路径）。
- **注意**：`solidcraft.execute('inspect.thickness', …)` → `Error: unknown command 'inspect.thickness'` —— 该命令是 0.56.0 新增，0.55.0 的 web 构建没有。

【事实】交互式 3D 预览（旋转/缩放/选择/测量面板）是**主 UI 本身**的能力：`docs/book/src/guide/getting-started.md` 描述 web 版支持 3Dconnexion 空间鼠标（Gamepad API）、`?webgl` 强制 WebGL2 回退、`?sample` 直接开示例件；`ui-tour/navigate.mp4` 与 `shortcuts.md` 描述导航。
来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/book/src/guide/getting-started.md

【推测】「在网页里做测量」：内置 Measure 面板可用；若要从你自己的页面程序化取数，走 `window.solidcraft.inspect({measure:true})` 或 `execute('inspect.measure', …)`（实测可用）。若要把 SolidCraft 当**嵌入式查看器**，官方提供 `?embed=editor`（裁剪掉应用栏与启动页、不落盘），并要求同源 iframe 才能拿到 `frame.contentWindow.solidcraft`。
来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/browser-api.md

⚠️ 版本漂移是实际风险：release web 构建可能落后于同日 CLI/桌面（本次为 0.55.0 vs 0.56.0），因此**浏览器里能用的命令集 ≠ 你锁定的 CLI 版本能用的命令集**。

### D.2 headless 形态怎么出预览图

【事实】**三条路径，都可用。**

1. **MCP `screenshot` 工具**：返回 PNG image content block；参数 `view?`(iso/top/front/back/bottom/left/right/home/fit/或命名视图)、`camera?`({target,yaw,pitch,distance,fov?}，mm 与**弧度**)、`path?`、`width?`、`height?`、`source?`(window/model)、`grid?`、`axes?`。回复带 `renderer`：`gpu` / `gpu-software` / `cpu`（`cpu` 会附 `warning`，且**无分析着色**）。
   headless 下是「a render with the viewport's pipelines on a headless GPU device」；适配器缺失则退回 CPU 光栅器。
   来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/mcp.md
2. **CLI `snapshot`**：`solidcraft-cli snapshot --in part.sc --out shot.png [--view iso|… | --camera JSON] [--width W --height H] [--no-grid] [--no-axes] [--transparent] [--body NAME:opacity=0.3,color=#rrggbb] [--tool NAME] [--section z=27] [--quality coarse|normal|fine|ultra] [--param NAME=EXPR]`。
   实测：`snapshot --in pcase.sc --out shot.png --view iso` → `{"renderer":"gpu","width":1280,"height":800,"bytes":482k}`，**中位耗时 0.22 s**（3 次）。另有 `solidcraft-cli gpu` 可查适配器（本机 `Metal / Apple M4 / hardware`）。
3. **异步 render job（持久 headless / bridged 会话）**：`render.preflight`、`render.start`、`render.status`、`render.cancel`、`render.export`，图像字节保留在会话里直到显式导出 PNG。
   来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/mcp.md 与 https://github.com/tangency-labs/solidcraft/blob/main/docs/render-jobs.md

【事实】**导出 GLB 给 three.js 是官方明确支持的路径**，且带前端需要的材质信息：

> 「GLB writes binary glTF **in metres with Y up**, with each body's colours, metallic, roughness and opacity (alpha blended when not opaque) and the Glass a render setup gives it (glTF transmission, IOR and volume), and each occurrence a named node holding its part's bodies (`hierarchy: false`: every body flat in world coordinates).」

来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/mcp.md（`export` 条目）

【事实】实测 GLB：`asset.generator = "SolidCraft 0.56.0"`，`version 2.0`，1 mesh / 2 nodes（含命名节点）。网格密度确实受 `quality`/`chord` 控制（同一圆柱体，R10×H5）：
`quality:standard` → 1023 顶点 / 43.9 KB；`fine` → 2086 顶点 / 88.8 KB；`finest` → 2086 顶点 / 88.8 KB；`chord:0.5` → 68 顶点 / 3.5 KB。
（`quality` 定义为「2e-4 / 5e-5 / 1e-5 × 每个 body 包围盒对角线，最小 0.001 mm」；`chord` 为 0.001–1000 mm，与 `quality` 互斥。）
**对纯平面体（如方盒）改 quality 不改变字节数**——三角化由平面拓扑决定，不受弦差影响。

### D.3 `export` 支持哪些格式、有没有 web 预览优化选项

【事实】MCP `export` 的 `format` 枚举：`step, stp, iges, igs, 3mf, 3mf-tagged, stl, stla, obj, glb, usd, usda, usdc, usdz, 3dm, urdf, mjcf, sdf`；`file.export` 命令的枚举为 `stl|stla|obj|step|3mf|3mf-tagged|glb|usd|3dm|urdf|mjcf|sdf|json` 或 `plugin_id.entry`（导出器插件）。
另有专用命令：`file.export_step`、`file.export_stl`、`file.export_3mf`、`file.export_obj`、`file.export_urdf`、`file.export_mjcf`、`file.export_sdf`、`file.export_view_dxf`。
`file.export_step` 支持 `face_names: {body: {persistent_face_name: export_name}}`（把面名写进 `ADVANCED_FACE` 记录，供 Netgen 之类使用）与 `stamp`（写 provenance 散列，配合 `file.verify_export`）。
来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/mcp.md、https://github.com/tangency-labs/solidcraft/blob/main/docs/formats/step-face-names.md

【事实】实测 STEP 头：`FILE_SCHEMA(('AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF { 1 0 10303 442 1 1 4 }'))`，`SI_UNIT(.MILLI.,.METRE.)`，`FILE_DESCRIPTION(('SolidCraft model'),'2;1')`。

【事实】**没有专门面向 web 预览的导出预设**（无 "web" / "preview" / mesh 简化档）。可用的相关旋钮只有：

- `quality: standard|fine|finest` 或 `chord: <mm>`（对 STL/ASCII STL/OBJ/3MF/3MF-tagged/GLB/OpenUSD/Rhino/URDF/SDF 生效）。
- `hierarchy: false`（把所有体平铺到世界坐标，减少节点树）——GLB 专用。
- `lay_on_print_faces`（STL/3MF，为切片器摆平，与 web 无关）。
- 3MF 的 `3mf-tagged`（三角形携带 B-rep 面标签，面向网格/分析工具）。
【未找到确证】GLB 的 Draco / meshopt 压缩、LOD 层级、贴图内嵌（除 OpenUSD `.usdz` 的 `render_setup`/`images`）。

---

## E. 服务端集成

### E.1 `solidcraft-cli mcp --headless` 的通信协议与长驻模式

【事实】**stdio 上的 JSON-RPC 2.0，一行一条消息。** 协商的协议版本：`2025-06-18`、`2025-03-26`、`2024-11-05`。stdout 只走协议消息，错误走 stderr。
来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/mcp.md 开篇

【事实】**有长驻模式，而且这是官方推荐做法**：

> 「For a program that makes many parts, **keep one `solidcraft-cli mcp --headless` process running** and use its stdio connection for successive tool calls. The server holds one active design, including its parameters and history, until the process exits. Use `new_design` or `open` between independent jobs… Use separate server processes for independent concurrent jobs.」

来源：同上（"Reuse a headless session from another program"）

【事实】Python 包 `solidcraft` 自身就实现了「一个 `solidcraft-cli mcp` 进程 + 一个 MCP 会话」的 `Client`（`_mcp.py`），以及一个**跨脚本共享的本地 session daemon**：`solidcraft-session serve` 启一个 daemon，把 `{"port","token","pid"}` 写到 `~/.solidcraft/session.json`（owner-only），多个脚本进程通过 `127.0.0.1:port` 上的**行分隔 JSON**（`{"token","tool","args"}` → `{"result","notes","images"}` / `{"error"}`）共用同一个会话；daemon 内部用一把锁串行化 tool 调用。
来源：`solidcraft 0.56.0` wheel 内 `solidcraft/_daemon.py`（PyPI 包内容）

【事实】实测冷启动开销（Apple M4，`solidcraft-cli 0.56.0`，每项 5 次取中位）：

| 场景 | 中位耗时 |
|---|---|
| `solidcraft-cli --version`（不建会话） | 0.017 s |
| `mcp --headless` 处理 `initialize` 一条即退出（进程总时） | **0.007 s** |
| `mcp --headless` 处理 `initialize + initialized + tools/list + execute + measure + execute + measure + batch(dry_run) + measure` 共 9 条后退出（进程总时） | **0.035 s** |
| `solidcraft-cli exec solid.box`（一次性建体，进程总时） | 0.015–0.036 s |
| `snapshot`（读 3 特征设计 + 1280×800 GPU 渲染 PNG，进程总时） | 0.22 s |
| 首次下载 CLI 二进制（238 MB） | 32 s |

【事实】二进制体积：`~/Library/Caches/solidcraft/cli/0.56.0/solidcraft-cli` = **584 MB**；release 中的 `solidcraft-cli-0.56.0-macos-universal.zip` = 237.7 MB。

【未找到确证】官方文档没有给「冷启动到可用」的官方数字（`docs/perf.md` 只测建模/打开/渲染，且明确说「Neither log measures the exact GPU first frame」）。上表为本次实测。

【推测】以「一次进程启动 ~7–35 ms、单次工具调用 0.1–100 ms、渲染 0.2 s」的量级看，**每次调用都起进程也是可接受的**（相对 LLM 延迟完全可忽略），长驻进程的主要价值不是省启动时间，而是**保住内存里的设计与评估缓存**（避免每次重放 `saved_model` 之外的冷重建）。

### E.2 `--http` 模式的形态、多客户端共享与并发安全

【事实】**标准 MCP Streamable HTTP，路径 `/mcp`，仅环回，强制 Bearer 认证。**

- 绑定地址白名单：`127.0.0.1:PORT`、`127.0.0.1:0`、`[::1]:PORT`、`localhost:PORT`；`0.0.0.0`/`[::]`/LAN IP 在启动时拒绝。实测错误文案：`` mcp: refusing to bind MCP HTTP server to non-loopback address 0.0.0.0:7777: only loopback addresses (127.0.0.1 or [::1]) are permitted ``。
- 认证：每个请求必须 `Authorization: Bearer <token>`（常量时间比较）。token 来自 `--http-token-file` / `SOLIDCRAFT_MCP_TOKEN`，否则从 OS 熵生成 32 字节 hex 并**必须**用 `--http-info-file` 落盘为 `{"url","token","pid"}`（Unix 0600；生成 token 从不打印到 stderr）。
- DNS rebinding 防护：非环回 `Host`/`Origin` → `403`。
- 端点：`POST /mcp`（≤16 MiB；`initialize` 返回 per-client `Mcp-Session-Id`，后续请求须带；返回 `application/json` 或 `text/event-stream`；notification → `202`）；`DELETE /mcp` 关闭该客户端会话；`GET /mcp` → `405`（不推送 server-initiated SSE）。

来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/mcp.md（"Streamable HTTP (`--http`)"）

【事实】**可以多客户端共享一个进程，且共享的是同一个内存中的设计。**

> 「**all connected clients share the same in-memory design session**, and concurrent HTTP requests are dispatched **serially in strict FIFO order** so the session is never corrupted. When multiple clients edit the same design, wrap multi-step edits … in a single atomic `batch` (default `rollback: true`) … and check `document.revision` when coordinating reads and writes across clients.」

【事实】实测（`mcp --http 127.0.0.1:0 --http-info-file h2.json --in pcase.sc --allow-path …`）：

- `initialize` → `200`，响应头带 `Mcp-Session-Id: bfa3d7e9…`。
- 客户端 1 用该 SID `tools/call measure` → 返回 `Case` 体积 11968.51 mm³。
- 客户端 2 独立 `initialize` → 拿到**不同**的 SID（`e976b134…`）；用 SID2 `measure` → **同一份设计的同一结果**（证明共享）。
- 无 token → `401`；伪造 `Host: evil.example.com` → `403`。

【事实】**并发安全性 = 「串行化 + 不保证事务跨调用」**：请求级 FIFO 串行，因此不存在数据竞争；但两个客户端各自的「读-改-写」之间没有隔离，官方对策是把多步编辑包进一个 `batch`。`document.revision` 用于检测期间是否被改过。

### E.3 单次启动进程到可用的开销量级

见 E.1 表格。摘要：**`initialize` 往返 ~7 ms（进程总时）；一次完整 9 次工具调用的 headless 会话 ~35 ms；首次下载二进制 32 s / 238 MB。**

【未找到确证】官方文档未给冷启动时间；也未给桌面 App 的冷启动数据（`docs/perf.md` 只有打开设计与渲染的分阶段数据，如「A 5,484-feature design takes 34 s instead of 198 s」是 0.56 的打开优化，属设计打开而非进程启动）。

### E.4 资源限制

【事实】**建模本身没有内存/CPU 限制文档。** 仓库里被明确限制的东西都不是「建模」：

- 插件沙箱（`--plugin-limits`）：默认上限 fuel `100000000000`、`max_memory_mib 128`、`max_host_calls 256`、`max_deadline_ms 30000`；单次调用默认 `10000000` fuel / `64 MiB` / `256` calls / `5000 ms` guest 时间。
- 评估缓存：4096 条结果 / 64 MiB。
- 显示网格缓存：8 MiB / 1024 bodies / 100000 triangles。
- 图纸（drawing）sheet 保留的 prepared bodies：256 MiB，整张 sheet 512 MiB。
- 打开文件大小：设计 256 MB、STEP/导入 512 MB，`--max-file-size` 可提到 16 GB。
- HTTP 请求体 16 MiB；browser API 请求 16 MiB、最多 256 个 pending。
来源：`solidcraft-cli --help`、https://github.com/tangency-labs/solidcraft/blob/main/docs/perf.md、https://github.com/tangency-labs/solidcraft/blob/main/docs/mcp.md

【事实】本次实测峰值 RSS（`/usr/bin/time -l`）：`eval se.sc`（21 特征）= **57.4 MB**；`mcp --headless --in se.sc` 会话 = **66.2 MB**。

【事实】**「大件会不会爆内存 / 会不会卡死」有官方证据表明是真实风险，但形式是「超时」而非「OOM」**：
`docs/robustness.md` 的 1000-seed 模糊测试结果：`clean 53.8%`、`failed 27.1%`、`invalid body 0.9%`、`volume the wrong way 0.2%`、**`over 90 s 18.0%`**；并注明「A "timeout" there is mostly a design whose booleans are very slow (seed 20 finishes in 2 min 8 s alone), not a hang」；「Still failing」小节还列出「Very slow booleans on bodies with many patterned features」。

⚠️ 对本项目的含义：**没有可配置的单次建模 CPU 时间/内存预算**，只有 MCP/传输层超时与 `cancel`。要防「一次推导挂死子进程」，只能靠自己在外层做超时与进程重启（子进程隔离本身已由架构保证）。

---

## F. 注塑件相关能力（关键）

### F.1 拔模角（draft）

【事实】**有。命令名 `solid.draft`（SOLID › MODIFY，UI 标签 "Draft"）。**

命令签名（实测 `describe_command`）：
`faces: [[x,y,z] 点，或 model.faces 的面名]; angle: expr; neutral: XY|XZ|YZ|平面名|{origin, normal}; pull?: [x,y,z]（默认 = neutral 平面法向）; body?`

内部特征结构：`FeatureKind::Draft { faces: Vec<FacePick>, angle, neutral, pull: Dir }`。
来源：https://github.com/tangency-labs/solidcraft/blob/main/crates/engine/src/cmd/features.rs（`fn draft`）+ https://github.com/tangency-labs/solidcraft/blob/main/docs/features.md

支持程度（官方口径，「Known limitations」附近的正面表述）：

> 「**draft on convex planar bodies and on walls (planes, cylinders → cones) between caps**」

来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/roadmap-detail.md

即：凸的平面体、以及「两帽之间的壁」（平面壁、圆柱壁→锥面）可拔模。**按面选取**（`faces` 一次可给多个面点/名字）。**双向/分型侧**没有单独参数，靠 `neutral` + `pull` 组合实现：`pull` 决定拔模方向，`neutral` 决定零位移平面；要上下两半各自外扩，需要两条 `solid.draft`（一次 `pull` 向上、一次向下）。

【事实】实测：
`solid.draft {faces:[[40,0,10]], angle:"2 deg", neutral:{origin:[0,0,0], normal:[0,0,1]}}` → 成功，`ms: 27.4`，体积由 11968.51 变为 11922.7（面积 20283.52 → 20228.38，质心 x 偏移 −1.44）。
一次给 4 个侧壁：`faces:[[40,0,10],[-40,0,10],[0,30,10],[0,-30,10]], angle:"1.5 deg"` → 成功，`ms: 33.8`。
反向 `pull:[0,0,-1]` → 成功，`ms: 25.2`。
注意：`neutral` 不接受 `{"plane":"XY"}` 这种写法，必须是 `XY` 字符串或 `{origin, normal}`；实测报错 `` `neutral` needs x_dir and y_dir, or normal ``。

【事实】另有两处 draft 相关：
- `inspect.draft`（Draft Analysis，SKETCH › INSPECT）：参数 `pull?`（默认 +Z）、`angle?`（阈值，0–90 度，默认 1）、`clear?`。**视图着色分析**。
  来源：https://github.com/tangency-labs/solidcraft/blob/main/crates/engine/src/cmd/surface_analysis.rs
- `plastic.boss` 有 `draft?` 参数（角度），`plastic.rest` 也有 `draft?`。

⚠️ **缺失（对 DFM 是硬缺口）**：`inspect.draft` **只返回视图状态**，不返回每面拔模角。实测回复全文只有：
`{"analysis": {"angle": 1.0, "pull": [0,0,1.0], "type": "draft"}}`。
`inspect.analysis` 查询当前激活的分析也只给命令 ID。**没有任何命令能给出「哪些面低于最小拔模角」的机器可读列表。**
要自己算，只能 `body_topology` 取每个面的 `normal`（实测返回 `normal` 字段）＋ 自己算 `asin(n·pull)`，再把面分类。文档给出的替代路径不存在。
来源：实测 + `crates/engine/src/schema/surface_analysis.rs`（`DraftParams` 只有 pull/angle/clear，`AnalysisResult` 只有 `active`/`analysis`）

### F.2 抽壳 / 中空（shell）

【事实】**有。`solid.shell`。**

参数：`faces`（要移除的面，成为开口；点或面名）、`body`（不给 faces 则为闭合中空体）、`thickness`、`direction: inside|outside|both`（默认语义见下）、`tangent_chain`（也移除与所选面相切延续的面，如顶部圆角，默认 true）。
语义（命令指南原文）：`Inside` 保持外形、往里长壁；`Outside` 保持内腔、往外长壁；`Both` 跨原面平分。
指南还明确建议：**先 shell 再给开口边缘倒圆**，否则 shell 可能因圆角撞开口而失败。
来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/book/command-guides/solid.shell.md

【事实】实测：`solid.shell {faces:[[40,30,20]], thickness:"Wall"}` 在 80×60×20 箱上 → 体积 11968.512 mm³（解析值一致），`ms: 30.5`。
【事实】已知限制（官方）：shell 壁厚超过实际壁厚或台阶时 → 「not supported」，会给出明确消息并计入 not-supported。
来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/robustness.md

### F.3 筋（rib）、boss/螺柱、卡扣（snap-fit）

【事实】**四类注塑专用特征都是引擎一等命令，不是通用特征的拼装。**

| 命令 | UI 标签 | 关键参数（实测 `describe_command`） |
|---|---|---|
| `solid.rib` | Rib | `sketch, curves: [开放曲线 id, 按顺序]; thickness; depth?（默认到下一面）; flip?; direction?: in_plane\|normal; extend?` |
| `solid.web` | Web（筋网格） | `sketch, curves: [开放曲线 id]（每条一道壁）; thickness; depth?; flip?; direction?: in_plane\|normal; extend?` |
| `plastic.boss` | Boss | `position: [x,y,z] 在面上; direction?（默认面外法向）; diameter, height; hole_diameter?, hole_depth?（默认通到面）; draft?（角度）; fillet?（根部圆角）; ribs?（数量）, rib_thickness?, rib_length?（离壁伸出）, rib_offset?（低于顶面）; body?` |
| `plastic.snap_fit` | Snap Fit | `position; direction?; hook: [x,y,z]（卡钩方向）; length, thickness, width, catch_depth, catch_length; base_height?; new_body?: bool; body?` |
| `plastic.lip` | Lip / Groove | `face: [x,y,z] 在边缘面上; width, height; type?: lip\|groove; side?: inside\|outside` |
| `plastic.rest` | Rest | `position; direction?; along?; width; length?; height; draft?; thickness?; body?` |
| `plastic.manage_rules` / `plastic.assign_rule` / `plastic.rules` | Plastic Rules | `name/from/material; thickness, nominal_radius, clearance, knife_edge, reveal_height, thickness_variation, draft, max_thickness, min_thickness, min_draft; active?` / `bodies, rule` |

来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/ribbon-layout.md（MODEL › CREATE 面板列出 `solid.rib`、`solid.web`、`plastic.boss`、`plastic.lip`、`plastic.snap_fit`、`plastic.rest`）、https://github.com/tangency-labs/solidcraft/blob/main/docs/book/src/guide/plastic.md、https://github.com/tangency-labs/solidcraft/blob/main/docs/book/command-guides/solid.rib.md

【事实】实测：`solid.rib`（在箱体侧面草图里画一条开放线，`direction` 默认 in_plane）→ 体积由 96000 增至 96012.3 mm³（`ms` 未单独记录，整体 <0.6 s）。
`plastic.boss {position:[-20,-15,1.2], direction:[0,0,1], diameter:"6 mm", height:"8 mm", hole_diameter:"2.5 mm", draft:"1.5 deg", fillet:"0.5 mm", ribs:4, rib_thickness:"1 mm", rib_length:"4 mm"}` → 成功，`ms: 173.3`。
注：`plastic.boss` 的 `position` 必须落在**平面**上，否则报 `no planar face there (give 'direction')`。

【事实】官方示例件直接就是注塑盒：`examples/acceptance/sensor_enclosure.json` 描述为「a case (rounded, shelled, a USB cut-out on the front wall, 4 PCB standoffs and 4 lid bosses patterned from one each, **a snap fit**) and a lid (a lip made from offsets of the case's inner rim, 4 screw holes patterned from one)」，全部尺寸由 `board_w, board_d, gap, wall, height, standoff_h, hole_inset, usb_offset, lid_h` 驱动。内置样例「Plastic Enclosure」在启动页可见。
来源：仓库 `examples/acceptance/sensor_enclosure.json` 的 `description` 字段

### F.4 圆角 / 倒角（fillet / chamfer）与鲁棒性

【事实】**有，且是这套系统里投入最大的特征之一。**

- `solid.fillet`：`edges`（点或 `{body,index}`）、`radius`、`tangent_chain?`（默认 true：连同相切链一起倒圆）、`body?`、`type?: constant | curvature(别名 g2) | chord | two_distance | variable | …`。`variable` 支持两端不同半径；`chord` 以弦宽给半径；`two_distance` 以两面 setback 给一个相切二次曲线。
- `solid.chamfer`、`solid.vertex_chamfer`（顶点倒角）另设。
来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/features.md、实测 `describe_command solid.fillet`

【事实】鲁棒性的**官方口径是「诚实拒绝 + 命名可行的最大值」**：

- 实测：`solid.fillet {edges:[[40,0,0]], radius:50}` → exit 1，stderr：
  `not supported yet: the round of radius 50 mm on the edge at (40.000, 0.000, 0.000) would cut through the material behind it into the hollow at (38.800, 0.000, 1.200) and open the part; **the largest radius that fits is 4.097056 mm**`
- 拒绝后还附上成因与出路，例如 `(tangent propagation blended the picked edges' tangent chain with them; with it off, tangent_chain: false, only the picked edges are blended)`。
- 正面支持面很大（可变半径、逐边半径、相邻不同半径圆角、三个圆角相遇的球面角补、等距倒角遇斜面、G2 quintic 混合等）。
- 明确 still-unsupported：**两个曲面之间的 fillet/chamfer**、**终止在非平面上的 fillet**；G2 只支持「平面面之间的直边，两端各一个平面端面」，曲面/多面端/角接仍不支持。
来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/roadmap-detail.md（Known limitations 与 M3 条目）、https://github.com/tangency-labs/solidcraft/blob/main/docs/robustness.md

【事实】鲁棒性量化（`docs/robustness.md`，1000 seed，随机但贴近真实的建模序列，每步校验「体是否 sound、体积方向是否正确」，并把「not supported」单独计数）：clean **53.8 %**、failed **27.1 %**、invalid body **0.9 %**、volume the wrong way **0.2 %**、over 90 s **18.0 %**；布尔恒等式 V(A∪B)+V(A∩B)=V(A)+V(B) 在 **80.8 %** 的样本上成立（1.2 % 布尔直接失败，18 % 超时未跑）。
参考件层面：76 个公开参考件中 75 个体积/面积/质心/包围盒与解析值或 FreeCAD 一致。
来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/robustness.md、https://github.com/tangency-labs/solidcraft/blob/main/docs/capabilities.md

【推测】「clean 53.8 %」是**随机组合操作序列**下的数字，不是「单个正常零件失败率 46 %」。对「模板 + 参数」这种受控路径，实际失败率取决于模板本身是否已验证过——这也是为什么 `inspect.parameter_sweep` / `inspect.parameter_variants` 存在。

### F.5 分型线 / 分型面 / undercut 检测

⚠️ **缺失（分型线/分型面：完全不存在）**

【未找到确证】对 `docs/`、`crates/`、`assets/locales/` 全量搜索 `parting line`、`parting surface`、`split line`（作为模具语义）、`mold`/`mould` 特征：**没有任何分型线/分型面命令**。命中的 `mould` 全部出现在渲染材质目录（`docs/render-materials/`，如 "mould texture"、"parting mark" 是贴图外观名）与 `splitface.rs`（一般的面分割，不是模具分型）。命令目录 1078 项中也没有 `parting*` / `split_line` / `design.check` / `dfm` 这类前缀。

来源：实测 `solidcraft-cli commands` 全量 ID 检索；`rg -i "parting|split line|mould"` 全仓检索结果

【事实】**undercut 只有「加工可达性」语义，没有「模具抽出方向」语义。**

`inspect.machinability` 的问题类型枚举包含 `undercut`，定义为「**a face is an undercut when no setup reaches it**（facing the cutter, and for planes and cylinders not shaded）」，`summary.machinable_in_setups`（"no undercut"）、`summary.undercuts` 计数。
参数：`body?/bodies?`、`machine?: 3axis|3plus2|5axis`、`setups?: [[dx,dy,dz]]（1…64 个刀具来向）`、`min_internal_radius_mm?`、`max_ld_ratio?`、`min_wall_mm?`、`tool_diameters_mm?`。
问题类型：`sharp_internal_corner | small_internal_radius | high_ld_ratio | undercut | thin_wall | narrow_gap | no_matching_tool`，每条含 `severity: error|warning`、`body`、`face?`、`edge?`、`location`、`measured_mm?`、`message`。
注意其自述局限：球面/环面/样条面或面数极多时 `shadows_checked: false`，此时「沿某个 setup 的每个内角都会被报出来」；「Rounds kept as blend definitions (curved-edge rounds) are not seen」。
来源：https://github.com/tangency-labs/solidcraft/blob/main/crates/engine/src/cmd/machinability.rs（命令的 `params` 文档）

【事实】实测（60×40×20 箱 + 一个侧向开口腔）：`inspect.machinability {setups:[[1,0,0],[-1,0,0],[0,1,0],[0,-1,0],[0,0,1],[0,0,-1]], min_internal_radius_mm:0.1}` → `summary: {"errors":18,"undercuts":6,"sharp_internal_corners":12,"machinable_in_setups":false}`，逐条 `"face 6 is reached from none of the 6 setups"`。

【推测】所以「用两个相反 pull 方向当模具开模方向、跑 machinability 看过不了的面」在数学上等价于「两个半模的可达性」，可以作为 undercut 的近似代理；但它**不区分内外表面归属哪个半模，不产生分型线，不考虑滑块/斜顶**，且对圆角/自由曲面不可靠。这是**明确的功能缺口**，不是配置问题。

### F.6 DFM 检查能力（壁厚、最小半径等）

【事实】**有零件级几何分析命令，但没有「DFM 规则引擎」。**

| 能力 | 命令 | 实测/文档行为 |
|---|---|---|
| 壁厚分析 | `inspect.thickness`（**0.56.0 新增**） | `min?`（默认 1 mm）、`max?`；逐 body 给 `measured`（测点数）、`below_min`、`above_max?`、`thinnest {face, point, thickness}`、`thickest`、`unmeasured`；全局 `thinnest`。实测 1 mm 壁 + `min:2 mm` → `below_min: 8`、`thinnest.thickness: 1.0`；`min:0.5 mm` → `below_min: 0`。另可在视口着色（红=薄/蓝=厚） |
| 最小半径 | `inspect.minimum_radius` | 逐面/边返回 `min_radius` 与位置。实测 R3 圆角面 → `min_radius: 2.999999999999984`，`at` 给出点坐标 |
| 拔模角 | `inspect.draft` | ⚠️ **仅视图着色，无数值报告**（见 F.1） |
| 悬垂（3D 打印） | `inspect.overhang` / `inspect.overhang.report` | 后者是**唯一带数值报告**的这类分析：逐面给 `area_mm2`、`steepest_angle_deg`、`steepest_point_mm`、`lowest_point_mm`，加 `total_area_mm2`、`face_count`、`complete`、`unchecked` |
| 加工性 | `inspect.machinability` | 见 F.5（内角半径、L/D、undercut、薄壁、窄槽、刀具匹配） |
| 曲率 | `inspect.curvature_map` / `inspect.curvature_comb` | 视图着色 / 曲线梳 |
| 可达性 | `inspect.accessibility` | 视图着色（刀具来向） |
| 中面 | `surface.midsurface` / `surface.midsurface_analyze` | `max_thickness`/`min_thickness`/`min_aspect`，用于 CAE 抽中面 |
| 干涉/间隙 | `inspect.interference` / `inspect.clearance` | 装配级 |

来源：实测 + https://github.com/tangency-labs/solidcraft/blob/main/docs/features.md + https://github.com/tangency-labs/solidcraft/blob/main/crates/engine/src/cmd/surface_analysis.rs + https://github.com/tangency-labs/solidcraft/blob/main/crates/engine/src/schema/surface_analysis.rs

⚠️ **两个必须注意的缺口**：

1. **`plastic.*` 的「Plastic Rules」里 `min_thickness` / `max_thickness` / `min_draft` / `thickness_variation` / `knife_edge` / `reveal_height` / `nominal_radius` 看起来像 DFM 校验，实际只用于「给特征提供默认值」，不产生任何违规报告。**
   证据：`plastic_values()` 只是把这些表达式求值成数值；`eval_more.rs` 里塑料特征的求值只读取了 `r.draft`（`plastic.rest`、另一处）和 `r.clearance`（`lip` 的 groove 间隙），**`min_draft` / `min_thickness` / `max_thickness` 在求值路径上未被引用**（全仓 `rg` 除 `plastic.rs` 的定义与序列化测试外无消费点）。
   来源：https://github.com/tangency-labs/solidcraft/blob/main/crates/doc/src/eval_more.rs（`plastic_eval`）、https://github.com/tangency-labs/solidcraft/blob/main/crates/doc/src/plastic.rs
   【推测】官方意图是「规则即默认值」（命令文档原文："plastic features on these bodies take its draft and clearance as defaults"），不是「规则即校验」。所以**不能用 Plastic Rules 当 DFM 闸门**。
2. `inspect.thickness` 的 `min_wall` 类判定在 `inspect.machinability` 里**只判「相对的平行平面壁」**（原文："only opposite parallel planar faces are judged"），曲面壁与筋根不被判。

### F.7 `solidcraft-part-generators` 的现成零件族与参数 schema

【事实】**仓库存在，但「尚无任何零件族」。** README 原文：

> 「**No generators yet.** This repository holds the shared runtime, schemas, tools and CI. Generators are added one at a time, one pull request each…」

实测 `index/catalog.json`：`{"schema": 1, "generators": []}`；`vendors/` 不存在；`packages/` 只有 `.gitkeep`；`docs/grammar.md` 全文 4 行（「Each generator adds its own section here… **No generators yet.**」）。仓库仅 1 个合并 PR。
来源：https://github.com/tangency-labs/solidcraft-part-generators （实测 clone 后核对 `git log`）

【事实】**但它交付的 schema 与 runtime 结构非常值得直接借鉴**：generator 是「目录」，含 `generator.toml`、`src/`、`data/`、`sources.toml`、`codes.txt`、`review.toml`、`checks/<SolidCraft 版本>/`、`parametric/`；`schema/generator.schema.json`（JSON Schema 2020-12）要求 `id`（三段点分小写）、`name`、`version`（语义化）、`kind: "generator"`、`min_host_version`、`preview_code`、`entry{build,check,shots}`、`declares{labels,keywords,vendor,matches[]}`、`inputs`、`guarantee`；其中 `declares.matches[]` 用 `{id, generator, pattern, flags, confidence: exact|prefix|possible, params, examples[], negative_examples[]}` 描述「订货码 → 生成器」的正/负例匹配。
来源：仓库内 `schema/generator.schema.json`、`README.md`（Layout 段）

【事实】**更有价值的是上游 0.56.0 已经落地的 `generator.*` 命令与 `solidcraft-generator/2` 规格**（这才是「部件族模板」的官方形态）：

- 一个 generator 是**目录**：`generator.toml` + `模型.sc`（普通参数化设计，用户参数即 generator 参数，**配置表一行对应一个目录型号**，规则表持有 `parameter_range` 与条件抑制）+ 可选 `generator.rhai` + 可选 `tables/*.csv`。
- `generator.toml` 片段（官方示例）：

```toml
format = "solidcraft-generator/2"
id = "mgn-rail"
model = "mgn-rail.sc"
row_from = ["block", "size"]

[parameters]
size   = { type = "choice", values = ["7","9","12","15"] }
length = { type = "int", min = 40, max = 2000, step = 1, unit = "mm" }
blocks = { type = "int", min = 1, max = 4, default = 1 }
block  = { type = "map", codes = { C = "standard", H = "heavy" } }
id     = { type = "text", min = 1, max = 8, escape = "[A-Za-z0-9/]" }

[[template]]
pattern = "MGN{size}{block}[E:long]{blocks}R{length}"
```

- 硬限制：`generator.toml` ≤256 KiB、脚本 ≤32 KiB、单表 ≤256 KiB / ≤5000 行 / ≤32 表 / ≤32 模板 / ≤512 示例；不许 `..`/绝对路径/外链；无网络、无外部程序。
- 命令：`generator.list`、`generator.parse`、`generator.code`、`generator.template`、`generator.insert`、`generator.check`（后者跑声明的 `[[example]]`，每个 code 在 scratch 设计里 parse→print-back→insert→measure 对照声明值）。
- **插入后仍保持参数化**（「Inserted parts stay parametric」），并支持 link 侧覆盖参数（`component.insert_design` 的 `parameters` 映射、`component.set_link_parameters`）。

来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/formats/generator.md （`docs/formats/generator.md`，标为 "version 2"）、实测 `describe_command generator.*`

【推测】对 ADR-0003「参数化模板」的直接参考价值：**「模板 = 参数化 .sc + 配置表 + 字段模板/规则」这套三层结构，比「模板 = 命令脚本模板字符串」更接近你们的意图记录模型**——意图记录里的「模板引用 + 参数值」几乎可以 1:1 映射到 `generator.parse` 的 `parameters` + `config.row`。

---

## G. 版本锁定的实际操作

### G.1 安装并锁定精确版本

【事实】**pip 支持精确锁定：`pip install solidcraft==0.56.0`。** 实测在 venv 内安装成功，`import solidcraft; solidcraft.__version__ == "0.56.0"`。要求 Python ≥3.10；wheel 为 `py3-none-any`（588 KB，纯 Python，**不含二进制**）。
来源：https://pypi.org/pypi/solidcraft/json （实测查询：`version 0.56.0`、`requires_python >=3.10`、共 8 个版本 `0.51.2 … 0.56.0`）

【事实】**CLI 二进制的分发方式与解析顺序**（这是锁定策略的关键，容易踩坑）：

1. `$SOLIDCRAFT_CLI`（显式路径，优先级最高）；
2. 包里自带的 `bin/solidcraft-cli`（本 wheel 没有）；
3. **为本版本下载过的缓存**：`~/Library/Caches/solidcraft/cli/<version>/solidcraft-cli`（Linux: `$XDG_CACHE_HOME/solidcraft/cli/<version>/`；Windows: `%LOCALAPPDATA%\solidcraft\cli\<version>\`）；
4. **`PATH` 上的 `solidcraft-cli`，只要「同 minor 或更新」就接受**；
5. 否则从 **该精确版本** 的 GitHub release 下载 `solidcraft-cli-<version>-<platform>.<ext>`，用该 release 的 `SHA256SUMS.txt` 校验（不匹配就删除并拒绝运行），缓存到上述目录。

来源：`solidcraft 0.56.0` wheel 内 `solidcraft/_mcp.py`（`locate_cli`、`path_cli_ok`）与 `solidcraft/_download.py`（`asset_names`、`download`、`install_archive`）

【事实】二进制分发渠道（release assets，实测列出 v0.56.0 共 40+ 个）：

- CLI 单包：`solidcraft-cli-0.56.0-macos-universal.zip`（237.7 MB）、`solidcraft-cli-0.56.0-linux-{x86_64,aarch64}.tar.gz`、`solidcraft-cli-0.56.0-windows-{x64,x86,arm64}.zip`、`solidcraft-cli-0.56.0-freebsd-x86_64.tar.gz`。
- 桌面全包：`.dmg`、`.msi`、`-portable.zip`、`.AppImage`、`.deb`、`.rpm`、`.flatpak`、`.snap`、`.pkg.tar.zst`。
- 静态站点：`solidcraft-web-0.56.0.zip`。Python wheel 亦作为 release asset 附上。
- `SHA256SUMS.txt`（5854 B）。

来源：https://github.com/tangency-labs/solidcraft/releases/tag/v0.56.0 （实测 `gh api .../releases/tags/v0.56.0`）

【事实】**推荐锁定做法（基于上述解析顺序的事实推导）**：

- Python 侧：`solidcraft==0.56.0`（精确 pin）。
- **必须显式覆盖 CLI 路径**：设 `SOLIDCRAFT_CLI=/<绝对路径>/solidcraft-cli`，或至少 `SOLIDCRAFT_NO_DOWNLOAD=1` + 预置 `bin/`。
- 原因（事实）：`PATH` 回退规则是「同 minor **或更新**」都接受，所以一旦宿主机上装了 0.57.x，pin 了 Python 包也会用上 0.57 的引擎 —— **Python pin 不锁引擎**。
- 二进制可离线固化：`_download.install_archive()` 逻辑支持把官方 zip 解出的 CLI 放进版本缓存目录，之后不再联网（`SOLIDCRAFT_DOWNLOAD_URL` 也支持镜像/`file://`）。
- 版本一致性自检：`Client` 会在 `server_version != VERSION` 时向 stderr 打印警告「a command that changed may refuse its arguments」——可用作启动期断言。

⚠️ 另请注意：本次实测的 release 二进制是 **584 MB 单文件**（macOS universal），一次性拉取 238 MB/32 s。若要在 CI 里反复起容器，应把这层缓存烘进镜像，而不是每次下载。

### G.2 有没有官方「这个版本之后 API 会变」的路线图

【事实】**没有针对某个具体版本的「此后 API 冻结/变更」承诺，但有明确的 0.x 版本语义与「跨 release 不锁定」的官方声明。**

- `docs/mcp.md`：「A negotiated MCP revision **does not pin SolidCraft's command schemas or CAD results across releases**.」「For production integrations, record the server version, **pin the SolidCraft release used for your jobs**, and test your command inputs and result handling before upgrading.」
  来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/mcp.md
- `docs/releasing.md`（版本号规则）：「Minor: new compatible capabilities. **While on `0.x`, also use a minor bump for breaking changes** and explain the break and any migration in the notes.」「Major: incompatible public behavior or file-format/API changes **after `1.0`**.」
  来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/releasing.md
- `ROADMAP.md`：「Features are not tied to a release or a date. Work lands in the daily releases as it is finished.」「Releases ship daily…」「Design files carry a format number. A new version opens designs from older versions, but **an older version refuses a design saved by a newer one**… Keep a copy of an important design before you move to a new version.」
  来源：https://github.com/tangency-labs/solidcraft/blob/main/ROADMAP.md
- `docs/capabilities.md` 顶部自评：「**Status: early but usable for simple parts.**」

【未找到确证】没有找到「1.0 路线图」「API 稳定化计划」「某版本起冻结命令 schema」的文档。`ROADMAP.md` 的 "In progress now / Next" 只列功能里程碑（渲染、图纸、钣金、实体、装配、导入导出、AI/MCP、界面、曲面、CAM），不含兼容性承诺。

### G.3 changelog / release notes 与破坏性变更的频率

【事实】**有完整 release notes（每次发布一份，含 Highlights + 分类 PR 列表），共 122 个 release（+ nightly 预发布）。**

实测 `gh release list` 最近 8 条（2026-11-30 → 2026-12-05）：`v0.53.0`、`v0.54.0(-rc)`、`v0.54.1`、`v0.54.0-nightly…`、`v0.55.0`、`v0.55.0-nightly…`、`v0.56.0`，另有 `v0.56.0` 之上的 nightly 在跑。**即：稳定版约每 1–2 天一个 patch/minor，nightly 每天。**

【事实】**设计文件格式号几乎每个 minor 都变**（每份 release notes 都写「designs saved in X use design format N」）：

| 版本 | design format | drawing format |
|---|---|---|
| v0.45.0 | 63 | 2 |
| v0.50.0 | 69 | 8 |
| v0.53.0 | 76 | 13 |
| v0.54.0 | 77 | 14 |
| v0.55.0 | 78 | 15 |
| v0.56.0 | **79** | 16 |

来源：各版本 release notes（实测 `gh api .../releases/tags/<tag>`）

【事实】跨版本的**命令面漂移已实测到**：同日 release 的 web 构建为 0.55.0，其中 `inspect.thickness` 不存在（0.56.0 才加入，PR #25396）；命令总数 0.55 web = 1062 vs 0.56 CLI = 1078。
来源：实测（浏览器内 `solidcraft.execute('inspect.thickness')` → `unknown command`）+ https://github.com/tangency-labs/solidcraft/releases/tag/v0.56.0 （"New tools … Thickness Analysis (#25362) by @kakuteki in #25396"）

【事实】破坏性变更在 0.x 下按 **minor** 走，并在 notes 里说明；patch 只放兼容修复。**这意味着：`0.56.1` 与 `0.56.0` 之间理论上命令面不变，`0.57.0` 则可能变。**

来源：https://github.com/tangency-labs/solidcraft/blob/main/docs/releasing.md

---

## 结论摘要（仅事实，不含建议）

**关键 5 条（含注塑件缺口）：**

1. **重算是增量的，但「早期参数 = 重算全链」；成本可读不可猜。** 官方口径是「重算被改特征及其后所有起始模型变化的特征」，`parameters.change`/`set_parameter` 回复直接给 `recomputed`/`restored` 计数，并有 64 MiB / 4096 条的评估缓存。实测 21 特征注塑盒改壁厚：`recomputed: 20`，进程总耗时 0.36 s；同一设计冷重建 388 ms vs 热缓存 3.8 ms（约 100×）。官方历史基准数字（8.85 s）与 0.56 实测差一个数量级，不可混用。

2. **`dry_run` 是「真建模 + 无条件回滚」，因此天然支持假设性重算；`expect` 只认三个量。** `batch {dry_run:true, report:true}` 能返回体积/质量/面积/质心/包围盒的 before/after/delta，且实测证明设计未被改动；`expect` 仅支持 `volume_mm3` / `bodies` / `bbox`（+`tol`），**断言质量会直接被拒**（`unknown key mass_g`）。写盘类命令与 `rollback:false` 在 dry run 中被拒。

3. **⚠️ 注塑件缺口一：拔模「能做」但「测不出」。** `solid.draft` 存在且可用（按面、`neutral` + `pull`，实测 1 面/4 面/反向 pull 均成功，支持凸平面体与两帽之间的壁/圆柱→锥面）；但 `inspect.draft` **只是视图着色**，回复里只有 `{angle, pull, type}`，**没有任何命令返回逐面拔模角的数值列表**。要判定「哪些面低于 1°」必须自己取 `body_topology` 的 `normal` 算。**分型线/分型面完全不存在（未找到确证，全仓检索无 `parting*`）**；`undercut` 只在 `inspect.machinability` 里以「刀具可达性」语义出现，不区分两个半模、不考虑滑块。

4. **⚠️ 注塑件缺口二：Plastic Rules 不是 DFM 闸门。** `plastic.manage_rules` 的 `min_thickness` / `max_thickness` / `min_draft` / `thickness_variation` 等字段只被求值成数值、用于给特征提供默认值（代码里塑料特征求值只读取 `draft` 与 `clearance`），**不产生任何违规报告**。真正可用的数值化 DFM 只有三件：`inspect.thickness`（0.56 新增，给 `below_min` 计数与最薄点）、`inspect.minimum_radius`（实测 R3 圆角报 3.0 mm）、`inspect.machinability`（内角半径/L-D/薄壁/窄槽/刀具匹配）。筋、boss、卡扣、唇槽这些**特征本身齐全**（`solid.rib`/`solid.web`/`plastic.boss`/`plastic.snap_fit`/`plastic.lip`/`plastic.rest`），shell 与 fillet 也齐全，短板在**分析侧而非建模侧**。

5. **单进程单设计是硬约束；进程启动开销可忽略，但 Python pin 不锁引擎。** headless 会话严格「holds one design」（`new_tab` 直接报错）；多方案对比必须走 `inspect.parameter_variants`（≤12 变体，返回 volume/mass 与回归诊断，实测 19–23 ms/变体）、`inspect.parameter_sweep`、`check_parameters`（checkpoint + 单次重建 + 恢复）或 `config.activate`，而不是两个活文档。启动实测：`initialize` ≈7 ms、9 次工具调用整进程 ≈35 ms、headless 快照渲染 ≈220 ms；`--http` 共享同一设计会话、严格 FIFO 串行、Bearer + 仅环回（401/403 已验证）。**版本锁定必须用 `SOLIDCRAFT_CLI` 指定二进制**：包内 `locate_cli` 会接受 `PATH` 上「同 minor 或更新」的 CLI，因此 `pip install solidcraft==0.56.0` 单独并不保证引擎是 0.56.0。

**其余需要留意的量级事实**：命令面实测 **1078**（非 642；776 个 enabled），0.55 web 构建为 1062 —— 命令集随 minor 漂移已被实测到；错误为**字符串**（无错误码，仅 `invalid parameters for …` / `not supported yet: …` / `unknown command …` 等前缀约定，`structuredContent.result` 仍是字符串）；`batch` 的原子性不含 `parameters.change` 导致的既有特征失败（实测会留下脏设计并 isError）；`measure` 不返回惯性矩（在 `assembly.mass_properties`）；无任何建模内存/CPU 预算（1000-seed 模糊测试中 18 % 超 90 s，官方承认大 pattern 的布尔很慢）；`solidcraft-part-generators` **目前 0 个零件族**，但上游 0.56 的 `generator.*` 命令与 `solidcraft-generator/2` 目录格式（`generator.toml` 的 `[parameters]` 类型 + `[[template]]` 模式 + 配置表行 = 型号）是现成的部件族模板规范。
