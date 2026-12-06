# solidcraft 的 `.sc` 语法与「手写汽车注塑件几何」成本调研

调研时间:2026-12-06。对象:`tangency-labs/solidcraft` @ `v0.56.0`(tag `v0.56.0`,`9082bdf`)。

方法:克隆仓库 + 逐字抓取 `v0.56.0` 的 docs 与源码原文(`raw.githubusercontent.com/.../v0.56.0/...`),对全部 `examples/acceptance/` 与仓库内 `.sc` 样本做结构化统计。**本文所有语法片段均为原文摘录,未自行编造。**

标注约定:**【事实】** = 原文/统计可直接证实;**【推测】** = 由事实推断;**【未找到确证】** = 检索后无来源。

---

## 0. 最重要的前置结论(推翻任务前提)

**【事实】仓库中不存在 `.sc` 语言。`.sc` 是设计文件格式,不是文本 DSL。**

> "`.sc` (versioned container or JSON design; `.solidcraft` files from earlier releases still open)"
> —— `docs/book/src/guide/files.md:14`

> "A `.sc` design, a `.scdwg` drawing or a `.scdwgt` drawing template is a container (a ZIP file)"
> —— `docs/book/src/guide/files.md:655`

> "Packages have `container.json` with `{"format":"solidcraft-container/1"}` and `document.json` with the versioned parametric document"
> —— `docs/design-container.md:9`

三种形态,同一份文档模型:

| 形态 | 实质 | 来源 |
|---|---|---|
| `.sc`(默认) | ZIP 容器,内含 `container.json` + `document.json` + `blobs/*` | `docs/book/src/guide/files.md:340,655` |
| `.json` | 同内容的自包含纯 JSON | `docs/book/src/guide/files.md:340` |
| `.scprt` / `.scasm` | **与 `.sc` 逐字节相同**,只是改名 | `docs/book/src/guide/files.md:431` |

仓库内所有 `.sc` 样本 `file` 命令均返回 `JSON data`(如 `crates/engine/src/tests/fixtures/battery-tpu-case-v2.sc`)。

**因此「手写 `.sc` 几何」的真实动作是:手写/生成 JSON 命令序列与特征记录,而不是写一种声明式设计语言。**【事实】

**【事实】仓库内不存在 `solidcraft-generator/2` 之外、与 `.sc` 并列的「设计语言」规范。** 全仓库检索 `DSL`、`domain-specific`、`declarative`、`design language` 在 docs 正文中零命中。

---

## A. `.sc` 的语言形态

### A1. 声明式 DSL 还是命令式脚本?

**【事实】两者都不是:它是「命令序列 + 特征历史」的数据结构。**

官方对「一切操作都是命令」的表述:

> "Everything you click is a **command** with named parameters, and the toolbar, scripts, the CLI and AI agents all run the same commands."
> —— `docs/book/src/guide/design-approach.md:95`

> "Every user-visible action is a **command**: a `CommandSpec` registered in `crates/engine/src/cmd/`, with a dotted, lower-case id (`solid.extrude`, `sketch.create`, `timeline.rollback`)."
> —— `docs/book/src/dev/commands.md:3-4`

命令总数:**【事实】1,002 行命令(其中 45 行标注 `*(planned ...)*`,即 957 个已交付)**,统计自 `docs/features.md` 的生成命令表(该文件由 `cargo xtask features` 从命令注册表生成,见 `features.md:3`)。分组:`sketch.*` 160、`drawing.*` 139、`render.*` 65、`view.*` 59、`solid.*` 42、`form.*` 36、`component.*` 34。

交叉核对:**【事实】** `crates/engine/src/cmd/*.rs` 中 `CommandSpec::new("...")` 的唯一 ID 为 **899 个**(其中 `solid.*` 44、`sketch.*` 156)。两个数字口径不同(前者含 UI/插件侧命令),此处并列给出,不取其一。

### A2. 语法基本结构:如何定义一个参数化设计?

**【事实】命令脚本形态**(可直接喂 `solidcraft-cli run`):

```json
{"commands": [
  {"command": "sketch.create", "params": {"plane": "XY"}},
  {"command": "sketch.rectangle.two_point", "params": {"p0": [0, 0], "p1": [40, 30]}},
  {"command": "sketch.finish", "params": {}},
  {"command": "solid.extrude", "params": {"distance": 20}},
  {"command": "solid.fillet", "params": {"edges": [[0, 0, 10]], "radius": 3}}
]}
```
—— `docs/book/src/guide/getting-started.md:377-387`

**【事实】保存后的设计文件形态**(特征是持久记录,不是命令):

```json
{
 "format": "solidcraft/21",
 "name": "Battery TPU Case v2",
 "units": "mm",
 "params": [{"name": "batt_w", "expr": "290 mm", "unit": "mm", "comment": "Battery flat top/bottom width", "model": false}],
 "features": [{"id": 1, "type": "sketch", "plane": {...}, "sketch": {"points": [...], "curves": [...], "constraints": [...]}}, ...]
}
```
—— `crates/engine/src/tests/fixtures/battery-tpu-case-v2.sc:1-14`(原文行号),顶层键为 `format, name, units, params, features, next_id, appearances`

