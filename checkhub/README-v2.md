# v2 数据流：集群算，网页画

本目录是 `Desktop\checksystem\BESIII-MDC-Check-20261203\mdc-check` 的副本，
只加了「预计算」这一层，页面结构与样式没有改动。

## 以前 / 现在

| | 以前（v1） | 现在（v2） |
|---|---|---|
| 数据 | `manifest.json` + `<run>.json`（直方图） | 同上，另加每 run 的 `analysis/judgment/advice` |
| 拟合 / 硬阈值 / 历史带 / 判异 | 浏览器里 `core.js` 现算 | **集群**用同一份 `core.js`（node）算好写进 JSON |
| 网页职责 | 计算 + 绘图 | **只绘图**（趋势 SVG、色带、结论文字） |

`manifest.analysis` 里带：`config`（m/n/minRuns/minRelBand/enabled）、
`bands`（每个量每个 run 的 mean/±nσ/status/dev）、`byRun`（values/errors 轻量副本）、
`summary`（ok/warn/bad 计数）。

## 集群侧怎么生成

```bash
# 1) ROOT -> v1 直方图 JSON（原有工具，不动）
python3 tools/root2json.py --indir <result>/hist --range 95970-96020 --outdir data

# 2) v1 -> v2 预计算（本仓库新增）
python3 tools/analyze2json.py --indir data --outdir data-v2 --check 95970-96020

# 参数默认取 manifest.params（checkhub 会写进 manifest），也可显式指定
python3 tools/analyze2json.py --indir data --outdir data-v2 --m 200 --n 1.0 --minruns 5 --band 0.01
```

`analyze2json.py` 只是 `analyze-node.js` 的包装：它用 **node 加载 `assets/core.js`**，
和浏览器跑的是同一份物理代码，所以结果逐位一致，不存在“两份实现”。

## checkhub 里的一键链路（网页参数 → 集群计算 → 三份 JSON）

```bash
# 网页传来的 m/n/min_runs/min_rel_band 写进包 Parameter.txt，
# 跑检查，导出 v2（params.json / results.json / plots.json），最后还原 Parameter.txt
./checkhub run --pkg noise --date 261101 --m 200 --n 1.0 --minruns 5 --band 0.01

# 只导出（不跑检查）
./checkhub export --pkg noise --from 95970 --to 96020 --m 200 --n 1.0 --index

# 发布到站点 clone（--push 需要 deploy key）
./checkhub publish --push
```

## 三份 JSON

| 文件 | 内容 |
|---|---|
| `params.json` | 实际使用的 m / n / minRuns / minRelBand、启用的量、包名、日期范围 |
| `results.json` | 每 run 的 values / errors / flags / judgment / advice + summary |
| `plots.json` | 图定义（9 张：calib 7 + noise 2）+ 每个系列的 `[run, value, err, low, high, status]` 点 |

`manifest.json` 仍然保留 `analysis.bands/byRun/summary` 供旧逻辑兼容。

## 网页侧

`assets/shared.js` 两处小改：

1. `normalizeRun()` 保留 `analysis / judgment / advice`；
2. `analyze()` 先看 `ds.manifest.analysis`：有就直接拼出 `state.analysis`（不打拟合），
   没有就退回原来的浏览器计算（演示数据、旧 v1 数据仍然可用）。

因此页面 HTML/CSS、`core.js`、`charts.js`、`page-*.js` 都不用改，风格完全一致。

## 验证

```bash
# 无浏览器、用真实 shared.js 跑通数据链
node tools/test-page-v2.js data-v2
# v2 ok: runs=9 check=2 precomputed=true report=… chars
# all page-v2 assertions passed
```

`tools/test-v2.js` 另外检查 v2 字段完整性（每个 checkRun 都有 values/judgment/bands）。

## 还没有做的

- 把 `analyze2json` 接进 checkhub 的 `exporter`（root2json → analyze2json → publish）；
- 集群上真实数据的试跑（需要 SSH，当前 IPv4 被封、走 IPv6）；
- 如果你要的是“集群直接出 PNG/PDF 图片、网页贴图”，那是另一条路（页面就不再是 SVG 绘图）。
