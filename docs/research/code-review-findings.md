# code review 结论:MVP 实现不能合入 main

日期:2026-12-07。审查对象:`spec/mvp-implementation` @ `78fdeec` vs `main`。
审查方式:静态阅读 + 真实引擎(solidcraft 0.56.0)端到端复现。

## 结论

**不能合入 main。** 三个 P0 会「错得很安静」,且已独立复现。

## 已独立复现的问题

### P0-3 并发写入产生重复 sequence(已复现)

```
两个并发参数编辑 → 都返回 200 / revision=2
日志 sequences: [1, 2, 2]
```

根因:`intent._next_sequence` 是「读文件数行数 + 1」,`append_entry` 才真正写。**全仓没有任何锁。** 两个请求都读到「当前 1 行」,都拿 `sequence=2`。

后果(审查报告实测):`_applied_changes` 用 `by_sequence` 做 dict,重复 key 后一个覆盖前一个;`applied.remove(target)` 会把两条一起摘掉。撤销/重做/回放全部错位,且无任何报错。

前端有 `queue` 串行化,但只覆盖单标签页。多标签页、两个浏览器、脚本客户端都会触发。ADR-0008 明确把「两条通道几乎同时改」当正规场景,所以后端必须守住。

### P0-1 回放记录层变更时绑到最新几何(根因已确认)

`replay` 路由把**完整** `entries` 传给 `_settle`,`_settle` 里 `_newest_built_entry(paths, entries)` 从全部行里找最新 GLB——**不知道当前回放到第几行**。

审查报告复现:回放第 2 行(只改拔模,记录层变更)时,返回的模型是第 3 行的 `design-0003.glb`(壁厚 5mm,体积 77863.56),但参数写着 `wall 2.5mm`、体积写着 `41717.63`。三个字段互相矛盾,而 `pending` 提示读起来像是合理说明。

违反 ADR-0015(某位置可复现该位置完整状态)与 ADR-0013(禁止把旧几何当当前展示)。

现有测试 `test_replaying_a_record_tier_line_serves_its_own_numbers` 只断言参数与 violations,**没断言 `glb_url`/`volume_mm3` 属于该位置**,所以没抓到。

### P0-2 材料变更凭空造出 `design-NNNN.glb`(未独立复现,逻辑成立)

`set_material` 拿 head 行重新 `_derive_entry`,而文件按 `sequence=entry.sequence` 命名。当 head 是记录层变更(没有自己的 GLB)时,会写出 `design-0002.glb`,但记录第 2 行从未构建过、其 quality 明写 `measured_at: 1`。

后果:同一 revision、同一 URL 出现两套体积(41746.31 vs 41717.63);交付物报告体积来自记录、随附 STEP 却是另一份几何。

### P0-4 失败的构建在 `derived/` 留孤儿几何(未独立复现,逻辑成立)

`derive_parameters` 先导出 GLB 再导出 STEP。若 STEP 失败,GLB 已落盘但这行不会 append。`_newest_built_entry` 只看 `.glb` 是否存在,于是孤儿被当成「最新已构建」。

### 四个 P0 的共同根因

**「哪一版的几何属于哪一行」是靠扫 `derived/` 目录的文件名推断的,而不是靠记录行本身携带的事实。**

修法方向也统一:给几何加显式的行归属(文件名含确认过的行号 + 行内记录 `glb`/`step` 的产出标记),并让 `_settle` 接受一个上界而不是「最新」。

## P1(会错但能发现)

| # | 问题 |
| --- | --- |
| P1-1 | `GET /api/records/{id}` 对几何变更 head 每次都重建并重写文件;引擎挂了连读设计都不行 |
| P1-2 | 导出 STEP 总是最新构建那一版,与回放位置无关;文件名还明写 `design-0002` |
| P1-3 | `_settle_for_delivery` 的 read 分支不检查文件存在,缺失时裸抛 `FileNotFoundError` → 500 |
| P1-4 | 无限大密度被接受,`rfq.json` 落盘 `Infinity`(非标准 JSON) |
| P1-5 | `unmet-requirements` CSV 缺防公式注入 |

## 结构问题(来自另一份审查)

| # | 问题 | 已验证 |
| --- | --- | --- |
| S-1 | `main.py` 五条写路径各自手抄同一段 6 步流程,含不能破的时序约束 | — |
| S-2 | 拔模修正建议两份实现,措辞不同(`record_tier._with_fix` vs `fixes._draft_fix`) | — |
| S-3 | 通道名四份表、规则 tier 两份表 | — |
| S-4 | 三套数字解析语法,同一字符串两边结论不同 | — |
| S-5 | `main.ts` 2096 行、`main.py` 1612 行 | ✅ |
| S-6 | ruff **51 个 error** 未进 CI 门槛 | ✅ |
| S-7 | `template.py:240` 用了未导入的 `Any`(F821) | ✅ |
| S-8 | `main.ts:947` 密度框注释与实现不符,写死 `disabled = false` | ✅ |
| S-9 | 术语漂移:GLOSSARY「未定稿说明」vs 代码/ADR「设计说明」 | — |

## 已确认没有问题

- 意图记录**没有任何**重写/截断路径(全文只有 `append_entry` 的单个 `O_APPEND` 写)
- `preview` 的路径遍历防护有效(实测 `../../rfq.json` 全 404)
- `nlmap.interpret` 对 LLM 输出的校验完备:非 dict/缺 changes/非字符串/未知参数/越界值五道关卡都在,拒绝时不做部分应用
- `fixes._probe` 的 `dry_run` 失败返回 `None` 是正确设计
- 后端无循环依赖,依赖单向;`record_tier` 确实不 import 引擎
- 前端 12 个纯状态模块质量高,159 个测试基本都在测决策而非 DOM

## 修复顺序建议

**P0(必须,阻塞合入)**
1. P0-3 加进程级锁(每 record 一把),把 `read_changes → prepare → derive → append` 整段包住
2. P0-1 给 `_settle`/`_derive_head` 加回放上界参数,owner 只从 `entries[:position]` 取
3. P0-2 材料变更不产生任何 GLB(BOM 只是 `volume × density`)
4. P0-4 先导出到临时目录,全部成功后原子 rename;或 `.glb` 作为最后一步

**P1(紧随其后)**
5. P1-1 read 路径不重建
6. P1-4 `math.isfinite` + `allow_nan=False`
7. P1-3 缺文件报 `CORRUPT_RECORD` 而非裸异常

**回归测试(必须补)**
- 回放位置 N 的 `glb_url` 必须指向 `design-{<=N}`
- 并发两个写请求,sequence 必须唯一且单调
- 构建失败后 `derived/` 的残迹不得被下一次变更引用
- 材料变更后同一 revision 只有一个体积