字段级证据(pi-case 第 3 个特征):
```json
"name": "Fillet1", "edge_names": ["F2:side:l1|F2:side:l2", ...], "edges": [[47.5, -33.0, 12.0], ...], "radius": "5"
```
—— `tests/action_matrix/designs/pi-case.sc` 对应 JSON `features[2]`

### A3. 参数如何声明与引用?

**【事实】参数是设计的一等字段**,`params[].expr` 存表达式字符串,引用处直接写参数名。

```json
{"command": "parameters.change", "params": {"name": "board_w", "expression": "60 mm", "comment": "PCB length"}}
```
—— `examples/acceptance/sensor_enclosure.json:6-11`

引用(草图尺寸直接写表达式):
```json
{"command": "sketch.dimension", "params": {"entities": ["l1"], "value": "board_w + 2 * (gap + wall)"}}
```
—— `examples/acceptance/sensor_enclosure.json:99-107`

### A4. 是否有 units-aware 表达式?

**【事实】有,且是完整单位系统。运算符与函数齐全。**

> "Expressions are unit-aware: `2 * width + 5 mm`, `angle / 2`, `sqrt(area)`, `1 in + 3 mm`, using `+ - * / ^ %`, parentheses, `sin cos tan asin acos atan atan2 sinh cosh tanh asinh acosh atanh sqrt abs sign min max floor ceil round trunc mod exp ln log log10 pow hypot if lt le gt ge eq ne`"
> —— `docs/book/src/guide/parameters.md:79-82`

单位清单:**lengths** `mm cm m km um µm nm in/inch/" ft/' yd mil`;**angles** `deg/° rad`;**masses** `g kg lb`;**volumes** `ml mm³ cm³ m³ in³ ft³`;**areas** `mm² cm² m² in² ft²` —— `docs/book/src/guide/parameters.md:117-122`

### A5. 是否有变量、循环、条件、函数定义?

**【事实】表达式层有:** 变量(用户参数)、条件(`if(condition, then, else)`)、数学函数(`floor/ceil/min/max/...`,可驱动阵列数量)。见 `parameters.md:79-92`。

**【事实】脚本层没有** 通用 `for`/`while`/自定义函数。命令脚本就是一个平坦的 `{"commands": [...]}` 数组(`getting-started.md:377`)。

**【事实】唯一真正的编程层是 generator 的 Rhai**,且仅限 `resolve(fields)` / `describe(parameters)` 两个可选函数,沙箱禁用文件/网络/时间/进程/`import`/`eval`:

> "`generator.rhai` may define any of these (all optional, plain Rhai): `fn resolve(fields)` ... `fn describe(parameters)`"
> —— `docs/formats/generator.md:150-152`

> "A script cannot change the design: it only returns data."
> —— `docs/formats/generator.md:169`

### A6. 文件扩展名与存放位置约定

**【事实】**

| 扩展名 | 含义 | 来源 |
|---|---|---|
| `.sc` | 统一设计(ZIP 容器或纯 JSON) | `files.md:14` |
| `.scprt` / `.scasm` | 零件 / 装配,与 `.sc` 同构 | `files.md:15,431` |
| `.scdwg` | 图纸 | `files.md:16` |
| `.json` | 自包含纯 JSON 设计(适合 Git diff) | `files.md:340,647` |

**【事实】generator 目录布局**(这是任务描述里那个格式的真实规范):

```
mgn-rail/
  generator.toml      required: metadata, templates, provenance
  mgn-rail.sc         required: the parametric model + its configuration table
  generator.rhai      optional: logic (section 5)
  tables/*.csv        optional: lookup tables read by `table()`
```
—— `docs/formats/generator.md:33-39`

格式标签:`format = "solidcraft-generator/2"`,读取实现为 `pub const FORMAT: &str = "solidcraft-generator/2";`(`crates/engine/src/generator/package.rs:27`)。

硬限制:**【事实】** `generator.toml` ≤ 256 KiB、脚本 ≤ 32 KiB、单表 ≤ 256 KiB、≤ 32 表、≤ 32 模板、≤ 512 示例;禁止 `..` 与绝对路径 —— `docs/formats/generator.md:46-50`。

> "The `.sc` is an ordinary design. Its **user parameters** are the generator's parameters." —— `docs/formats/generator.md:41`

---

## B. 草图与约束

### B1. 草图怎么建、有哪些图元?

**【事实】** `sketch.create` 建草图 → 画图元 → `sketch.finish`。完整片段:

```json
{"command": "sketch.create", "params": {"plane": "XY", "name": "Outline"}},
{"command": "sketch.rectangle.center", "params": {"center": [0, 0], "corner": [40, 30]}},
{"command": "sketch.constraint.coincident", "params": {"a": "p5", "b": "origin"}},
{"command": "sketch.dimension", "params": {"entities": ["l1"], "value": "board_w + 2 * (gap + wall)"}},
{"command": "sketch.dimension", "params": {"entities": ["l2"], "value": "board_d + 2 * (gap + wall)"}},
{"command": "sketch.finish", "params": {}}
```
—— `examples/acceptance/sensor_enclosure.json:72-120`

图元清单(原文):"Lines and polylines (L), rectangles (two-point R, three-point, centre), circles (centre C, two-point, three-point, tangent), arcs (three-point, centre, tangent), polygons, slots, ellipses, fit-point and control-point splines, conics, points and text." —— `docs/book/src/guide/sketching.md:132-134`

