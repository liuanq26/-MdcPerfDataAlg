# 批量日期 API 与 BOSS 数据链（实验版）

## 当前范围

API 默认监听 `127.0.0.1:8766`，没有写入任何集群 API 地址。真实执行复用受管包的 `boss.condor` 调用链，由平台包装器调用 `hep_sub`。API 不接收任意命令、可执行文件路径或调度器地址。

创建请求后状态为 `approved`，daemon 会直接执行，无需人工批准。已有 `rec*.txt` 的日期会被阻止，避免 oldcal 无状态重提或 noise 清目录重提。实验阶段没有取消真实调度器作业的接口。

## 环境和启动

在交互 shell 中：

```bash
source ~/.bashrc
810
type boss.condor
cd $HOME/mdc/checkhub
./checkhub api --host 127.0.0.1 --port 8766
```

另一个已加载相同 BOSS 环境的终端运行：

```bash
./checkhub daemon start
./checkhub daemon status
```

非交互 Bash 中 `810` 是别名，可使用 `bash -ic 'source ~/.bashrc; eval 810; ...'`。daemon 使用启动时环境，不读取旧的 `state/env.json`。更改 BOSS 环境后需要重新启动 daemon。

## 多日期请求

下面日期只是格式示例，不表示已经实际执行。

```bash
curl -sS http://127.0.0.1:8766/api/v1/packages
curl -sS -X POST http://127.0.0.1:8766/api/v1/batches \
  -H 'Content-Type: application/json' \
  -d '{"package":"noise","dates":["261101","261103"],"params":{"m":200,"n":1,"min_runs":5,"min_rel_band":0.01}}'
curl -sS http://127.0.0.1:8766/api/v1/batches/REQUEST_ID
```

日期为明确列表，不把两个日期解释为连续范围；自动排序去重。每个包按日期依次完成，单日失败单独记录。相同活动请求去重。提交/检查/导出中断进入 `needs_review`，不自动重放。遇到 `needs_review` 的任务暂停该包后续请求。

CLI 等价入口：`checkhub batch create --pkg noise --dates YYMMDD YYMMDD`，`checkhub batch show --id REQUEST_ID`。创建后即为已批准，无需任何批准动作。

## 数据链与存储

```text
POST /api/v1/batches
  → 校验包、真实日期、参数和原始文件清单
  → state/requests.db: requests + tasks
  → daemon 直接执行（无需人工批准）
  → daemon（独占锁，同包串行）
  → 子包 submit 单日期入口
  → boss.condor → hep_sub → BOSS 工作节点
  → <result>/<date>/rec<run>.txt.bosslog
  → BOSS 成功标记且无 FATAL
  → 原检查入口（noise: wait,collect,check）
  → <result>/hist/hist<run>.root + 原检查报告
  → root2json.py → analyze2json.py / Node core.js
  → state/requests/<request_id>/<date>/dataset/
      manifest.json + <run>.json + params/results/plots.json
  → 本地网页验证（下一步真实批次验收）
```

每日期记录：

- `submit.log`：实际提交入口输出。
- 原结果目录的 `rec<run>.submit.log`：BOSS/调度器回执，数据链保存路径与 SHA256。
- `check.log`：原检查程序输出。
- `Parameter.original.txt`：参数恢复副本。
- `params.actual.json`：检查时实际参数快照。
- `datachain.json`：run、命令、产物路径、时间、JSON 校验和。
- `dataset/`：独立实验导出，不覆盖已有 public 数据，也不推送 GitHub。

## 验证状态与限制

隔离测试覆盖日期校验、非连续日期、请求去重、配置变化、HTTP 创建和查询、拒绝跨站写入，以及中断提交不重放。现有核心测试保持通过。

已验证可加载 BOSS 8.1.0、ROOT、boss.condor。尚未执行真实日期批次，因此没有新 JobID、ROOT 或网站验证结果。

当前 API 用于本机 curl 实验，不提供浏览器跨站写入。未来接网页和内网地址时需要补认证和受控 CORS，不能仅将监听地址改成 0.0.0.0。未实现集群成品图片的新渲染器；保留当前网站 JSON 和现有网页绘图逻辑。

旧触发器调度默认关闭；只有显式设置 `scheduler.legacy_triggers: true` 才会消费旧触发和旧批次，以避免启动新 daemon 时提交历史遗留任务。
