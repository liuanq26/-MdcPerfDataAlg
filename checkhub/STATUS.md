# checkhub 实施状态（2026-12-03）

工作目录：`$HOME/mdc/checkhub`（登录 `lxlogin.ihep.ac.cn`，用户 `USER`）

## 已完成

| 阶段 | 内容 | 状态 |
|---|---|---|
| P0 | 目录骨架、`checkhub` 入口、`config/hub.yaml`、marker/discover/params | ✅ |
| P1 | exporter：noise 50 run、oldcal 2 run、`public/index.json` | ✅ |
| P2 | shim/trigger/scheduler/daemon，sandbox 演示 + `--dry-run` | ✅（真实 .exe 已装 shim） |
| P3 | publisher：`dir` + `git` 提交到 `state/site` | ✅（未 push） |
| P4 | 站点补丁（`?load` 字符串、真实日期）应用到 `state/site` | ✅（未推线上） |

## 代码

```
checkhub                 入口（python3 -m checkhub）
lib/checkhub/            cli config marker discover params rundb runner
                         exporter publisher shim trigger scheduler daemon serve util
tests/test_core.py       无依赖自测（marker/params/yaml/rundb/exporter）
config/hub.yaml          受管包、发布 profile、调度参数
patches/apply_site_patches.py + 0001-site-dates-and-load.patch
sandbox/                 oldcal_check / noise_check 的副本（shim 演示用）
```

自测：

```bash
PYTHONPATH=lib python3 tests/test_core.py     # all ok
./checkhub verify                             # 数据集完整性
```

daemon 单轮演练（不提交、不收集）：

```bash
./checkhub daemon run --once --dry-run
```

## 验收记录（2026-12-03 18:0x）

```
PYTHONPATH=lib python3 tests/test_core.py   -> all ok
./checkhub verify
  data          50 run(s) 95970..96020  check 50  dates 50  1453.9 KB
  data-oldcal    2 run(s) 94207..94208  check 2  dates 2  84.4 KB
  verify: ok
./checkhub daemon run --once --dry-run      -> 处理 1 个触发，collect-queued，rc=0
```

## 收集命令（重要）

- noise：`noise_check.exe --steps wait,collect,check --no-ask <dates>`
  （必须先 `wait` 写 `bosslog_ok`，否则 collect 会全部 skip）
- oldcal：`oldcal_check.exe <dates>`

## 性能备注

scratchfs 的 fsync 很慢，逐条写 run_dates 会让 `trigger --process` 卡在 D 状态；
已改成：WAL + `synchronous=NORMAL` + 一条 `executemany` 事务写整天 run。
实测 2 个触发处理 6.3 秒。

## 数据

- `public/data`：noise 95970–96020（50 个 run，缺 95985；hist 目录里还有 96449 已按窗口裁掉），
  日期全部 `261101`，约 1.5 MB。
- `public/data-oldcal`：94207–94208，日期 `260918`，19 个直方图 + `reference`（两个 run 都 `FAIL`）。
- `public/index.json`：两个数据集的目录。

manifest 里新增：`env=test`、`dates`、`dateRanges`、`params`、`packages`、`pages`、`checkhub=true`。

## 站点仓库（state/site）

- 基线 `c15e5c0`，两个本地提交：
  - `bd3b61b` data/（50 run + manifest + index）
  - `4957a10` data-oldcal/
- 工作区另有未提交补丁：`assets/shared.js`、`dist/assets/shared.js`、`tools/root2json.py`
  （TFolder 支持 + `?load` 字符串 + `manifest.dates`），已保存为
  `patches/0001-site-dates-and-load.patch`。

## 尚未做（需要你确认）

1. **push 到 GitHub Pages**：deploy key 已生成（`state/gitkey/checkhub_deploy.pub`），
   把公钥加到仓库 Deploy keys（Allow write）后即可 `./checkhub publish --push`：


   push 前确认 94207/94208 + 95970–96020 作为测试数据公开没问题。
   当前状态：`git@github.com: Permission denied (publickey)`，线上 `data/manifest.json` 仍是 404。