修改工具:trim, extend, break, fillet, chamfer, offset, mirror, patterns, move/copy, scale —— 同上 `:137`。

### B2. 约束求解器怎么用?约束写在哪?

**【事实】约束是草图内的对象**,以 `{id, type, ...}` 存进 `sketch.constraints`,并用独立命令添加。

```json
"constraints": [
  {"id": "k1", "type": "horizontal", "l": 0},
  {"id": "k5", "type": "midpoint", "p": 5, "l": 4},
  {"id": "k6", "type": "coincident", "p": 0, "q": 5},
  {"id": "k7", "type": "length", "l": 2, "value": 95.0, "param": "d1"}
]
```
—— `tests/action_matrix/designs/pi-case.sc` 的 `features[0].sketch.constraints`

**【事实】18 个约束命令**:`sketch.constraint.` + `along_axis, coincident, collinear, concentric, curvature, equal, fix, horizontal, horizontal_vertical, midpoint, on_plane, parallel, perpendicular, pierce, polygon, symmetry, tangent, vertical`(统计自 `crates/engine/src/cmd/*.rs` 的 `CommandSpec::new("sketch.constraint.*")`)。

查询求解状态:`sketch.solve` 返回自由度与 profile 数(「under 100 B」—— `skills/solidcraft-modeling/SKILL.md:82`)。

### B3. 有无坑:过约束 / 欠约束 / 失败

**【事实】过约束被拒绝,不写入:**

> "A constraint or dimension that would over-constrain the sketch is refused rather than applied."
> —— `docs/book/src/guide/sketching.md:718-719`

实际报错文本:
> "`that conflicts with the sketch: neither entity can move to satisfy it`"
> —— `skills/solidcraft-modeling/reference.md:47`

**【事实】欠约束**表现为几何显示为蓝色、状态栏显示剩余自由度(`sketching.md:717`)。

**【事实】参数改动导致的迟发冲突**会在视图中标红:
> "A sketch's constraints can still come to conflict through a change elsewhere: a parameter, or an earlier sketch that projected geometry follows."
> —— `docs/book/src/guide/sketching.md:722-729`

**【事实】投影边丢失是硬失败**:
> "The sketch then fails, naming every such link by its source and curves (`DocError::LostProjections`)"
> —— `docs/book/src/dev/naming.md:105-107`

**【事实】槽(slot)的隐性坑**:沿 Y 的槽,最后一个尺寸会被判过约束,必须改为水平标注 —— `skills/solidcraft-modeling/reference.md:41-42`。

---

## C. 特征时间线

### C1. 特征顺序约束:`shell` 之后再 `rib` 会怎样?

**【事实】没有「`shell` 之后再 `rib`」的显式禁止规则;顺序约束是几何性的,由具体特征的先决条件决定。**

官方给出的顺序规则(原文):
- "Round or chamfer the edges around the opening **after** you shell, not before. Shell can fail on a round that runs into the opening." —— `docs/book/command-guides/solid.shell.md:6-7`
- "**Do** shell first and round the rim after." —— `docs/book/command-guides/solid.shell.md:29`
- "fillet the outside edges before you shell, so the shell follows the fillets" —— `skills/solidcraft-modeling/SKILL.md:47-51`

`rib` 自身的前决条件:
> "You need a body and a sketch with an open line (or chain of lines) for the rib's outer edge. The line doesn't have to touch the part, but the rib must have faces to fill to."
> —— `docs/book/command-guides/solid.rib.md:6-7`

**【事实】`rib` 的实际拒绝/失败文本**(源码 `DocError::Invalid`):
- `the rib thickness must be positive` —— `crates/doc/src/eval_more.rs:249`
- `the rib depth must be positive` —— `crates/doc/src/eval_more.rs:254`
- `the rib curves are not connected end to end` —— `crates/doc/src/eval_more.rs:356`
- `the rib curves do not face a body (give a depth)` —— `crates/doc/src/eval_more.rs:500`
- `the rib made no solid` —— `crates/doc/src/eval_more.rs:572`

**【事实】`shell` 的失败文本:**
- `the shell removed everything` —— `crates/doc/src/eval.rs:26132`
- `the shell made walls that can't be used afterwards ({e})` —— `crates/doc/src/eval.rs:26145`

**【事实】`shell` 对曲面体的硬限制:**
> "Bodies with lofted or swept faces are refused (`offset: only bodies with planes, cylinders, cones, spheres and tori`): hollow a loft with a smaller loft and `operation: cut`."
> —— `skills/solidcraft-modeling/reference.md:87`

**【事实】已抽壳体再抽壳 → 该体任何面都不能再被引用/贴草图**(kernel 缺陷,已知限制):
> "Known limitation: after a shell of a body that is already shelled, no face of that body can be marked, as no sketch can be attached to one either; this needs kernel work in solidcore."
> —— `docs/book/src/guide/files.md:221-222`

### C2. 能否重排、抑制、删除特征?

**【事实】能,且全部有命令。** 时间线命令共 26 个:`timeline.copy/paste/compute_all/play/delete/rename/group/ungroup/rename_group/move_to_group/move_many/rollback/roll_to/step_back/step_forward/roll_to_start/roll_to_end/reorder/reorder_many/redefine/dependents/suppress/edit/inspect/add/export_script`(统计自 `crates/engine/src/cmd/edit.rs` 与 `script.rs`)。

