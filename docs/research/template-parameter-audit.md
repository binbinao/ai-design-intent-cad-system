=== 两个部件族的参数有效性对照(2026-12-06 更新)

本文件回答一个问题:模板 `generator.toml` 里声明的每个参数,改了它,几何真的会变吗?

答案不能靠读模板猜,只能实测。下面每个数字都来自真实引擎:`generator.insert` 插入
真实模板 → 改一个参数 → `measure` 对比体积/面数/包围盒。

引擎:`solidcraft-cli` 0.56.0。两个族的测试入口:
`server/tests/test_parameter_effectiveness.py`。

---

## 0. 结论先行:一条几乎所有人都会踩的规则

**`generator.insert {parameters}` 只应用订货码 `pattern` 里点名的参数。**
其余参数被**静默丢弃**,不报错、不警告、退出码 0。

这条规则决定了「参数是否生效」,而我们之前把因果关系搞反了:以为模板不读某个参数,
实际是 `insert` 根本没把它传进去。

| 场景 | 结果 |
| --- | --- |
| 参数在 `pattern` 里 | ✅ 生效 |
| 参数只在 `[parameters]` 里,不在 `pattern` 里 | ❌ 被忽略,几何不变 |

实测证据(同一个 `housing` 模板,只改 `pattern`):

```
pattern 不含 boss_diameter / boss_hole_diameter / boss_height:
  boss_diameter      6 → 10   46011.98 → 46011.98   (不变)
  boss_hole_diameter 3 → 5    46011.98 → 46011.98   (不变)
  boss_height        8 → 14   46011.98 → 46011.98   (不变)

pattern 追加 -B{boss_diameter}-H{boss_hole_diameter}-T{boss_height}:
  boss_diameter      6 → 10   46011.98 → 46414.10   ✅
  boss_hole_diameter 3 → 5    46011.98 → 45911.44   ✅
  boss_height        8 → 14   46011.98 → 46139.21   ✅
```

对照实验(`bracket` 的 `hole_diameter`,它原本不在 `pattern` 里):

```
pattern 不变:     hole_diameter 6 → 20   41717.63 → 41717.63   (不变)
pattern 加 -H{hole_diameter}: 6 → 20     41717.63 → 38743.71   ✅ 面数 15 → 27
```

**所以「参数生效」的充要条件是它出现在订货码里。** 这不是引擎缺陷——订货码是这族对外
承诺「一个料号能指定什么」的唯一载体。但它是一个极容易误判的陷阱,必须写在这里。

### 对模板的要求

凡是驱动几何的参数,都必须出现在 `pattern` 里。唯一例外是 `closure_type`:它选的是
上盖接口,而 MVP 的外壳模型是单体开口盒,没有任何特征读它。把它放进料号会承诺一个
模型给不出的差异,所以**不进** `pattern`,但保留声明与记录。

---

## 1. 支架族 `bracket`(7 个参数)

默认值 `BRK-120-60-30-W2.5-D1.5-H6-I12`,基线 41717.63 mm³ / 15 面 / 120×60×30。

| 参数 | 改动 | 体积 mm³ | 面数 | 包围盒 | 生效 |
| --- | --- | --- | --- | --- | --- |
| `length` | 120 → 240 | 41717.63 → 76217.63 | 15 → 15 | 120→240 | ✅ |
| `width` | 60 → 100 | 41717.63 → 59215.3 | 15 → 15 | 60→100 | ✅ |
| `height` | 30 → 50 | 41717.63 → 59113.8 | 15 → 15 | 30→50 | ✅ |
| `wall_thickness` | 2.5 → 4 | 41717.63 → 64020.3 | 15 → 15 | — | ✅ |
| `draft_angle` | 1.5 → 4 | 41717.63 → 41619.6 | 15 → 15 | — | ✅ |
| `hole_diameter` | 6 → 20 | 41717.63 → 38743.71 | 15 → 27 | — | ✅ |
| **`hole_inset`** | **12 → 40** | **41717.63 → 41717.63** | **15 → 15** | **—** | ❌ **缺陷** |

### `hole_inset` 到底是什么问题

先前的记录把根因写成「`Hole1` 的 `position` 是硬编码快照 `[12,12,30]`,引擎从
`position` 重建,所以首孔不动」。**这个解释不完整**,实测否掉了一半:

1. **用 `component.set_link_parameters` 改 `hole_inset`**:孔确实移动了(体积仍不变)。
   说明参数传得到模型,不是接线断了。
2. **把 `Hole1` 改成 `references: [{edge, distance: "hole_inset"}]`**(引擎文档支持的
   「孔跟随边」写法)重建模板:孔随参数移动,而且——`hole_inset = 5 mm` 时孔落到侧壁上,
   **真的切了料**:41717.63 → 41655.74,面数 15 → 27。

所以真正的根因是:**孔钻在 `z = height` 的顶面上,而那个面正是抽壳留下的开口。**
孔整段穿过空腔,除极端值外不切除任何材料。参数一直在动,只是动在了空气里。

`position` 字段的硬编码确实存在(`at` 存表达式、`position` 存快照),但即使孔跟随了
参数,位置本身仍然是错的。

**修法**:重建模板,把孔放到侧壁/底面上,或加一个可供下钻的凸台。这是模板工作,
不在 #13 范围。目前由 `KNOWN_TEMPLATE_DEFECTS` 记录并由测试钉住。

### 曾经的错误结论(保留以免再犯)

> 「`hole_diameter` 也是惰性的。」

