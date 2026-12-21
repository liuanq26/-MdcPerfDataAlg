# checkhub 使用说明

## 按日期提交两个包

在已加载 BOSS 和 boss.condor 的集群终端，从 checkhub 目录执行。第一行只预览命令，第二行会直接提交，无需逐日确认。

```bash
./checkhub --list 260918 261216 --dry-run
./checkhub --list 260918 261216
```

日期按 20YYMMDD 解析，包含首尾，单日可填两个相同日期。每天依次在包目录运行 `./oldcal_submit.exe YYMMDD --yes` 和 `./noise_check.exe submit YYMMDD --yes`。沿用各包的数据源、输出目录和状态设置。日期不选择 round。示例覆盖 90 天，最多调用 180 次，实际队列作业数取决于各日 Run。预览不扫描 RAW。此命令不限制队列并发，不等待 BOSS 完成，也不收集或发布结果。

调用日志保存在 `state/date-list/YYMMDD-包名.log`。已有调用记录，或包的结果日期目录中已有 rec*.submit.log、rec*.txt.bosslog，会跳过整个包当天的提交。该检查无法识别其他路径的任务或保证部分提交已完整。非零退出、无数据导致的包错误或上次中断需核对，其他日期继续。先检查日志与 hep_q，再决定是否移走对应调用记录。若部分 Run 已投递，勿整日重投。调用成功只表示包返回 0。

合并 RAW 全轮次生产见 [ROUNDS.md](ROUNDS.md)。
## 按日期批量提交

在已加载 BOSS 环境的集群节点，从 checkhub 目录执行。一个日期对应一次检查包调用，包内会为当天各 Run 生成作业。无需输入 Run 号。

~~~bash
# 只读预览，含首尾两天
./checkhub batch plan --pkg noise --dates 261101-261104
# 仅处理指定的两天
./checkhub batch plan --pkg oldcal --dates 261101 261104
# 混合写法，重叠日期自动去重
./checkhub batch plan --pkg noise --dates 261101-261104 261107
~~~

日期格式为 YYMMDD，最多选择 366 个不同日期。预览按天显示 RAW 文件数、作业数和结果目录。缺目录、无匹配输入、已有作业脚本、已有直方图或已有未完成任务的日期整天跳过。部分结果需人工核查，避免整天重投。

~~~bash
./checkhub daemon status
# 确认已有队列也可以运行后，在 BOSS 环境启动一次
./checkhub daemon start
# 按所选日期入队，返回批次号
./checkhub batch submit --pkg noise --dates 261101-261104 --yes
./checkhub batch show --id REQUEST_ID
~~~

提交时重新扫描。返回 queued 表示加入本地队列。守护进程按包逐日投递、等待、检查和导出，单日作业数以预览为准。未启动守护进程时任务保留在队列中。待核查的提交会暂停该包的后续任务。跨天仍在排队的批次不会因为超过保留期被清除。不要同时用 history 或其他入口提交相同数据。

下文的 batch create 是兼容入口，支持同样的日期区间，但遇到缺输入的日期会整体报错。日常批量生产建议用 batch plan 和 batch submit。

历史 Run 批量生产请见 [HISTORY.md](HISTORY.md)。

checkhub 是 MDC 检查包中枢，管理 `noise_check`、`oldcal_check` 的执行、结果导出和网站数据。新版实验流程支持**一次请求多个明确日期**，由 daemon 调用原包的 BOSS 提交流程，再收集 ROOT 产物、运行原检查程序、导出网站 JSON。

> **重要：创建请求即为已批准，运行中的 daemon 会自动真实提交 BOSS 作业（默认每 30 秒一个 tick）。** 停止 daemon 不会取消已经提交到 Condor 的作业。实验 API 仅支持本机访问，尚不是可公开部署的服务。

## 1. 环境与路径

在交互 Bash 中运行：

```bash
source ~/.bashrc
810
cd $HOME/mdc/checkhub

type boss.condor
command -v boss.exe
command -v root-config
command -v node
```

`810` 是进入 BOSS 8.1.0 的 shell 别名。非交互调用可用：

```bash
bash -ic 'source ~/.bashrc; eval 810; cd $HOME/mdc/checkhub; ./checkhub discover'
```

运行检查和导出需要 BOSS/ROOT 环境；v2 预计算还需要 PATH 中有 `node` 或 `nodejs`。**加载 810 不保证已经安装 Node。** daemon 继承启动时环境，不会根据之后另一个终端的环境变化自动更新，也不使用旧 `state/env.json` 恢复环境。