`timeline.reorder` 的契约原文:
> "feature: id|name, position: its new index, active?: bool ...; **refused when a feature that worked would fail**, unless allow_errors?: bool (default false): then made, and broken: [{feature, error}] lists the features it broke"
> —— `crates/engine/src/cmd/edit.rs:209`

`timeline.suppress` 的契约原文:
> "feature: id|name | features: [...] ... → ... suppressed, failing?: [{feature, error}] lists features that worked before the change and now fail"
> —— `crates/engine/src/cmd/edit.rs:232-236`

抑制在验收场景中被实测:
```json
{"call": "engine.execute", "params": {"command": "timeline.suppress", "params": {"feature": "SnapFit1", "suppressed": true}}}
→ expect: {"errors": 0, "body_volume": {"body": "Case", "volume": 25340.5}}
```
—— `crates/ui-egui/tests/scenarios/acceptance_sensor_enclosure.json:53-70`(抑制后体积 25401.7 → 25340.5,恢复后回到 25401.7)

**【事实】重排可能「静默破坏后续特征」,设计上默认拒绝**——这是一条关键的成本放大器:重排不是自由操作。

### C3. 参数改动的重算语义

**【事实】从第一个用到该参数的特征开始增量重建:**

> "Features live on the **timeline** and rebuild incrementally from the first one that changed."
> —— `docs/book/src/guide/features.md:6`

> "Change a step or a value and everything after it is computed again."
> —— `docs/book/src/guide/design-approach.md:4-5`

**【事实】重算失败不静默**:`solidcraft-cli run` 在建完后若某特征失败,退出码 1 并列出失败特征,且**不写任何输出文件**:
> "A command that fails stops the script. A feature can also fail later, when a parameter change rebuilds it; `run` then exits with status 1, lists the failing features and writes none of its `--out` and `--save` files"
> —— `docs/book/src/guide/getting-started.md:433-435`

**【事实】有官方的「参数范围巡检」工具** `inspect.parameter_sweep`,可在不改动设计的前提下按参数区间重建并报告失败:
```json
{"command": "inspect.parameter_sweep", "params": {"parameter": "Width", "from": 300, "to": 510, "steps": 21}}
```
—— `docs/book/src/guide/parameters.md:189`

**【事实】但参数化并不彻底:硬编码坐标不会跟随参数。**
> "`--param` on the script itself replays every step with the new value, so a point written as coordinates (the fillet's `[40,25,3]`) no longer lies on its edge and the step fails."
> —— `skills/solidcraft-modeling/reference.md:154`

这一点在官方最重要的注塑件示例里就有体现(见 E1)。

---

## D. 面/边命名与持久化

### D1. 官方声称与实现机制

**【事实】确实有专门的持久命名设计文档** `docs/book/src/dev/naming.md`(183 行),声称:

> "SolidCraft stores **names**, and finds them again every time the timeline evaluates."
> —— `docs/book/src/dev/naming.md:4-6`

命名规则(面):`F<feature>:side:<sketch curve>`、`start`/`top`/`bottom`/`end` 盖面、`+x`…盒体侧面、`F<feature>:blend(<edge>)`(倒角面)、`F<feature>:inner(<face>)`(抽壳内壁)—— `naming.md:32-39`。

边名 = 两侧面名连接,`<face A>|<face B>` —— `naming.md:49-50`。

### D2. 在 `.sc` 里怎么引用一个面或边?

**【事实】三种方式并存,且**默认存的是坐标点**:**

1. **坐标点**(主路径)——命令参数 `edges: [[x,y,z], ...]` / `faces: [[x,y,z]]`
2. **面名**(可选,仅部分命令)—— `faces: ["F1:+z"]`
3. **索引**(profile 选择)—— `profiles: [[index]]`

原文:
> "A command that takes a face as a point can be given a name `model.faces` lists instead (`face.delete`, `solid.shell`, `solid.draft`, `solid.offset_face`, `solid.transform_face`, `solid.split_face`, the `faces` of `solid.replace_face`, the `face` of `sheet.convert`)."
> —— `docs/book/src/dev/naming.md:112-115`

**【事实】但实际存储时两者都写进设计文件**(点 + 名),见 pi-case:
```json
"name": "Shell1", "face_names": ["F2:top"], "faces": [[9.82e-07, -4.16e-06, 23.999999999999943]], "thickness": "wall"
```
—— `tests/action_matrix/designs/pi-case.sc` 的 `features[3]`

解析顺序:先按名找 → 再按合并/拆分回退 → 再按「离参考点最近」→ 最后失败并报「面已不存在」(`naming.md:87-97`)。

### D3. 参数改动后引用是否真的稳定?

**【事实】存在明确的「未验证命名」降级路径**,而且**注塑件相关特征恰好全在这张名单上**:

> "a body made by an operation that does not report history yet (... the doc features that do not compose it yet: **sheet metal, plastic and surface features, emboss, rib**, replace face, the faceted thread cut), or a face whose role is not known exactly (a loft's sides, a coil's or pipe's generated profile, a hole's tool), is named the old way, from geometry, and its names are marked **unverified** (`model.faces` reports `exact: false`)."
> —— `docs/book/src/dev/naming.md:76-81`

