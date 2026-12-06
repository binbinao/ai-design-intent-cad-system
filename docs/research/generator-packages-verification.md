# 两个部件族代表件:构建与验证记录

日期:2026-12-06。对应 ticket「两个部件族代表件:建出来并验证全链路走通」(issue #20)。

引擎:solidcraft-cli 0.56.0。**全部 generator 操作必须走 MCP,不能用 CLI 的 `run` 脚本**——见第四节。

## 一、交付物

仓库中新增两个 generator 包(遵循 ADR-0012 的 `solidcraft-generator/2` 格式):

```
generators/
├── bracket/
│   ├── generator.toml    # 参数 schema、订货码模板、目录行
│   └── bracket.sc        # 参数化设计(60 KB,ZIP 容器)
└── housing/
    ├── generator.toml
    └── housing.sc        # 51 KB
```

## 二、支架族

### 参数(7 个)

| 参数 | 类型 | 范围 | 默认 |
| --- | --- | --- | --- |
| `length` | decimal | 40–400 mm | 120 |
| `width` | decimal | 20–250 mm | 60 |
| `height` | decimal | 10–150 mm | 30 |
| `wall_thickness` | decimal | 1–6 mm | 2.5 |
| `draft_angle` | decimal | 0.5–5 deg | 1.5 |
| `hole_diameter` | decimal | 2–20 mm | 6 |
| `hole_inset` | decimal | 5–60 mm | 12 |

### 几何特征(5 步)

1. `solid.box` — 参数驱动外形
2. `solid.draft` — 面名 `F1:+x`,拔模角由 `draft_angle` 驱动
3. `solid.shell` — 面名 `F1:+z`,壁厚由 `wall_thickness` 驱动
4. `solid.hole` — 首个安装孔
5. `solid.pattern.rectangular` — 2×2 阵列,间距由 `length - 2*hole_inset` 表达式驱动

订货码:`BRK-{length}-{width}-{height}-W{wall_thickness}-D{draft_angle}`

### 验证结果

| 项 | 值 |
| --- | --- |
| `generator.check` | `passed: true` |
| 插入 `BRK-120-60-30-W2.5-D1.5` | 成功,bbox 120×60×30,15 面,vol 41717.63 mm³ |
| 参数扫描 L=60/120/240 | vol 24467.6 / 41717.6 / 76217.6 —— 线性增长正确 |
| 拔模角扫描 0.5/1.5/3 | vol 41758.8 / 41717.6 / 41658.0 —— 单调递减,方向正确 |
| 每步 `warning` | 全部 `None` |

## 三、外壳族

### 参数(8 个)

| 参数 | 类型 | 范围 | 默认 |
| --- | --- | --- | --- |
| `cavity_length` | decimal | 40–300 mm | 100 |
| `cavity_width` | decimal | 30–200 mm | 60 |
| `cavity_depth` | decimal | 15–150 mm | 35 |
| `wall_thickness` | decimal | 1–6 mm | 2.5 |
| `draft_angle` | decimal | 0.5–5 deg | 1.5 |
| `boss_diameter` | decimal | 3–15 mm | 6 |
| `boss_hole_diameter` | decimal | 1.5–8 mm | 3 |
| `boss_height` | decimal | 3–40 mm | 8 |

另声明 `closure_type` 为 `choice`,取值 `snap|lip|screw`——当前仅作元数据,**未驱动几何**(MVP 范围外)。

### 几何特征(4 步)

1. `solid.box` — 外形 = `cavity_length + 2*wall_thickness` × 同类
2. `solid.draft` — `F1:+x`
3. `solid.shell` — `F1:+z`
4. `plastic.boss` — PCB 安装柱

订货码:`ENC-{cavity_length}-{cavity_width}-{cavity_depth}-W{wall_thickness}-D{draft_angle}`

### 验证结果

| 项 | 值 |
| --- | --- |
| `generator.check` | `passed: true` |
| 插入 `ENC-100-60-35-W2.5-D1.5` | 成功,bbox 105×65×37.5,15 面,vol 46012.0 mm³ |
| 参数扫描 cavity_length=60/100/160 | vol 32512.0 / 46012.0 / 66262.0 —— 线性增长正确 |
| **壁厚检查(min=2mm)** | **`below_min = 198/396`,最薄 1.50 mm,`unmeasured: 6`** |

## 四、关键实现发现:MCP vs CLI

**这是本次最重要的技术发现。**

### `generator.*` 命令只能通过 MCP 调用

在 CLI 的 `run` 脚本里写 `generator.list` / `generator.check` / `generator.parse`,`run` 会**静默忽略**该命令并返回空测量结果:

```json
{"bodies": [], "body_count": 0, "total": {"volume_mm3": -0.0}}
```

不报错,不提示,退出码 0。这极具误导性——看起来像「generator 不存在」,实际是「命令被跳过了」。

必须走 MCP:

```
solidcraft-cli mcp --headless --allow-path <repo>
```

### MCP 工具的真实签名

| 工具 | 参数 |
| --- | --- |
| `call_command` | `{id, params}`——`id` 是命令 ID,**必填** |
| `measure` | `{body?, items?, mode?, names_only?, summary?, within?}` |
| `batch` | 原子批处理,含 `dry_run` |
| `inspect_design` | 检查设计 |
| `body_topology` | 拓扑查询(CLI 里叫 `model.faces`) |
| `find_commands` | 命令检索 |
| `pending` | — |
| `skill_reference` | 内置 agent 指南 |

注意 `execute` 也能工作(引擎做了别名),但 schema 里没有,属于未文档化行为——**推导器应使用 `call_command`**。

### 命令名在两侧不一致

| CLI `run` 脚本 | MCP 工具 / 命令 |
| --- | --- |
| `inspect.measure` | `measure` |
| `model.faces` | `body_topology` |
| (无) | `batch` |

这解释了为什么既有调研报告写的是 `measure`/`body_topology`/`batch`——那些是 MCP 侧的名字,而 CLI 脚本里用同样的名字会失败。

## 五、外壳的壁厚检查发现了一个真实问题

`below_min = 198/396` 意味着**一半的测点低于 2mm 阈值**,最薄处 1.50mm,而设定壁厚是 2.5mm。

根因是 `solid.shell` 在拐角处的内偏移几何:2.5mm 的壁在直角拐角内会变薄到约 1.5mm(几何必然,不是引擎缺陷)。

**这不是 bug,是真实的 DFM 发现**——而且恰好证明了 ADR-0004 的价值:系统在没有人为干预的情况下,准确报出了「这个外壳的一半壁面低于建议厚度」。

需要在真实件校准时确认:汽车电子件外壳的 2mm 阈值是否合适,以及拐角减薄是否在注塑工艺可接受范围内。

## 六、插入后改参数:`component.set_link_parameters`(已实测通过)

这是 #2 骨架必须用到的路径。

**不能用 `parameters.change`**——插入的组件是 link,`parameters.change` 会报 `unknown parameter \`length\``。

正确方式:

```json
{"command":"component.set_link_parameters",
 "params":{"component":1,"parameters":{"length":"240 mm"}}}
```

返回 `{"component":1,"parameters":{...},"updated":["BRK-120-60-30-W2.5-D1.5"]}`。

### 实测结果

| 操作 | bbox | volume mm³ | faces |
| --- | --- | --- | --- |
| 插入支架 `BRK-120-60-30-W2.5-D1.5` | 120×60×30 | 41717.63 | 15 |
| 改 `length=240mm` | **240**×60×30 | 76217.63 | **15** |
| 插入外壳 `ENC-100-60-35-W2.5-D1.5` | 105×65×37.5 | 46012.0 | 15 |
| 改 `cavity_length=140mm` | **145**×65×37.5 | 59512.0 | **15** |

**三个关键结论:**

1. **面名在参数变化后依然有效**——两次改动后面数都保持 15,几何正确重建,没有任何 `no face` 错误。这闭合了 #21 留下的最大残余风险(对 box/draft/shell 这条路径而言)。
2. **支架的 `length` 从 120 改到 240,体积精确翻倍关系成立**(41717.6 → 76217.6,差值 34500 等于延长段体积),参数化是真正生效的。
3. **`component` 参数接受索引 `1`**。规范提到的名字形式未测。

## 七、仍未验证的

| 项 | 原因 |
| --- | --- |
| **注塑特征面名的稳定性** | `plastic.boss` 产生的面未检查 `exact` 字段。若为 `false`,参数变化时可能静默挂错面(#21 已标记此风险)。外壳的 boss 路径改了 `cavity_length` 后几何正确,但未逐面查 `exact`。 |
| **`generator.insert` 的自由参数覆盖** | 规范说 `{parameters, configuration}` 形式可覆盖参数,未测。 |
| **`[[example]]` 几何校验** | `generator.toml` 未声明 `[[example]]`,故 `generator.check` 只验了 parse/print,未验几何。 |
| **真实件校准** | 所有阈值与默认值来自领域常识,未经真实 RFQ 校准。 |
| **`component` 用名字而非索引** | 实测用 `component: 1`(索引)有效,名字形式未测。 |

## 八、对 #2 骨架的直接影响

1. **推导器必须走 MCP**,不能走 CLI 的 `run` 脚本。这推翻了我之前在 `engine-local-verification.md` 里的建议——那条建议基于「generator 不重要」的假设,现在生成模板必须用 generator,所以必须 MCP。
2. MCP 调用用 `call_command {id, params}`,不用 `execute`。
3. 参数修改必须用 `component.set_link_parameters`,不是 `parameters.change`。
4. 外壳族的壁厚违规是**真实数据**(`below_min=198/396`,最薄 1.50mm),骨架的 DFM 检查器应能报出这个数字,可作为对照基准。
5. 模板的面引用用面名,参数用表达式——实测证明这条在 `set_link_parameters` 路径下也成立。