| 项目 | 路径 |
|---|---|
| checkhub 根目录 | `$HOME/mdc/checkhub` |
| 总配置 | `config/hub.yaml` |
| noise 包 | `$HOME/mdc/noise_check` |
| oldcal 包 | `$HOME/mdc/oldcal_check` |
| noise 结果 | `$HOME/mdc/noise_result` |
| oldcal 结果 | `$HOME/mdc/result` |
| 原始数据 | `/besfs8/offline/data/cal/round20/<YYMMDD>/` |
| 网站代码 | `state/site/` |
| 常规导出 | `public/data/`、`public/data-oldcal/` |

所有下文中的相对路径都相对于 checkhub 根目录。

## 2. 首次检查

```bash
./checkhub --help
./checkhub discover
./checkhub doctor
./checkhub params
./checkhub daemon status
```

- `discover`：列出 README marker 声明的包、入口、结果目录和图页。
- `doctor`：检查包、入口、站点和常规导出数据；不能替代真实运行验收。
- `params`：查看包内 `Parameter.txt` 参数。
- `status`：旧数据库与包总览，**不是新版 API 批次列表**。新版批次使用 `batch show` 或 API 查询。

## 3. 批量日期：创建 → daemon（自动提交，无需审核/批准）

### 3.1 创建批次（创建后 daemon 自动提交）

```bash
./checkhub batch create --pkg noise --dates 261006 261202
```

也可以提供检查参数：

```bash
./checkhub batch create --pkg noise --dates 261006 261202 \
  --params '{"m":200,"n":1,"min_runs":5,"min_rel_band":0.01}'
```

记录返回的 `id`，后文用 `REQUEST_ID` 表示。命令会校验日期、原始文件和参数，保存输入、配置及参数文件指纹，生成已批准请求并进入 daemon 队列。

日期列表是**明确日期集合**：上例只处理两个日期，不处理两者之间的所有日期；日期自动排序、去重。每个日期按原始数据中的真实 run 拆作业，不按首末 run 连续补齐。空参数对象表示沿用包内当前参数。

> 上述日期曾用于实验，不能直接把示例当作新的提交范围。已有 `rec<run>.txt` 的日期会被新版队列阻止，避免重复提交及原包的清目录重提行为。不要为绕过限制删除已有日期目录。

### 3.2 可选：提交前预览计划

```bash
./checkhub batch show --id REQUEST_ID
python3 tools/preview-request.py REQUEST_ID
```

`preview-request.py` 适用于当前模板约定的包，生成 jobOptions 审核副本到：

```text
state/requests/REQUEST_ID/preview/<date>/rec<run>.txt
```

此工具不提交作业，也不创建正式日期任务。可预览的内容包括：

- 包、明确日期、run 清单及总作业数；
- jobOptions 中的输入、算法、事件设置、ROOT 输出位置；
- BOSS 版本、CPU、内存、OS、walltime、组及日志位置；
- `batch.submit_cmd`、`batch.group`、`batch.extra_args` 和实际 BOSS 包装器行为。

真实链路为 `原包 submit → boss.condor → hep_sub`，不是直接运行裸 `condor_submit`。当前包默认不指定额外资源；本次实验按用户确认保留底层默认内存 **10 MB**。其他提交是否使用默认值应重新确认，不能把它当作 BOSS 推荐内存。资源配置变化后应重新创建请求。

### 3.3 提交（自动，无人工批准步骤）

请求创建后即为 `approved`，无需再运行批准命令。只要 daemon 在运行，就会在下一个 tick 自动开始提交；如果 daemon 未运行，请完成下一节启动，请求会排队等待。

**注意：提交是真实动作。** 创建前请确认包、日期和参数正确；不要重复创建相同请求，也不要把不明超时当作未提交而重试。中断副作用阶段会进入 `needs_review`，不会自动重放。

## 4. daemon 操作

```bash
# 在已加载 810 的环境中启动
./checkhub daemon start

# 查询进程和最近一次心跳
./checkhub daemon status
cat state/heartbeat.json

# 前台运行，便于调试（不能与另一个 daemon 同时运行）
./checkhub daemon run

# 前台只处理一次 tick；可能执行已创建（approved）的真实请求
./checkhub daemon run --once

# 不执行新版请求队列；不是完整提交计划预览
./checkhub daemon run --once --dry-run

# 停止本地 daemon，不取消 Condor 作业
./checkhub daemon stop
```