**【事实】官方把「静默挂错面」列为最坏失败:**
> "The worst failure is silent: a fillet or a sketch re-attaching to the WRONG face after an upstream edit."
> —— GitHub issue #23(open)"Persistent naming: stress tests for splits, merges, symmetry and tiny features" <https://github.com/tangency-labs/solidcraft/issues/23>

**【事实】边名冲突时按位置编号,且只在几何上确认:**
> "`~k` when several edges run between the same two faces (numbered by where they lie; a reference by such a number is reported when only geometry confirms it)"
> —— `naming.md:49-51`

**【未找到确证】第三方独立复现「跨编辑命名稳定性」的报告。** 检索 GitHub Issues 仅得 3 条 naming 相关(1 open / 2 closed),无外部项目评测。仓库自述的验收场景(`acceptance_lid_lip_after_resize.json` 等 5 个)是自测,不是第三方证据。

---

## E. 官方示例件的复杂度

### E1. `examples/acceptance/sensor_enclosure.json` 完整结构

**【事实】它不是 `.sc`,是 `.json` 命令脚本。794 行 / 7,620 字节(minified)/ 70 条命令。**

文件原文:`https://github.com/tangency-labs/solidcraft/blob/v0.56.0/examples/acceptance/sensor_enclosure.json`

自述(第 2 行原文):
> "a sensor enclosure for a 60 x 40 mm board. A case (rounded, shelled, a USB cut-out on the front wall, 4 PCB standoffs and 4 lid bosses patterned from one each, a snap fit) and a lid (a lip made from offsets of the case's inner rim, 4 screw holes patterned from one). Everything is sized from the user parameters: board_w, board_d, gap (board to inner wall), wall, height, standoff_h, hole_inset, usb_offset, lid_h."

命令直方图(【事实】统计):

| 次数 | 命令 |
|---|---|
| 19 | `sketch.dimension` |
| 9 | `parameters.change` |
| 7 | `sketch.create` |
| 7 | `sketch.finish` |
| 7 | `solid.extrude` |
| 5 | `sketch.circle.center` |
| 3 | `sketch.rectangle.center` |
| 3 | `solid.pattern.rectangular` |
| 2 | `sketch.constraint.coincident` |
| 2 | `solid.fillet` |
| 2 | `sketch.project` |
| 2 | `sketch.offset` |
| 1 | `solid.shell` |
| 1 | `plastic.snap_fit` |

**嵌套层级:0。** 所有 70 条命令在同一个平坦数组里,无嵌套、无循环、无分支。

典型片段(抽壳,第 157-167 行):
```json
{"command": "solid.shell", "params": {"faces": [[0, 0, 25]], "thickness": "wall"}}
```

典型片段(卡扣,第 571-589 行):
```json
{"command": "plastic.snap_fit", "params": {"position": [0, -28, 20], "hook": [0, 0, 1], "length": 8, "thickness": 1.2,
                                            "width": 6, "catch_depth": 0.8, "catch_length": 1.5, "body": "Case"}}
```

**【事实】关键缺陷:圆角用的是硬编码坐标,不跟随参数。** 第 129-154 行:
```json
{"command": "solid.fillet", "params": {"edges": [[40, 30, 12.5], [-40, 30, 12.5], [-40, -30, 12.5], [40, -30, 12.5]], "radius": 4}}
```
`40/30/12.5` 分别是默认参数下 `(board_w+2*(gap+wall))/2 = 60/2+10 = 40`、`(40/2+10)=30`、`height/2=12.5`。**一旦 `board_w` / `board_d` / `height` 被扫过,这四个点就不在边上了。** 这与 `reference.md:154` 的警告一致。验收场景也**只扫了 `height`、`wall`、`usb_offset`,没扫 `board_w`/`board_d`** —— `crates/ui-egui/tests/scenarios/acceptance_sensor_enclosure.json`。

`plastic.*` 系列命令(本任务最需要的注塑特征)在 **`plastic.rs` 中全部用 `FacePick(position)` 定位**:
```rust
FeatureKind::Boss {
    position: FacePick(position),
    direction: Dir(direction),
    diameter: required(s, p, "diameter", Kind::Length, cmd)?,
    height: required(s, p, "height", Kind::Length, cmd)?,
    hole_diameter: ..., hole_depth: ..., draft: ..., fillet: ...,
    ribs: ..., rib_thickness: ..., rib_length: ..., rib_offset: ...,
    body: ...,
}
```
—— `crates/engine/src/cmd/plastic.rs:272-286`

即:**boss/rib 全部靠坐标点定位,不是靠边/面上语义锚点。**

### E2. 其它官方示例、最复杂的那个

**【事实】`examples/acceptance/` 只有 5 个文件:**

| 文件 | 命令数 | 说明 |
|---|---|---|
| `sensor_enclosure.json` | 70 | 注塑盒 + 盖(见上) |
| `midsurface_stiffened_panel.json` | 82 | 机加筋板,含 5 处 `solid.draft` |
| `midsurface_isogrid_drafted.json` | 13 | 等参筋格 + 拔模 |
| `forms_pulled_box.json` | 4 | 自由形态原型 |
| `drawing_m2.json` | — | 2D 图纸 |

**【事实】仓库中最复杂的注塑类样本是 `tests/action_matrix/designs/pi-case.sc`:2,410 行 / 20 KB(minified),10 个参数 / 14 个特征**(5 sketch + 5 extrude + 2 pattern + 1 fillet + 1 shell),是 Raspberry Pi 外壳。

