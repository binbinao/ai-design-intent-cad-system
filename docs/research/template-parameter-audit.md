=== 结论:hole_inset 惰性的根因与修复方向

## 实测事实(2026-12-06)

对 `generators/bracket` 逐参数验证(`generator.insert` + `set_link_parameters` + `measure`):

| 参数 | 改动 | 体积 | 面数 | 是否生效 |
| --- | --- | --- | --- | --- |
| `length` | 120→240 | 41717.6 → 76217.6 | 15→15 | ✅ |
| `width` | 60→100 | 41717.6 → 59215.3 | 15→15 | ✅ |
| `height` | 30→50 | 41717.6 → 59113.8 | 15→15 | ✅ |
| `wall_thickness` | 2.5→4 | 41717.6 → 64020.3 | 15→15 | ✅ |
| `draft_angle` | 1.5→4 | 41717.6 → 41619.6 | 15→15 | ✅ |
| `hole_diameter` | 6→20 | 41717.6 → 38743.7 | 15→27 | ✅ |
| **`hole_inset`** | **12→40** | **41717.6 → 41717.6** | **15→15** | ❌ **惰性** |

**修正 #2 报告中的一处错误**:它说 `hole_diameter` 也是惰性的。实测不成立——`hole_diameter` 改到 20mm 后体积从 41717.6 降到 38743.7,面数从 15 增到 27(孔变大导致阵列孔之间产生新的面)。只有 `hole_inset` 是惰性的。

## 根因

`bracket.sc` 的 `document.json` 里 `Hole1` 特征:

```json
{
  "name": "Hole1",
  "type": "hole",
  "at": ["hole_inset", "hole_inset", "height"],   // 表达式,会跟随参数
  "position": [12.0, 12.0, 30.0],                  // 硬编码的快照值
  "diameter": "hole_diameter"
}
```

引擎重建时使用 `position`(固定点),`at` 的表达式未被重新求值到 `position` 上。阵列的 `spacing1`/`spacing2` 是表达式(`length - 2*hole_inset`)会重算,但**首个孔的位置钉死在 12mm**,所以阵列整体不随 `hole_inset` 移动,体积不变。

## 已尝试但不成立的修复

**尝试 A:删除 `position` 字段**,让引擎只从 `at` 求值。
→ 报错 `design file: missing field 'position'`。`position` 是必填字段。

**尝试 B:把 `position` 也改成表达式数组** `["hole_inset","hole_inset","height"]`。
→ 同样报 `missing field 'position'`。说明引擎的 serde 反序列化不接受数组形式的 `position`,它期望的是固定点 `[f64, f64, f64]`,表达式只能放在 `at` 里。

## 剩余可行方向(未验证)

1. **查 `solid.hole` 的 `position` 是否支持 `references`** —— 引擎文档提到 `solid.hole` 的 `position` 可配 `references: [{edge, distance}]` 让孔"跟随"边。若可行,应在建模板时用 `references` 而非固定坐标。这需要重建模板,不是改 JSON。
2. **重建模板**:用 `solid.hole` 的 `references` 参数重新生成 `bracket.sc`。
3. **或者接受惰性,在 generator.toml 里移除 `hole_inset`** —— 诚实做法:不暴露无效参数。

## 处理决定

**当前状态保留,不在此刻修复。** 理由:

- 这是**模板缺陷**,不是应用代码缺陷。#2/#6/#10 的实现不依赖它。
- 修复需要重建 `.sc` 文件,而 #6 和 #10 的 subagent 正在并行跑,它们可能读这个模板。此刻改会让它们的测试基准漂移。
- `README.md` 已如实记录这个缺口(但描述有误,说 `hole_diameter` 也惰性)。

## 待办

- [ ] 修正 `README.md` 的 "Known template gaps":只有 `hole_inset` 惰性,`hole_diameter` 正常。
- [ ] 用 `solid.hole` 的 `references` 参数重建支架模板,或在 `generator.toml` 中移除 `hole_inset`。
- [ ] 给两个模板补参数有效性对照测试:逐个改参数并断言体积/面数变化,防止再出现惰性参数。