daemon 每隔 `scheduler.tick_sec` 秒处理队列，默认 30 秒。同包按日期串行完成整条流程；后一个日期不会与前一个日期同时修改共享参数或执行检查。日志默认在：

```bash
tail -100 state/logs/daemon.log
```

判断健康状态要结合进程、心跳、当前阶段及阶段日志；检查或导出耗时较长时心跳可能暂时不更新。PID 和状态文件处于共享存储，而进程在具体主机运行，跨主机查看或停止时不能仅凭 PID 判断。应在启动 daemon 的主机上管理；主机信息可查看 `state/daemon.json`。

提交、检查或导出阶段中断，重启后会转为 `needs_review`，**不会自动重放**。该包后续请求会暂停，必须先人工核对日志、作业回执、参数和产物。目前没有通用的 `resume/retry` 命令，不要手改数据库强行恢复。

## 5. 批次状态和日志

```bash
./checkhub batch show --id REQUEST_ID
```

日期任务状态：

| 状态 | 含义 |
|---|---|
| `queued` | 等待 daemon 执行 |
| `submitting` | 正在调用原包生成并提交作业 |
| `waiting` | 已提交，等待 BOSS 完成标记 |
| `checking` | 收集 ROOT 并执行原检查程序 |
| `exporting` | ROOT 转 JSON 和 v2 预计算 |
| `success` | 当前代码完成导出及必要文件存在性检查 |
| `failed` | 前置检查失败或等待超时等 |
| `needs_review` | 副作用阶段中断或失败，需要人工核查 |

批次可能汇总为 `approved`、`running`、`success`、`partial_success`、`failed`。**数据库显示 running 不代表 daemon 仍存活；success 也不代表已发布或通过页面验收。**

每日期实验记录：

```text
state/requests/REQUEST_ID/<date>/
├── submit.log                 # 原提交入口输出
├── check.log                  # 原检查入口输出
├── Parameter.original.txt     # 原参数副本
├── params.actual.json         # 检查时实际参数
├── datachain.json             # 已持久化的数据链记录
└── dataset/                   # 独立导出；不覆盖 public
```

`datachain.json` 在提交和成功导出时写入；失败详情应同时看 `batch show`，不能只读该文件判断最终状态。

```bash
tail -100 state/requests/REQUEST_ID/261006/submit.log
tail -100 state/requests/REQUEST_ID/261006/check.log
cat state/requests/REQUEST_ID/261006/datachain.json
```

## 6. BOSS 作业、日志和 ROOT

检查当前用户的 Condor 作业：

```bash
python3 -I \
  /cvmfs/common.ihep.ac.cn/skills/cluster_job_skills/opencode/cluster-jobs/scripts/query_jobs.py \
  --scheduler condor --limit 100
```

查询具体回执中的 ClusterId，若当前队列没有，再查询历史：

```bash
python3 -I \
  /cvmfs/common.ihep.ac.cn/skills/cluster_job_skills/opencode/cluster-jobs/scripts/query_jobs.py \
  --scheduler condor --job-id CLUSTER_ID --format json

python3 -I \
  /cvmfs/common.ihep.ac.cn/skills/cluster_job_skills/opencode/cluster-jobs/scripts/query_jobs.py \
  --scheduler condor --job-id CLUSTER_ID --history --format json
```

noise 的逐 run 文件示例：

```text
$HOME/mdc/noise_result/<date>/
  rec<run>.txt                 # 实际 jobOptions
  rec<run>.submit.log          # 实际提交命令、回执、返回码
  rec<run>.txt.bosslog         # BOSS 日志
  rec<run>.txt.bosserr         # BOSS 错误输出

$HOME/mdc/noise_result/hist/hist<run>.root
$HOME/mdc/noise_result/ntuple/nt<run>.root
```

`wait` 需确认 BOSS 成功标记，并检查 FATAL。仅有队列消失、shell 返回 0 或 ROOT 文件存在，都不足以证明业务检查成功。新版队列等待超时不会取消或自动重提作业。

## 7. 实验 HTTP API

在另一终端启动，端口不要与静态预览混用：

```bash
cd $HOME/mdc/checkhub
./checkhub api --host 127.0.0.1 --port 8766
```