`battery-tpu-case-v2.sc`:2,501 行 / 22.5 KB,31 参数 / 18 特征(5 sketch + 3 extrude + 1 move + 1 shell + 1 loft + 1 construction_plane + 1 mirror + 5 fillet)。

**【事实】官方对「注塑件该用什么命令」的指南只有 13 行**,`docs/book/src/guide/plastic.md` 全文即:列出 Boss / Lip-Groove / Snap Fit / Rest / Plastic Rules 五个条目,加一句 "These features are checked against hand-computed geometry." **没有 `.sc` 写法示例、没有任何 JSON 片段。**

### E3. `docs/book/command-guides/` 覆盖度

**【事实】30 个指南文件**,对 1,002 行命令(957 已交付):

| 分组 | 命令数 | 有指南 | 覆盖率 |
|---|---|---|---|
| `solid.*` | 42 | 25 | **60%** |
| `sketch.*` | 160 | 0 | **0%** |
| 全部 | 1,002 | 30 | **3%** |

指南列表:`frame.plate, inspect.classify_points, shaft_spline.insert, sheet.flange, sheet.hem, solid.bounding_solid, solid.box, solid.chamfer, solid.coil, solid.cone, solid.cylinder, solid.emboss, solid.extrude, solid.fillet, solid.hole, solid.mirror, solid.offset_face, solid.pattern.circular, solid.pattern.path, solid.pattern.rectangular, solid.pipe, solid.revolve, solid.rib, solid.shell, solid.sphere, solid.sweep, solid.thread, solid.torus, solid.vertex_chamfer, solid.web`

**【事实】没有 `solid.draft.md`**(HTTP 404);`plastic.*` 的 **7 个**命令(`assign_rule, boss, lip, manage_rules, rest, rules, snap_fit`)全部无指南。

---

## F. 手写一个注塑件需要多少内容

### F1. 基于官方示例的实际估算

目标件:带拔模 + 抽壳 + 加强筋 + boss + 安装孔的盒子。

**【事实】官方 `sensor_enclosure.json` 已覆盖其中大部分,70 条命令 / 794 行 / 7.6 KB**。它**不含** `solid.draft` 与 `solid.rib`(筋用 `solid.pattern.rectangular` 排 standoff 代替)。

**【事实】把缺的两项补上,需要额外:**

| 缺项 | 需要的命令 | 追加量 |
|---|---|---|
| 加强筋 ×4 | 1 `sketch.create` + 4 `sketch.line`(开线) + 1 `sketch.finish` + 1 `solid.rib`(或用 `solid.web` 一次多筋) | **约 7 条** |
| 拔模 | 1 `solid.draft`(`angle`, `faces`, `neutral`, `pull`, `body` —— `features.md:637`) | **1 条**,但需先取到要拔模的面 |

**【推测】等价注塑盒 ≈ 78-85 条命令 / 约 900 行 JSON / 约 8.5 KB。** 涉及命令种类约 **16 种**。

**【事实】对照另一条更短的路径**:官方 MCP 演示 `examples/demo/enclosure_steps.json` 用 **22 步 / 2.9 KB** 做出「圆角 + 抽壳 + USB 开口 + 4 个 boss」,靠 `plastic.boss` 直接吸收孔/圆角/筋:
```json
{"command": "plastic.boss", "params": {"position": [-30, -20, 2], "diameter": 7, "height": 12, "hole_diameter": 2.5}}
```
—— `examples/demo/enclosure_steps.json:200-214`

`plastic.boss` 的参数面(源码契约):
> "position: [x,y,z] on a face; direction? (default: out of the face); diameter, height; hole_diameter?, hole_depth?; draft? (angle), fillet? (root radius); ribs? (count), rib_thickness?, rib_length?, rib_offset?; body?"
> —— `crates/engine/src/cmd/plastic.rs:38-40`

**【事实】即:一个 boss 就吃掉「圆柱 + 减重孔 + 根部圆角 + 拔模 + 筋」5 件事。** 这是把 F1 的估算从「80 条」压到「25-35 条」的真实杠杆。

### F2. 与「支架」类的对比

**【事实】`examples/bracket.json` 只有 12 条命令 / 14 行**:
```json
{"commands": [
  {"command": "parameters.change", "params": {"name": "width", "expression": "60 mm"}},
  {"command": "parameters.change", "params": {"name": "thickness", "expression": "6 mm"}},
  {"command": "sketch.create", "params": {"plane": "XZ", "name": "Profile"}},
  {"command": "sketch.line", "params": {"points": [[0,0],[40,0],[40,6],[6,6],[6,30],[0,30]], "closed": true, "ids": ["a","b","c","d","e","f"]}},
  ...
]}
```
—— `examples/bracket.json:1-13`

**【事实】即支架与外壳不是同一量级**:支架 ≈ 12 条命令,注塑外壳 ≈ 70-85 条命令。**差 6 倍。**

---

## 工作量判断

### 结论:**周级(而且不是「写一次」,是「每族一次 + 每次引擎升级重验」)**

判据逐条列在下面,**每条都可点回上面的原文**。

#### 支持「周级」的证据

