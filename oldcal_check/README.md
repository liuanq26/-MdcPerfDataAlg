# MPD oldcal-check

<!-- checkhub:v1
name      = oldcal
title     = MDC 旧刻度检查
submit    = oldcal_submit.exe
check     = oldcal_check.exe
result    = ../result
hist      = hist
params    = Parameter.txt
config    = config/default.yaml
results   = fitResults.txt|block5
plot_bin  = plot/check_pdf
trigger   = submit,check
delay_min = 120
page = 1:reso|Spatial resolution
page = 2:pcms|sigmaP (MeV/c)
page = 3:pmean|P mean (GeV/c)
page = 4:ppos|e+/e- momentum
page = 5:bbeffRec|MDC rec efficiency
page = 6:effDet2|Hit efficiency (step/outer)
page = 7:z0|z0 (mm)
-->

BESIII MDC calibration check，拆成两个独立、无状态的入口：一个提交作业，一个检查。
不再有状态库（`.state/state.db`），流程每一步都只读写 `result/` 目录，可随时重跑、不会卡在
「步骤已 done 但日期目录被删」的静默跳过上。

```bash
./oldcal_submit.exe 260918             # 提交：生成 rec<run>.txt 并 boss.condor 提交
./oldcal_submit.exe 260918 260920      # 提交一段日期
./oldcal_check.exe  260918             # 检查：collect + check + report
./oldcal_check.exe  260918 260920      # 检查一段日期
```

## 两个入口

### `oldcal_submit.exe` —— 提交作业

```
discover runs → meta → genjob → submit
```

- 每次**强制重提**：重新生成 `rec<run>.txt` 并提交，不判断是否已提交过。
- 提交前打印计划并确认 `submit N job(s)? [y/N]`，默认 no；`--yes` / `-y` 跳过，无终端时拒绝并提示加 `--yes`。
- `meta`（查 run 库拿 BPR/BER/events）只打印给人看，查不到不阻断提交。

### `oldcal_check.exe` —— 检查

```
collect → check → report
```

- `collect`：逐 run 看 bosslog 是否正常结束（`Application Manager Terminated successfully` 且无 `FATAL`），
  核对并把 `hist/`、`ntuple/` 产物搬运到位；没结束的 run 记 `not finished yet` 跳过。
- `check`：编译并运行 `check_pdf`，然后读 `result/plot/fitResults.txt` 做均值±nσ 判异常。
- `report`：合并 `plot/` 里各段 PDF，写 `reports/mdc_<from>_<to>.pdf` 与 `reports/anomaly_<date>.txt/.pdf`。

### 历史统计（关键）

`check_pdf.cpp` 用 `ios::app` 把每个 run 的结果**追加**到 `result/plot/fitResults.txt`，并且每次
启动先读它跳过已处理的 run。所以「前 m 个 run 的统计」直接由这份累积文件重建，不再需要状态库。

## 目录结构

```
oldcal_check/                  软件包
  oldcal_submit.exe            提交入口
  oldcal_check.exe             检查入口
  Parameter.txt               物理阈值
  config/default.yaml
  lib/oldcal_check/           代码
  templates/rec.txt.j2        作业模板
  templates/Config4Revise.json
  check/check_pdf.cpp         取数程序（首次 check 时编译）

<result>/                     --result 指定的结果根目录
  <date>/                     rec<run>.txt、.bosslog、.submit.log
  hist/                       hist<run>.root（必需）
  ntuple/                     xtNtuple<run>.root（可选）
  plot/                       check_pdf 二进制、fitResults.txt、noise_<min>_<max>.pdf
  reports/                    mdc_<from>_<to>.pdf、anomaly_<date>.txt/.pdf
  logs/                       日志（run.log、<date>.log、compile/check/report 日志）
```

结果目录默认 `../result`（软件包同级），可用 `--result` 或 `paths.result` 改。结果目录必须在共享
文件系统上（`/besfs*`、`/workfs*`、`/scratchfs*`），因为计算节点直接写 `hist/`、`ntuple/`。

## 运行

两个入口都通过 `.exe` 跑；BOSS 环境会把 `PYTHONPATH` 指向 python2.7 的库，launcher 给 python3
换成自己的 `lib`，并把原值通过 `MDC_ORIG_PYTHONPATH` 还给子进程（`boss.condor`、ROOT 仍拿到完整
BOSS 环境）。兼容 CentOS7 + Python3.6（无 dataclass / `from __future__ annotations` /
`capture_output` / SQL UPSERT）；PyYAML、reportlab 可选。

## 已知问题（与结构无关，会阻断端到端）

作业本身仍在失败：`RawDataInputSvc FATAL ... invalid json` / `ApplicationMgr FATAL Error
initializing JobOptionsSvc` / `boss.exe: Command not found`。需单独定位 `templates/rec.txt.j2`
里 `MdcCalibAlg → MdcPerfDataAlg`、`Config4Revise` 本地化、`$ESTIMEALGROOT` include 这三处。
