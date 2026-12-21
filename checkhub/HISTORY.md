# CheckHub 历史 Run 批量生产

从仓库的 checkhub 目录执行。三个包保持同级，工作区放在计算节点可读写的共享盘。需要 Python 3.8+、已初始化的 BOSS、boss.condor 和可用的 MdcPerfDataAlg 或 MdcNoiseAlg。这个仓库提供检查包和调度程序，算法动态库由集群环境提供。配置文件中数据库凭据已清空，history 不访问元数据库。

## 先核对输入

检查两个包各自 config/default.yaml 的 data.raw_dir、file_glob、run_regex 和 batch 配置。模板来自各包 templates/rec.txt.j2。示例中的日期和 Run 按实际数据替换。

~~~bash
./checkhub discover
./checkhub history plan --pkg noise --dates 261101 --runs 95970-96020
./checkhub history plan --pkg oldcal --dates 260918-260920
./checkhub history plan --pkg noise --file runs.txt
~~~

清单支持逗号、空格、换行、闭区间及 # 注释。省略日期会扫描对应数据轮次下的所有日期目录。多条件取日期与 Run 的交集。一个 Run 的全部匹配文件生成一份作业。跨日重号会停止，需缩小日期范围。预览不投递，输出批次号、文件、缺失 Run、空日期和目标目录。输入未变时，重复预览返回相同批次号。

## 小批试跑与续投

~~~bash
read -r ID
./checkhub history submit "$ID" --limit 1 --max-active 5 --yes
./checkhub history status "$ID"
./checkhub history verify "$ID" --python python3
./checkhub history submit "$ID" --limit 10 --max-active 30 --yes
./checkhub history retry "$ID" --limit 2 --max-active 30 --yes
~~~

在 read 提示时粘贴预览返回的批次号。先比对一份真实单跑结果，再扩大规模。每次 submit 只取尚未投递的任务。默认最多新增 10 个，同一 CheckHub 的 history 记录里 submitted 和 review 合计上限为 50。该计数不包含其他人、日期守护进程或手工投递的作业。verify 后再次运行 submit 才会续投。请勿与日期入口同时投递同一批 Run。

每个 Run 直接调用配置的 boss.condor，继承 BOSS 环境，跳过通知脚本。执行过程中不改 Parameter.txt，不启动发布或清理。原有 batch create 与守护进程保持独立。

| 状态 | 处理 |
|---|---|
| planned | 等待 submit |
| submitted | 已记录作业号，等待日志 |
| review | 投递超时、中断或回执不明确。查看 submit.log 和 hep_q，禁止自动补交 |
| finished | 日志已结束，等待 ROOT 可读或 PyROOT 环境就绪，再执行 verify |
| verified | 已核对脚本摘要、按 Run 隔离的文件名和必需对象，保留结果 |
| failed | 已识别失败，排查后用 retry 写入新目录 |
| skipped | 同包同 Run 已归另一批次，输出所属批次号 |

state/history/批次号/plan.json 保存输入大小、修改时间、模板及配置摘要。run-编号.json 记录最近一次状态。各次脚本、回执、日志和 ROOT 文件位于 批次号/Run/尝试序号/。不要删除占用记录来强制重投。回执不明确且没有结束日志时需人工对照队列，此版不会推断作业已失败。

verify 使用可导入 ROOT 的解释器。oldcal 检查 common 下 TesAll 和 HResAllAve，noise 检查 all 下 nhitRawStp。文件名和脚本提供 Run 对应关系，未逐事件读取 Run 号，也未自动比较物理指标或发布结果。

## 本地回归

~~~bash
python3 tests/test_core.py
PYTHONPATH=lib python3 -m unittest discover -s tests
~~~

测试使用临时 RAW 文件和模拟调度器，无需集群。
