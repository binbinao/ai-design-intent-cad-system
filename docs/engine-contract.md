# 引擎契约与版本守卫

对应 ADR-0009。这里描述的是 `tests/contract/` 这一组测试怎么保护「我们依赖的引擎行为」,以及升级引擎时该怎么做。

## 为什么要有它

solidcraft 是 0.x,官方明言命令 schema 与 CAD 结果不跨 release 锁定。实测量级的漂移已经发生过:同一天 release 的 0.55.0 web 构建只有 1062 个命令,且没有 `inspect.thickness`,而 0.56.0 CLI 是 1078 个。

这类漂移不会报错——它只会让某次推导出来的重量悄悄变了。所以把它变成 CI 上的红灯,而不是几个月后的一次「结果怎么不对」。

这是 spec 里唯一允许写实现耦合测试的地方:它测的正是外部契约(命令 ID 集合与关键命令的参数声明),要防的就是版本漂移。

## 三件事

| 守卫 | 位置 | 它挡什么 |
| --- | --- | --- |
| 版本严格相等 | `test_engine_version_guard.py` | 实际引擎不是锁定的那个版本 |
| 命令面 | `test_engine_command_surface.py` | 命令总数、ID 集合、enabled/disabled 划分变了 |
| 关键命令参数声明 | `test_engine_key_command_schema.py` | 我们依赖的命令参数文本变了或命令没了 |

关键命令清单(`tests/contract/engine_contract/snapshot_writer.py` 的 `KEY_COMMANDS`):`generator.insert`、`generator.check`、`generator.parse`、`inspect.thickness`、`inspect.measure`、`inspect.parameter_variants`、`inspect.draft`、`solid.draft`、`solid.shell`、`plastic.boss`、`model.faces`、`file.export`、`parameters.change`、`component.set_link_parameters`。

同一份清单在 `tests/contract/test_engine_key_command_schema.py` 的 `REQUIRED_COMMANDS` 里独立再写一遍(不 import),这样从快照里悄悄摘掉一条命令会让测试失败,而不是让覆盖面静默缩水。

另外 `mcp_only_tools` 记下 `batch`、`body_topology`、`measure` 这三个只在 MCP 侧成立的名字。它们不是 CLI 命令 ID,快照把这个不对称固定住,免得将来某次改名静默打破推导器的命令映射。

## 版本守卫为什么不信 `pip`

ADR-0009 实测过:solidcraft 的 Python 包在定位 CLI 时接受 PATH 上「同一 minor 或更新」的二进制。所以 `pip install solidcraft==0.56.0` 不构成任何保证。

守卫因此做两件事:

1. 要求 `SOLIDCRAFT_CLI` 是**绝对路径**——裸名字等于把选择权交给 PATH,而这正是要堵的那个洞。
2. 直接问二进制自身:`<SOLIDCRAFT_CLI> --version`,与快照的 `locked_version` **严格相等**比较(不是 `>=`)。

失败信息同时给出锁定版本、实际版本与二进制路径。

`tests/contract/fixtures/fake-solidcraft-cli` 是一个假二进制,只回答 `--version` 和 `commands`,用来在测试里模拟「换个版本」「换个命令集」。把它塞给 `SOLIDCRAFT_CLI` 就能看到守卫失败:

```
SOLIDCRAFT_CLI=$PWD/tests/contract/fixtures/fake-solidcraft-cli \
FAKE_ENGINE_VERSION=0.55.0 \
python -m pytest tests/contract/test_engine_version_guard.py
```

## 快照里有什么

`tests/contract/snapshots/engine-contract.json`,一个文件:

- `locked_version` —— 锁定版本,版本守卫与它比
- `command_surface` —— 命令总数、enabled/disabled 计数、排序后的命令 ID(逐行一个,便于 diff)、disabled ID
- `key_commands` —— 关键命令的 `enabled` 与 `params`(引擎返回的参数声明文本,原样保存;它不是 JSON Schema,是散文式声明)
- `mcp_only_tools` —— 只在 MCP 侧成立的名字

故意没存全部 1078 个命令的完整参数:那会让快照失去可读性,而漂移哨兵的价值来自「数字 + ID 集合 + 我们真正用的那几个命令」。

## 跑它

```
python -m pip install -r tests/contract/requirements.txt
python -m pytest tests/contract -v
```

`SOLIDCRAFT_CLI` 从环境变量读,读不到则回落到仓库根的 `.env`。没有配置二进制时测试会 skip;CI 里把 `ENGINE_CONTRACT_REQUIRE_ENGINE=1` 打开,于是 skip 变成硬失败——不能让「没配引擎」伪装成通过。

## 升级引擎

升级是显式动作,不是顺手为之:

1. 装好新二进制,用绝对路径指过去。
2. 重新生成快照:

   ```
   SOLIDCRAFT_CLI=/abs/path/to/new/solidcraft-cli \
   python tests/contract/regenerate_contract_snapshot.py --accept-version-change
   ```

   不带 `--accept-version-change` 时,只要版本号变了脚本就拒绝并退出 2,且不碰文件——环境里悄悄换了二进制不会顺手把快照改掉。

3. 读 diff。脚本会先打印一份摘要(版本变化、命令总数变化、增删的命令、参数变化的命令),然后 `git diff` 看具体行。
4. 同步 `.env.example` 的 `SOLIDCRAFT_VERSION`(有测试盯着这两处必须一致)。

快照的渲染是确定性的(排序、固定键序、逐行 ID),所以同版本重新生成不产生任何 diff;一次真实升级的 diff 是「几行数字 + 增删的 ID + 变化的那几条参数文本」。

## CI

`.github/workflows/engine-contract.yml`:先校验 workflow 里的 `SOLIDCRAFT_VERSION` 与快照的 `locked_version` 一致,再按精确版本下载 `solidcraft-cli-<version>-linux-x86_64.tar.gz`、用 `SHA256SUMS.txt` 校验、跑 `tests/contract`。失败时打印「如果是有意的升级就重生成并 review diff」的提示。

## 不在这一组测试里

- 几何正确性(命令跑出来的体积对不对)——那是推导器接缝 A 的测试。
- 应用启动时的版本拒绝逻辑。守卫目前住在 `tests/contract/engine_contract/`,不依赖任何第三方包,可以直接被应用层复用;接线是骨架 ticket 的事。
