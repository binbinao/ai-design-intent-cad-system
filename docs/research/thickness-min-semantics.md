# `inspect.thickness` 的 `min` 度量口径(实测确认)

日期:2026-12-06。引擎:solidcraft-cli 0.56.0。对应 ticket #10(issue #10),关闭 spec 「进入实现前必须先闭合的事项」中「`inspect.thickness` 的 `min` 参数度量口径(射线距离还是球体直径)」一条。

## 结论

`min` 是**比较阈值**,它比较的量是**单侧壁距**:从 body 显示网格上的一点,沿该面**内向法向**射线射到对面的**精确面**,取这段距离。**不是**球体直径。

`min` 只影响 `below_min` 计数,不影响报告里的 `thinnest` / `thickest` 数值——后者是绝对值,换 `min` 不会动。

## 三条独立读数

复现件:`ENC-100-60-35-W2.5-D1.5`(`cavity 100×60×35`,壁 2.5,拔模 1.5,boss Ø6 / 孔 Ø3 / 高 8)。

### 1. 与 `inspect.measure` 对同一个缝隙互相印证

boss 是两根同轴圆柱:外壁 r = 3.0,孔 r = 1.5,所以环壁 = 1.5 mm。

| 命令 | 结果 |
| --- | --- |
| `inspect.thickness {"min":"2 mm"}` | `thinnest.thickness = 1.4999999999999967`(face 11,即 boss 外壁圆柱) |
| `inspect.measure` 取 face 11 与 face 14 距离 | `distance_mm = 1.4999999999999958` |

两个命令对同一个缝隙给出同一个数到 1e-14。若 `min` 度量的是球径,`thickness` 会是 3.0(直径)而不是 1.5。

### 2. `thickest = 105.0` 排除了球体假设

同一份报告:

```json
"thickest": {"face": 2, "point": [0,0,0], "thickness": 105.0}
```

件的外廓是 105 × 65 × 37.5 mm,壁厚 2.5 mm。**没有任何直径 105 mm 的球能装进一个 2.5 mm 的壳**。而沿 −x 外壁的内向法向射线会穿过开口腔体打到 +x 壁,单侧距离正好是 105 mm。所以这是法向弦长,不是内切球直径。

### 3. `min` 是阈值而非测量参数

同一件、同一几何,只改 `min`:

| `min` | `below_min` | `measured` | `thinnest.thickness` |
| --- | --- | --- | --- |
| 2.5 mm | 202 | 396 | 1.4999999999999967 |
| 2 mm | 198 | 396 | 1.4999999999999967 |
| 1.75 mm | 198 | 396 | 1.4999999999999967 |
| 1.5 mm | 36 | 396 | 1.4999999999999967 |

`thinnest` 恒定,只有 `below_min` 变。`min` 参与的是比较,不参与测量。

顺带一个有用的事实:拐角内偏移让 2.5 mm 的壁在直角拐角变薄到约 1.5 mm,这正是 198/396 的来源——见 `generator-packages-verification.md` 第五节。

## 对阈值设定的影响

`MIN_WALL_MM = 2.0` 的含义是「两毫米的壁」,不是「直径 2 mm 的球」。因此:

- 1.5 mm 的真实壁读作 1.5 mm,不会被误放大成 3 mm;
- 汽车电子件外壳用 2 mm 阈值时,标称 2.5 mm 的壁在 boss 环与拐角处会报违规——这是真实几何,不是口径偏移;
- 若将来把阈值改成「局部最薄允许值」,数值可直接沿用,无需按 2 倍换算。

## 实现落点

- `server/app/dfm.py` 模块文档记录了本节结论,`check_wall_thickness` 用引擎给的 `min` 值作为 `threshold`、用 `thinnest.thickness` 作为 `actual`,两数同源于一次调用。
- 对照测试:`server/tests/test_dfm_wall_thickness.py`,断言 `below_min == 198`、`measured == 396`、`actual ≈ 1.4999` 且 `actual ≠ 2.5`(后者证明数字来自几何而非记录里的参数)。

## 仍未验证

| 项 | 原因 |
| --- | --- |
| `max` 参数的口径 | 本次只用 `min`;`max` 按同一份命令说明应为同一度量的上限,未单独实测 |
| `unmeasured: 6` 是哪 6 个点 | 未追查;不影响违规判定,`measured` 已排除它们 |
| 非平面/非圆柱面(spline、torus)上的法向定义 | 两个模板件只产生平面与圆柱面 |
