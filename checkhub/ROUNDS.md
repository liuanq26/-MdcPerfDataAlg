# 按轮次生产合并 RAW 数据

rounds 同时运行 noise 和 oldcal。输入根目录名应为 round 加数字。每个根目录下仅扫描 YYMMDD 子目录，匹配 run_编号_All_*.raw。一个 Run 的多个分片合成一个作业。无匹配文件的日期计入 empty_dates。相同轮次内的跨日重号会终止建单，以免错误合并。

## 执行

从 CheckHub 目录运行，提前加载 BOSS、两个算法插件、boss.condor 和 PyROOT。使用全新的共享输出目录。下例的 OUT、ROUND_A、ROUND_B 分别指向批次输出目录与两个轮次的输入目录。

~~~bash
./checkhub rounds plan --output "$OUT" --roots "$ROUND_A" "$ROUND_B"
./checkhub rounds pilot --output "$OUT" --yes
./checkhub rounds run --output "$OUT" --max-active 40 --yes
~~~

plan 冻结文件路径、大小、修改时间、程序与配置摘要。pilot 每个轮次每个包提交一个输入总量最小的完整 Run。run 可以直接启动，也可以接续 pilot。它会等待首个作业通过日志及直方图对象校验，才开始同组余下日期。作业按日期顺序分批发出，各组轮流取任务。每轮最多发出 12 个，然后等待 60 秒再检查。上限仅统计本次生产目录的未决任务。

## 监看与恢复

~~~bash
cat "$OUT/summary.json"
./checkhub rounds status --output "$OUT"
hep_q -u "$USER"
~~~

每份结果位于 OUT/轮次/包名/日期/Run/尝试序号。state.json 位于 Run 目录内，记录调度编号和本次工作目录。查看 submit.log、rec编号.txt.bosslog 和 verify.log 排查问题。输出会写到本轮独立目录，不会覆盖原检查包的 result 或向 GitHub 发布数据。

| 状态 | 含义 |
|---|---|
| planned | 已建单，等待提交 |
| submitted | 已收到作业号，尚未确认结束 |
| review | 回执有歧义，暂停该组新提交，需要对照队列 |
| finished | 日志结束，等待 ROOT 校验 |
| verified | 日志正常且必需 ROOT 对象存在 |
| failed | 已发现错误，保留现场 |

在输出目录创建 PAUSE 文件后，控制进程会在下一轮前退出，已提交的作业继续运行。移除自己创建的 PAUSE 后，用同一运行环境、同一代码和同一输出目录重新执行 run 续投。控制进程通过目录锁避免重复运行。不要重建计划或删除记录来重投。组内首个作业失败或累计失败达到 5 次时停止该组新增投递，先检查原因。状态汇总不等同于调度器实时查询。

## 物理使用范围

本入口复用两个包的 rec.txt.j2，保留其事件数、标定参数和筛选规则。合并 All 数据与标定 GBB 数据的样本组成不同。使用结果做正式物理比较之前，需要核对各 Run 的质心能量、标定常数版本、事件选择和统计量。verified 只表示文件与对象检查通过。

使用 rounds plan --index-only 时，建单只冻结文件名列表，投递每个 Run 前再核对文件大小并记录修改时间到 state.json。适合含大量分片的远程共享盘。

oldcal 若只出现已观察到的 TGeoPgon solidBSCPhi0/1 同 Z 几何诊断，程序要求算法写出指定文件、正常结束、ROOT 可读且必需对象存在，然后将结果单列为 geometry_review。此状态允许继续生产程序测试样本，不代表通过物理质量检查。每个任务的 state.json 保存原始诊断、直方图条目和空对象列表。其他 FATAL 仍判失败。