1. **没有可读写的设计语言,只有 1,002 行命令的 JSON 契约。**【事实】`.sc` 是 ZIP/JSON,脚本是 `{"commands":[...]}`,无循环无函数无宏(`getting-started.md:377`,A5)。
   → 手写几何 = 逐条拼 JSON,没有抽象层可复用。参数化只能靠字符串表达式(`"board_w + 2 * (gap + wall)"`),不能写函数。

2. **官方最完整的注塑件示例 794 行 / 70 条命令,且它本身有参数化缺陷。**【事实】圆角是硬编码 `[40,30,12.5]`,`board_w`/`board_d` 一变就崩(E1)。验收场景刻意绕开了这两个参数。
   → 照抄示例得到的是「演示级」而非「模板级」资产;要变成真正的参数化模板,须自己把每个点改写成表达式并逐一验证。

3. **注塑特征全部靠坐标定位,且它们的命名是「未验证」级的。**【事实】
   - `plastic.boss` 签名首位就是 `FacePick(position)`(`plastic.rs:272-286`)
   - `plastic.*`、`rib`、`sheet metal`、`emboss` 被明确列为「不产生 history、按几何旧法命名、标记 unverified」(`naming.md:76-81`)
   - 官方自认最坏失败是「静默挂错面」,且 stress test issue #23 仍 open
   → 几何改动后引用可能静默失效,而这是**无法用一次写对来规避的**,只能靠回归测试兜。

4. **顺序与重排不是自由的。**【事实】`timeline.reorder` 默认「会让既有特征失败就拒绝」(`edit.rs:209`);`shell` 前后圆角顺序有硬规则(`solid.shell.md:6-7,29`);已抽壳体再抽壳后该体面全部不可引用(`files.md:221-222`)。
   → 建模顺序本身是需要设计的,试错成本高。

5. **文档覆盖度极低,注塑相关近乎空白。**【事实】`sketch.*` 指南 0/160,`plastic.*` 指南 0/7,`solid.draft` 指南 404(E3)。官方唯一的注塑指南 13 行无示例(`plastic.md`)。
   → 每条命令的行为只能读 Rust 源码或试跑确认。

6. **`shell` 对曲面体直接拒绝。**【事实】`offset: only bodies with planes, cylinders, cones, spheres and tori`(`reference.md:87`)。
   → 汽车注塑件常见的变截面/放样外形,抽壳路径要绕道(`cut` 一个缩小的 loft),额外设计成本。

#### 支持「天级」的证据(需要诚实列出)

7. **`plastic.*` 把注塑件的高频组合压成了单命令。**【事实】`plastic.boss` 一次吸收 boss+孔+根部圆角+拔模+筋(`plastic.rs:38-40`);`plastic.lip` 吸收唇/槽;`plastic.snap_fit` 吸收卡扣。官方 MCP 演示 22 步出一个带圆角抽壳和 4 个 boss 的盒子(`enclosure_steps.json`)。
   → 若只做**概念级**模型(本项目的 `概念模型` 定义:支撑报价/重量/包络),命令数量并不夸张。

8. **有现成的自动化护栏。**【事实】`generator.check` 会对每个 `[[example]]` 做 parse → print-back → insert → measure 对照(`docs/formats/generator.md:193`);`inspect.parameter_sweep` 按参数区间巡检(`parameters.md:189`);`generator.insert` 插入后仍参数化(`generator.md:5`)。
   → 这部分**不用自己造**,ADR-0012 的判断在这一条上被证实。

#### 综合

- **单个件的「第一版能跑」**:天级。照 `sensor_enclosure.json` 结构改,70 条命令量级,有 `plastic.*` 兜底。**【推测】**
- **单族的「可交付模板」**(参数全表达式化 + 拔模 + 筋 + 面引用稳定 + 通过 parameter_sweep + 打包成 generator/2 + generator.check 全绿):**周级**。
- **两族(支架 + 外壳)**:**支架接近天级**(官方 bracket 12 条命令,`solid.*` 指南覆盖 60%),**外壳是周级**。合计 **2-3 周**,与 ADR-0012 提到的「三周」同量级。

**决定性的那条**:第 3 点。`.sc` 里注塑特征的定位是坐标,而坐标在参数变化下会失效 —— 这不是「写得熟练就能解决」的问题,是必须用**每族一套对照测试**(`generator.check` 的 `[[example]]` + `parameter_sweep`)才能守住的问题。测试设计与维护成本,才是周级判断的真正来源。

---

## 附:与本仓库现有文档的冲突提示

- `docs/adr/0012-templates-use-generator-format.md` 称「`generator/2` 一个 generator 是目录(`generator.toml` + 一份普通参数化设计 `.sc` + 可选脚本与 CSV 表)」—— **【事实】与 `docs/formats/generator.md:33-39` 完全一致**,ADR 表述准确。
- 但 ADR-0012 用「一份参数化 `.sc` 参数化设计文件」的说法容易让人以为 `.sc` 是可手写的声明式源文件 —— **【事实】它是 ZIP/JSON 设计文件,由引擎写出/读出,不是手写文本**(`files.md:14,655`)。建议在 ADR 中明确「`.sc` 由 `solidcraft-cli run`/`file.save` 生成,不手写」。
- ADR-0012 未提及的两个约束:**【事实】脚本是 Rhai 且只有 `resolve`/`describe` 两个钩子、不能改设计**(`generator.md:150-169`);**`generator.toml` 的 `[[example]]` 上限 512 条**(`generator.md:46`)。
- `docs/research/solidcraft-evaluation.md` 称「命令面约 642 个命令 ID」—— **【事实】当前 v0.56.0 为 1,002 行(957 已交付)**(`docs/features.md` 命令表);命令源码中 `CommandSpec::new` 唯一 ID 为 899。建议更新该数字并注明口径。
- 本报告未发现 `solidcraft-generator/2` 之外的任何「`.sc` 设计语言」存在。若有其他来源声称存在该语言,应视为误述。