错。当时是从 `insert` 路径量的,而它那时不在 `pattern` 里——量到的是**参数没传进去**,
不是**模型不读它**。把它加进 `pattern` 后立即生效(6 → 20 mm:41717.63 → 38743.71,
面数 15 → 27)。教训:`insert` 路径上的「不变」必须先用 `set_link_parameters` 交叉验证,
二者都成立才是模板缺陷。

---

## 2. 外壳族 `housing`(9 个参数)

默认值 `ENC-100-60-35-W2.5-D1.5-B6-H3-T8`,基线 46011.98 mm³ / 15 面 / 105×65×37.5。

| 参数 | 改动 | 体积 mm³ | 面数 | 包围盒 | 生效 |
| --- | --- | --- | --- | --- | --- |
| `cavity_length` | 100 → 140 | 46011.98 → 59511.98 | 15 → 15 | 105→145 | ✅ |
| `cavity_width` | 60 → 80 | 46011.98 → 54760.94 | 15 → 15 | 65→85 | ✅ |
| `cavity_depth` | 35 → 45 | 46011.98 → 54206.85 | 15 → 15 | 37.5→47.5 | ✅ |
| `wall_thickness` | 2.5 → 3.5 | 46011.98 → 66033.19 | 15 → 15 | 105→107 | ✅ |
| `draft_angle` | 1.5 → 0.5 | 46011.98 → 46075.03 | 15 → 15 | — | ✅ |
| `boss_diameter` | 6 → 10 | 46011.98 → 46414.10 | 15 → 15 | — | ✅ |
| `boss_hole_diameter` | 3 → 5 | 46011.98 → 45911.44 | 15 → 15 | — | ✅ |
| `boss_height` | 8 → 14 | 46011.98 → 46139.21 | 15 → 15 | — | ✅ |
| **`closure_type`** | **lip → screw** | **46011.98 → 46011.98** | **15 → 15** | **—** | **按设计不驱动几何** |

### 修复前(boss 不在订货码里)

| 参数 | 改动 | 体积 | 生效 |
| --- | --- | --- | --- |
| `boss_diameter` | 6 → 10 | 46011.98 → 46011.98 | ❌ |
| `boss_hole_diameter` | 3 → 5 | 46011.98 → 46011.98 | ❌ |
| `boss_height` | 8 → 14 | 46011.98 → 46011.98 | ❌ |

修复即把这三个参数加入 `pattern`,模板模型一行未改。

### 一个连带发现:改 link 参数会撞上引擎的几何校验

用 `component.set_link_parameters` 逐个改 boss 参数时,引擎拒绝过一次:

```
invalid parameters for `component.update_links`: with the link's parameters the part
fails to build: the boss hole must fit inside the boss
```

即「底孔必须装得进螺柱」是一条真实的几何约束,`generator.insert` 路径也会执行它。
所以 `boss_hole_diameter` 的合法区间实际上还受 `boss_diameter` 约束,不只是
`generator.toml` 里写的 1.5–8 mm。`parameters.validate` 只做区间检查,这条跨参数
约束留给引擎报错——报错会作为 `invalid_parameters` 原样返回,不会写进记录。

---

## 3. 阈值:每族一个,不共用

| 部件族 | `x-min-draft-deg` | 依据 |
| --- | --- | --- |
| `bracket` | 1.0 | 浅腔,脱模容易 |
| `housing` | 1.5 | 深腔 + 螺柱,脱模阻力大 |

这两个数**必须不同**,否则「换族」这件事在 DFM 上会静默失效——而 #13 的验收项之一
正是「切换部件族时不串用另一族的参数或阈值」。

差异可见性:拔模角填 **1.2°** 时,支架合格(下限 1.0)、外壳不合格(下限 1.5)。
这是 `test_the_same_draft_value_can_pass_one_family_and_fail_the_other` 钉住的行为。

> 为什么不设成 2.0?因为外壳模板自己的默认值就是 1.5°(`ENC-100-60-35-W2.5-D1.5`,
> 也是本族基准体积 46011.98 mm³ 的来源)。把阈值设到 2.0 会让**模板默认件违反本族自己
> 的规则**——一个刚打开就违规的设计,是配置错误而不是设计发现。1.5° 是「正好在下限上」
> 的诚实取值;真要更严,应先改模板默认值,再改阈值。

实现在 `template.py` 的 `_min_draft_deg`:读 `generator.toml` 的 `x-min-draft-deg`,
**缺失即拒绝加载**,不回退到任何默认值。`x-` 前缀是 `generator/2` 格式唯一允许的
自定义键空间(其余未知键都会被引擎拒绝,已实测:`unknown field \`min_draft_angle\`,
expected one of \`format\`, \`id\`, ...`),所以自定义工艺假设只能放这里。

---

## 4. 这份文档怎么保持诚实

`server/tests/test_parameter_effectiveness.py` 是这份表格的可执行版本:

* `test_each_live_parameter_changes_the_built_geometry` — 逐参数改值并断言体积/包络变化;
* `test_no_parameter_is_inert_without_being_written_down` — 每个声明参数必须在
  「已证明有效」「按设计惰性」「已记录缺陷」三者之一,新参数漏掉就失败;
* `test_each_live_parameter_is_named_in_the_order_code` — 有效的参数必须出现在订货码里,
  防止再出现「声明了但 insert 忽略」;
* `test_the_known_bracket_defect_behaves_as_documented` — 把缺陷的当前行为钉住,
  修好时会失败,提醒更新本表。

新增一个参数时,这三条会一起逼你把话说清楚,而不是让它悄悄惰性。
