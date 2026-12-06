# solidcraft 本机安装与最小路径验证

日期:2026-12-06。对应 ticket「本机装好引擎并走通最小路径」(issue #16)。

环境:macOS 26(darwin 27.2.0),Apple Silicon。全程在 `/tmp` 下进行,未污染仓库。

## 一、安装

### 资产选择

v0.56.0 release 有 58 个资产。本机适用的 CLI 包:

| 资产 | 大小 |
| --- | --- |
| `solidcraft-cli-0.56.0-macos-universal.zip` | 226.7 MB(压缩) |
| 解压后 `solidcraft-cli` | **584 MB**,Mach-O universal(x86_64 + arm64) |

另有 `solidcraft-0.56.0-py3-none-any.whl`(0.6 MB)是 Python 封装,不含引擎。

### 步骤

```
curl -L -o cli.zip https://github.com/tangency-labs/solidcraft/releases/download/v0.56.0/solidcraft-cli-0.56.0-macos-universal.zip
unzip cli.zip
xattr -d com.apple.quarantine solidcraft-cli   # Gatekeeper
chmod +x solidcraft-cli
./solidcraft-cli --version    # → solidcraft-cli 0.56.0
```

摩擦极小。唯一一步是 Gatekeeper 隔离属性,`xattr -d` 解决。**没有**发现架构不兼容、签名错误或动态库缺失。

## 二、命令面实测

| 指标 | 值 |
| --- | --- |
| 命令总数 | **1078** |
| enabled | 776 |
| disabled | 302 |

与既有调研一致(1078/776)。**更正一处**:`docs/research/solidcraft-evaluation.md` 记的「642 个命令」是错的,应为 1078(957 个为已交付功能,其余为 disabled 或内部)。

### 三个命令名需更正

既有文档提到的这几个名字在 CLI 里**不存在**:

| 文档写法 | 实际命令 |
| --- | --- |
| `measure` | **`inspect.measure`** |
| `batch` | MCP 工具,非 CLI 命令(`render.batch` 是无关的渲染命令) |
| `body_topology` | **`model.faces`**(需 `body` 参数) |

## 三、关键命令可用性

全部实测通过:

| 命令 | 结果 |
| --- | --- |
| `inspect.measure` | 返回体积、质量、面积、质心、包围盒、面/边/顶点数、`closed`、`density_g_cm3`、`measured_by:"smlib"` |
| `solid.draft` | 可用(详见第五节) |
| `solid.shell` | 可用,但面必须存在且壁厚不能挤满 |
| `solid.rib` | 命令存在(`enabled=True`) |
| `solid.fillet` | 命令存在 |
| `plastic.boss` | 可用,含 `draft`/`fillet`/`hole_diameter` 参数 |
| `inspect.thickness` | **可用且有数值**,但只在 `--results` 的对应步骤里返回,不在最终 measure 里 |
| `inspect.draft` | 可用但**只返回视图状态** `{angle, pull, type}` |
| `model.faces` | 返回逐面 `index`/`name`/`exact`/`plane_normal`/`surface_type`/`centroid`/`point` |
| `file.export` | STEP/GLB/3MF/STL/OBJ 全部可写 |
| `generator.*` | `list`/`parse`/`code`/`template`/`insert`/`check` 六个全部 enabled |

## 四、参数化:实测成功

```json
{"command":"parameters.add","params":{"name":"L","expression":"80 mm"}}
...
{"command":"solid.box","params":{"length":"L", ...}}
```

| 操作 | 体积 mm³ | 质量 g |
| --- | --- | --- |
| 默认 L=80 | 27187.5 | 35.07 |
| `--param L=120` | 37687.5 | 48.62 |

参数改动正确传导到几何。**但前提是所有几何尺寸都写成表达式引用参数**,硬编码坐标不会跟随(见第七节)。

## 五、拔模:可用,但有严格的语义约束

### 失败的写法

```json
{"command":"solid.draft","params":{"faces":[[30,0,20]],"angle":"2 deg","neutral":"XY"}}
```
→ `not supported yet: draft: a drafted plane is not parallel to the pull`

`neutral:"XY"` 字符串形式不够,引擎需要明确的 `{origin, normal}`。

### 成功的写法

```json
{"command":"solid.draft","params":{
  "faces":[[80,25,15]],           // 待拔模的面上的一个点
  "angle":"1.5 deg",
  "neutral":{"origin":[0,0,0],"normal":[0,0,1]},   // 零位移平面
  "pull":[0,0,1]                                    // 拔模方向
}}
```
→ 成功。体积 119410.8 mm³,面数不变,包围盒不变,但质心偏移。

### 两个必须知道的坑

**坑一:拔模后面位置会变。** 拔模使侧面倾斜,顶面尺寸随之改变。原先 `[0,0,30]` 处的顶面在拔模后**不再存在**,后续 `solid.shell` 用它选面会报 `no face at [0, 0, 30]`。必须先用 `model.faces` 读回真实面点,或改用面名。

**坑二:拔模角必须是参数表达式才可参数化。** 硬编码 `"2 deg"` 在改参数时不会跟随。

## 六、壁厚检查:可用,返回结构明确

```json
{"command":"inspect.thickness","params":{"min":"2 mm"}}
```

**关键:结果不在最终 measure 里,而在 `--results` 的对应步骤。** 直接用 `run script.json` 只能看到常规 total,看不到 `below_min`。

实测数据:

| 壁厚 | min 阈值 | 结果 |
| --- | --- | --- |
| 1 mm | 2 mm | `below_min=20`, `measured=48`, `thinnest={face:6, point:[59,39,20], thickness:1.0}` |
| 3 mm | 2 mm | `below_min=0`, `measured=48`, `thinnest={thickness:3.0}` |

判定机制(官方参数说明):从显示网格的每一点沿面内法向射线到对面,在精确面上测量。**不是**球体直径。

## 七、参数化安全:官方文档自己承认的硬限制

`solidcraft-modeling` 指南 reference.md 第 154 行原文:

> `--param` on the script itself replays every step with the new value, so a point written as coordinates (the fillet's `[40,25,3]`) no longer lies on its edge and **the step fails**.

这直接证实了 ticket #21 的核心风险:**坐标硬编码在参数变化下会失效**。正解方向也在此处:几何点必须写成表达式引用参数,而非字面量。

## 八、导出与保存

| 格式 | 大小(80×50×30 抽壳件) |
| --- | --- |
| STEP | 19 KB |
| GLB | 2.5 KB |
| 3MF | 23 KB |

`--save` 生成的 `.sc` 经 `file` 确认是 **`Zip archive data, at least v2.0 to extract`**——证实了「`.sc` 是 ZIP 容器而非文本 DSL」的调研结论。

回读验证:

| 操作 | 体积 mm³ |
| --- | --- |
| 保存后回读 | 27187.5(与原始一致) |
| 回读 + `--param L=200` | 58687.5 |

保存的设计**保持参数化**,回读后仍可用 `--param` 改尺寸。这符合 ADR-0005「几何是投影」的要求。

## 九、性能

| 操作 | 耗时 |
| --- | --- |
| `inspect.measure` 单步 | 2.3 ms |
| `solid.shell` 单步 | 19.6 ms |
| `plastic.boss` 单步 | ~170 ms |
| 完整脚本(6 步含抽壳) | ~40 ms |
| **10 次完整重跑(含进程启动)** | **36 ms/次** |

进程启动开销可忽略,与既有调研的「initialize ≈7 ms」量级一致。**没有观察到** 90 秒级的慢例——不过这些用例都很小,不构成对「18% 超 90s」这一模糊测试结论的反驳。

## 十、错误信息形态

**纯字符串,无结构化错误码:**

```
error: step 1 (solid.box): invalid parameters for `solid.box`: `width` must be a number or an expression
error: step 1 (no.such.command): unknown command `no.such.command`
error: step 9 (solid.shell): invalid input: no face at [40, 25, 31]
error: step 9 (solid.shell): invalid input: shell: the wall is too thick: it leaves no room inside the body
```

前缀约定是 `error: step N (command): <原因>`,原因部分有 `invalid parameters for` / `invalid input:` / `not supported yet:` / `unknown command` 几类。推导器只能按前缀与文本分类,**不能指望错误码**。这印证了既有调研的结论。

## 十一、面引用方式:面名 vs 坐标(决定性对比实验)

这是为 ticket「模板在参数变化下如何保持几何正确」取证的关键实验。

### 结论:面名稳定,坐标不稳定

| 引用方式 | 默认 L=80 | L=140 | H=60 |
| --- | --- | --- | --- |
| **面名** `"F1:+z"` | ✅ 27187.5 | ✅ 42937.5 | ✅ 45937.5 |
| **坐标** `[[0,0,"H"]]` | ❌ 失败 | ❌ | ❌ |

坐标方式连默认参数都失败——因为 `faces` 的坐标参数不接受表达式字符串,必须是数值或能直接解析为点的值。面名方式在所有参数组合下都成功。

### 拔模之后仍可用面名

先前反复踩到的 `no face at [40, 25, 31]`,根因就是用了坐标。改用面名后:

```json
{"command":"solid.draft","params":{"faces":["F1:+x"],"angle":"1.5 deg",
  "neutral":{"origin":[0,0,0],"normal":[0,0,1]},"pull":[0,0,1]}},
{"command":"solid.shell","params":{"faces":["F1:+z"],"thickness":"wall"}}
```
→ 成功,vol=27126.0。**拔模改变了面位置,但面名 `F1:+z` 依然指向那个面。**

### 面名的构成

`model.faces` 返回的名字形如 `F1:+z`、`F1:+y`、`F1:-x`,模式是 `F<特征序号>:<方向或角色>`。抽壳后还会出现 `F<n>:inner(<face>)`(内壁)、`F<n>:blend(<edge>)`(倒角面)。

### 但仍需注意

`model.faces` 返回的 `exact` 字段在简单实体上是 `true`。`naming.md` 明确说 plastic/rib/sheet-metal/emboss 特征产生的面会被标为 `exact: false`(unverified),此时面名仍可能解析但可靠性下降。**这一点本实验未覆盖**——本实验全用 `solid.box` + `solid.draft` + `solid.shell`,没有注塑特征。

完整的 unverified 场景验证留给 ticket「模板在参数变化下如何保持几何正确」。

### 实践结论

模板里的面引用**必须用面名,不能用坐标**。这条要进入 #2 骨架的实现约束。

## 十二、结论

**引擎在本机验证可用。** 关键能力逐项实测通过:

| 能力 | 结论 |
| --- | --- |
| 参数化建模 | ✅ 参数改动正确传导 |
| 抽壳 | ✅ 可用(需指定开口面、壁厚合理) |
| 拔模 | ✅ 可用(需 `{origin,normal}` 形式的 neutral) |
| 筋 | ✅ 命令存在 |
| 螺柱/boss | ✅ 可用,含 draft/fillet/孔 |
| 壁厚检查 | ✅ 有数值,但在 `--results` 里 |
| 拔模分析 | ⚠️ 仅视图状态,无逐面数值 |
| 导出 STEP/GLB/3MF | ✅ |
| 保存/回读/再参数化 | ✅ |
| 版本锁定 | ✅ 需 `SOLIDCRAFT_CLI` 指向绝对路径 |

**给 #2 骨架的直接影响:**

1. 推导器应驱动 `solidcraft-cli run script.json`,而非 MCP(CLI 足够,开销量级 36 ms)。
2. 需要 `--results` 才能拿到 `inspect.thickness`;只跑 `run` 会丢失 DFM 数据。
3. 错误无错误码,必须做文本前缀映射。
4. 所有几何尺寸必须表达式化,否则改参数会失败——这决定了模板的写法,也是 #21 必须解决的问题。
5. **面引用必须用面名(`"F1:+z"`),不能用坐标**——实测坐标方式连默认参数都失败,面名在所有参数组合下稳定,且拔模后仍有效。