---

## 来源索引

| 编号 | 来源 |
|---|---|
| S1 | `docs/book/src/guide/files.md` — <https://github.com/tangency-labs/solidcraft/blob/v0.56.0/docs/book/src/guide/files.md> |
| S2 | `docs/book/src/guide/parameters.md` — <https://github.com/tangency-labs/solidcraft/blob/v0.56.0/docs/book/src/guide/parameters.md> |
| S3 | `docs/book/src/guide/sketching.md` — <https://github.com/tangency-labs/solidcraft/blob/v0.56.0/docs/book/src/guide/sketching.md> |
| S4 | `docs/book/src/guide/features.md` — <https://github.com/tangency-labs/solidcraft/blob/v0.56.0/docs/book/src/guide/features.md> |
| S5 | `docs/book/src/guide/design-approach.md` — <https://github.com/tangency-labs/solidcraft/blob/v0.56.0/docs/book/src/guide/design-approach.md> |
| S6 | `docs/book/src/guide/getting-started.md` — <https://github.com/tangency-labs/solidcraft/blob/v0.56.0/docs/book/src/guide/getting-started.md> |
| S7 | `docs/book/src/guide/plastic.md` — <https://github.com/tangency-labs/solidcraft/blob/v0.56.0/docs/book/src/guide/plastic.md> |
| S8 | `docs/book/src/dev/naming.md` — <https://github.com/tangency-labs/solidcraft/blob/v0.56.0/docs/book/src/dev/naming.md> |
| S9 | `docs/book/src/dev/commands.md` — <https://github.com/tangency-labs/solidcraft/blob/v0.56.0/docs/book/src/dev/commands.md> |
| S10 | `docs/formats/generator.md` — <https://github.com/tangency-labs/solidcraft/blob/v0.56.0/docs/formats/generator.md> |
| S11 | `docs/design-container.md` — <https://github.com/tangency-labs/solidcraft/blob/v0.56.0/docs/design-container.md> |
| S12 | `examples/acceptance/sensor_enclosure.json` — <https://github.com/tangency-labs/solidcraft/blob/v0.56.0/examples/acceptance/sensor_enclosure.json> |
| S13 | `examples/bracket.json` — <https://github.com/tangency-labs/solidcraft/blob/v0.56.0/examples/bracket.json> |
| S14 | `examples/demo/enclosure_steps.json` — <https://github.com/tangency-labs/solidcraft/blob/v0.56.0/examples/demo/enclosure_steps.json> |
| S15 | `docs/book/command-guides/solid.rib.md` / `solid.shell.md` — <https://github.com/tangency-labs/solidcraft/tree/v0.56.0/docs/book/command-guides> |
| S16 | `crates/engine/src/cmd/plastic.rs` — <https://github.com/tangency-labs/solidcraft/blob/v0.56.0/crates/engine/src/cmd/plastic.rs> |
| S17 | `crates/engine/src/cmd/edit.rs`(`timeline.reorder` / `timeline.suppress` 契约) — <https://github.com/tangency-labs/solidcraft/blob/v0.56.0/crates/engine/src/cmd/edit.rs> |
| S18 | `crates/engine/src/generator/package.rs`(`FORMAT` 常量) — <https://github.com/tangency-labs/solidcraft/blob/v0.56.0/crates/engine/src/generator/package.rs> |
| S19 | `crates/doc/src/eval_more.rs` / `eval.rs`(`rib`/`shell` 错误文本) |
| S20 | `skills/solidcraft-modeling/SKILL.md` + `reference.md` — <https://github.com/tangency-labs/solidcraft/tree/v0.56.0/skills/solidcraft-modeling> |
| S21 | `crates/ui-egui/tests/scenarios/acceptance_sensor_enclosure.json` — <https://github.com/tangency-labs/solidcraft/blob/v0.56.0/crates/ui-egui/tests/scenarios/acceptance_sensor_enclosure.json> |
| S22 | `tests/action_matrix/designs/pi-case.sc` — <https://github.com/tangency-labs/solidcraft/blob/v0.56.0/tests/action_matrix/designs/pi-case.sc> |
| S23 | `crates/engine/src/tests/fixtures/battery-tpu-case-v2.sc` | 
| S24 | Issue #23(open)持久命名压力测试 — <https://github.com/tangency-labs/solidcraft/issues/23> |
| S25 | Issue #29(closed)圆角抽壳体上的唇失败 — <https://github.com/tangency-labs/solidcraft/issues/29> |
| S26 | `docs/features.md`(完整命令注册表,1,002 行 / 957 已交付)— <https://github.com/tangency-labs/solidcraft/blob/v0.56.0/docs/features.md> |
| S27 | `tangency-labs/solidcraft-part-generators`(README:"**No generators yet.**")— <https://github.com/tangency-labs/solidcraft-part-generators> |