API 和 daemon 是独立进程。API 停止不取消已持久化请求或已提交作业，daemon 停止也不等于 API 停止。

```bash
# 查询包和包内当前参数
curl -sS http://127.0.0.1:8766/api/v1/packages

# 创建明确的多日期请求：创建后 daemon 自动提交
curl -sS -X POST http://127.0.0.1:8766/api/v1/batches \
  -H 'Content-Type: application/json' \
  -d '{"package":"noise","dates":["261006","261202"],"params":{}}'

# 最近最多 100 个批次
curl -sS http://127.0.0.1:8766/api/v1/batches

# 单批次与 daemon
curl -sS http://127.0.0.1:8766/api/v1/batches/REQUEST_ID
curl -sS http://127.0.0.1:8766/api/v1/daemon/status
```

当前限制：

- 只允许 loopback；尚无用户认证，不应暴露给公网或多用户不可信环境。
- 不支持浏览器 Origin 写请求和跨域参数自动重算闭环。
- 不提供 HTTP 重试或取消真实集群作业的接口。
- 当前包参数不等于已发布结果参数；网站已生效参数以对应数据集的 `params.json` 为准。
- 后续接内网需要认证、授权及受控 CORS，不能只修改监听地址。

## 8. 已有结果重算与常规导出

以下是原有 CLI，与新版请求队列分开使用。**不要与同包正在运行的 daemon 任务并发操作共享参数和结果。**

### 8.1 已有日期的检查与参数重算

```bash
./checkhub run --pkg noise --date 261101 \
  --m 200 --n 1 --minruns 5 --band 0.01
```

`run` 使用已有日期任务，不是新原始作业批量提交命令。它临时改写 `Parameter.txt`、运行检查、导出，再恢复参数。需要已有 `rec<run>.txt` 和可用产物。

`daydone` 用于检查、导出并更新默认检查日期，不代表自动生成缺失的 BOSS 作业：

```bash
./checkhub daydone --pkg noise --date 261101
```

### 8.2 只导出，不执行原检查

```bash
./checkhub export --pkg noise --from 95970 --to 96020 --index

# 独立目录，避免覆盖常规网页数据
./checkhub export --pkg noise --from 95970 --to 96020 \
  --out state/manual-export/noise-261101

# 仅导出 v1，不进行 Node 预计算
./checkhub export --pkg noise --from 95970 --to 96020 --no-analyze
```

默认 noise 导出到 `public/data/`，oldcal 到 `public/data-oldcal/`。v2 保持原有组织：

```text
manifest.json
<run>.json
params.json
results.json
plots.json
```

`plots.json` 目前是绘图数据，不等于集群生成的成品图片。集群图片新渲染器尚未实现。`export` 可能在预计算失败时保留 v1 并打印提示，因此需要检查 schema 和四个汇总文件，不能只看命令返回。

```bash
./checkhub rundates
./checkhub index
./checkhub verify
```

`rundates` 扫原始库生成真实日期对照；`index` 和 `verify` 面向 `public/`，**不会自动验收 state/requests 下的实验数据集**。

## 9. 网页预览与发布

### 9.1 预览现有站点

```bash
./checkhub serve --host 127.0.0.1 --port 8891 --root state/site
```