2. ~~真实 shim~~：已装到 `$HOME/mdc/{oldcal_check,noise_check}` 的 `.exe` 上
   （`.exe.real` 是原入口，`./checkhub shim remove --pkg X` 可还原）。
3. **生产 profile**：内网 webroot（rsync 目标）还没给，暂不需要。

## shim 现状

| 包 | 入口 | 包装 |
|---|---|---|
| oldcal | `$HOME/mdc/oldcal_check/oldcal_check.exe` | ✅ shim → `.exe.real` |
| noise | `$HOME/mdc/noise_check/noise_check.exe` | ✅ shim → `.exe.real` |

手动跑任意一个入口都会写触发文件到 `state/triggers/`；daemon 开着才会自动提交/收集。

## 代码副本（plan 风险项）

`./checkhub backup` 把代码（`checkhub lib config patches tests tools README STATUS`）
复制到 `$HOME/mdc/checkhub`（39 KB），副本里 `tests/test_core.py` 和
`discover` 都能独立跑通。`/scratchfs2` 出问题时用这份。

## v2：集群预计算（2026-12-03 20:2x）

页面不再在浏览器里拟合/判异；`export` 现在是
`root2json.py → analyze2json.py`（node 跑页面同一份 `core.js`）→ `public/data*`：

- 每 run：`<run>.json` 带 `analysis{values,flags,fits}`、`judgment`、`advice`
- 数据集：`manifest.analysis{config,bands,byRun,summary}`
- 三个派生 JSON：`params.json`（实际参数）、`results.json`（检查结果）、`plots.json`（9 张图的数据）

网页参数（m / n / min_runs / min_rel_band）的闭环：

```bash
./checkhub run --pkg noise --date 261101 --m 200 --n 1.0 --minruns 5 --band 0.01
# 写进包 Parameter.txt -> 跑 wait/collect/check -> 导出 v2 -> 还原 Parameter.txt
```

实跑（走 IPv6，2026-12-03 20:28）：

| 数据集 | run | v2 结论 |
|---|---|---|
| noise 95970–96020 | 50 | ok 0 / warn 23 / bad 27 |
| oldcal 94207–94208 | 2 | ok 0 / bad 2 |

`./checkhub verify` 通过；站点 clone 已提交 `9a127e5`（页面 v2）和 `4645435`（v2 数据），
`serve.py` 下 `data/plots.json|results.json|params.json` 均 200。

## 速查
```bash
cd $HOME/mdc/checkhub
./checkhub doctor
./checkhub discover
./checkhub export --pkg noise --from 95970 --to 96020 --index
./checkhub publish --dry-run
./checkhub publish                 # 本地提交；加 --push 才推
./checkhub daemon start|status|stop
./checkhub trigger --pkg noise --date 261101 --dry-run --process
./checkhub serve --port 8899 --root state/site
```

## 已知问题

- ~~noise collect 收不到产物~~：已确认必须 `wait` → `collect`，中枢的 collect 命令是
  `--steps wait,collect,check --no-ask`，已实测跑通。
- `oldcal_check` 的两个 run 本身 `FAIL`（`HPCMS entries=1` 退化），导出的 reference 就是差的，
  不是导出问题。
- PyROOT 导出较慢（51 run ≈ 9 分钟），后续可加缓存或只导出新增 run。

## noise_check 检查跑通（2026-12-03 18:11）

第一次 `--force --steps collect,check` 失败在链接：

```
/usr/lib64/root/libImt.so: undefined reference to `tbb::interface9::global_control::active_value(int)'
```

原因：`noise_check/config/default.yaml` 的 `check.lib_dir` 指向 LCG_84 的老 TBB（CentOS7 时代），
而本机 ROOT 6.40 是拿系统 TBB 编译的。把 `lib_dir` 置空（用 `/usr/lib64/libtbb.so`）后：

- `plot_pdf` 编译成功
- `noise_95970_96020.pdf`（21 KB，50 run）
- `noiseResults.txt`（450 个量值）
- `reports/noise_261101_261101.pdf` + `anomaly_261101.txt/.pdf`（occStp 若干 run 越界）

备份在 `$HOME/mdc/noise_check/config/default.yaml.bak-20261203181113`，要回退直接覆盖回去。