访问 `http://127.0.0.1:8891/`，这是启动服务主机的本机地址。页面读取服务根目录内的数据，**不会自动发现实验批次的 dataset/**。要验证实验结果，应先在独立预览目录准备站点文件和所选 dataset，避免直接覆盖已有站点数据。

页面验收至少检查：实际 run 集合、日期、已生效参数、逐 run 结果、图形和数据来源一致；不能只验证 HTTP 200。当前实验队列不会自动发布，也没有完成网页自动切换。

### 9.2 发布常规 public 数据

先核对数据分类和目标：真实生产数据不得推入公开 GitHub Pages。

```bash
# 预览发布操作
./checkhub publish --dry-run

# 会修改本地站点，可能创建 commit；不等于只读预览
./checkhub publish

# 明确需要远端发布时才使用
./checkhub publish --push

# 线上和本地数据对比
./checkhub pages
```

发布来源是 `public/`，不是实验批次目录。`prod` 应使用已配置的内网目标；不能为方便测试把真实数据直接作为 test 推送。

## 10. 数据链

```text
CLI / POST /api/v1/batches：包 + 明确日期 + 参数
  → state/requests.db：请求、日期任务、输入和配置快照
  → 直接进入 daemon 队列（无需批准）
  → daemon：独占锁、同包串行
  → 原包 submit：生成 jobOptions
  → boss.condor → hep_sub → BOSS 作业
  → 提交回执 + bosslog/bosserr + hist/ntuple ROOT
  → 等待完成、收集、原业务检查
      noise 保持 wait → collect → check
  → root2json.py：v1 直方图 JSON
  → analyze2json.py：Node 执行网页同一份 core.js
  → v2 manifest + 逐 run JSON + params/results/plots.json
  → 实验独立 dataset + datachain.json
  → 人工网页验收
```

请求数据库为 `state/requests.db`；原 run 日期库及旧调度批次为 `state/hub.db`，两者不是同一队列。CLI、API、daemon 共用前者管理新批次。

完整字段及实验说明另见 [API-DATAFLOW.md](./API-DATAFLOW.md)。该文件中的实验进度记录需结合最新 batch 状态和实际日志判断。

## 11. 常见故障

### daemon 停了，但批次仍显示 running/exporting

状态是最后持久化的阶段，不是进程实时健康状态。先确认启动主机、daemon 进程、心跳和阶段日志。中断阶段重启会进入 `needs_review`，不保证从导出位置继续。

### 原检查日志有 `rc=-11`，但入口返回 0

`rc=-11` 通常表示段错误。现有 noise 检查某些失败只记录警告，因此外层返回 0 不保证业务检查成功。检查 `check.log`、原生结果和报告是否为本次新产物；不能将这种情况判为验收通过。

```bash
ldd $HOME/mdc/noise_result/plot/plot_pdf
root-config --version
```

核对检查二进制链接的 ROOT 与运行环境是否一致，不要盲目重提已经成功的 BOSS 作业。

### Node 缺失，只有部分 JSON

```bash
command -v node
command -v nodejs
```

准备可用 Node 后从正确环境启动后处理。单独使用 `tools/analyze2json.py` 支持 `--node /absolute/path/to/node`；新版队列尚无显式 Node 路径选项，需要正确 PATH。目录有若干 run JSON 不代表完整导出成功。

### 只有成功标记，是否就完成了？

不是。必须依次确认 BOSS 日志、预期 ROOT 对象、原业务检查结果、完整 v2 JSON 和网页展示。当前代码主要检查日志及文件存在性，仍需实际验收。

### 想取消或重新提交

先查实际 JobID、当前归属和状态。daemon stop 不取消调度器作业。当前版本无批次取消和安全重试 CLI；不要删除日期目录、直接重复 submit 或修改数据库绕过检查。

## 12. 旧触发流程、扩展和自测

### 12.1 旧触发流程

shim、notify、trigger、schedule 仍保留。daemon 默认不消费旧触发/旧批次，只有显式设置 `scheduler.legacy_triggers: true` 才启用。

```bash
./checkhub shim status
./checkhub schedule --process-triggers --dry-run
```

`schedule`/`trigger --process` 的显式调用仍可能处理旧流程；去掉 dry-run 可能真实提交，且旧流程可能影响多个受管包。不要把它们当作新版批次队列的替代入口。shim 安装/移除会修改包入口，按需操作，不属于日常查询。

### 12.2 新增受管包

在包 README 中声明 marker，例如：

```text
<!-- checkhub:v1
name = mycheck
title = 我的检查
submit = my_submit.exe
check = my_check.exe
result = ../my_result
hist = hist
params = Parameter.txt
config = config/default.yaml
trigger = check
page = 1:occ|occupancy
-->
```

将包目录加入 `config/hub.yaml` 的 `hub.packages`，再运行 `discover` 和 `doctor`。新批次执行还要求配置明确的原始数据路径和 run 正则，并匹配当前提交/收集命令约定；不能仅凭 marker 被发现就认为完整适配成功。

### 12.3 自测

```bash
PYTHONPATH=lib python3 tests/test_core.py
PYTHONPATH=lib python3 tests/test_requests.py
python3 -m compileall -q lib/checkhub tools
```

`test_requests.py` 使用隔离夹具和替身，不会真实提交作业。测试临时目录目前固定在开发时的 `/scratch/condor/dir_687097/opencode`；若该目录已不可用，先调整测试目录再运行。测试通过不替代真实 BOSS → ROOT → 原检查 → JSON → 网页验收。
