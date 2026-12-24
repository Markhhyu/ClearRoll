# RAW-01B 宿主批监控

只用于 Windows x64 单 NVIDIA 设备研究。先核准材料与目录、剩余磁盘、在途任务及额外显存预算。禁止把仅查进程名当作排除其他负载的充分证据。桌面批保持停止。工具不访问图片。

在仓库根目录准备互斥脚本变量 `$Gate`、它的活动记录 `$Active`、尚不存在的隔离输出目录 `$FreshDir` 和唯一批号 `$Batch`。测试用不访问素材的同步子命令。

```powershell
$Monitor = 'engine/tests/imaging_next/raw01_monitor'
python -B $Gate --run "$Batch-tests" --kind test --wait 1200 -- python -B "$Monitor/test_resource_watch.py"
python -B $Gate --run "$Batch-smoke" --kind measure --wait 1200 -- python -B "$Monitor/guard.py" --active $Active --directory $FreshDir --budget 100 -- python -B -c "import time; time.sleep(.45)"
```

- 监控器必须是互斥脚本的直接子进程。锁主、批号、类型与在途任务检查先于工作负载。真实驱动须同步等待所有子进程退出，独立隔离配置、存储和日志，在采样阶段变化时向环境变量 `RAW01_STAGE` 指向的文件原子替换写入 ASCII 阶段名（无换行）。限 startup、open、source、preview、export、close、drain。测试用例可用 tick 单独验证传感器，不能以单次采样授权作业。
- 入口固定执行 admit → follow → finish。5 次锁内采样，CPU 与 GPU 均低于 40%，交流电，温度低于 85 °C。对每一点要求已用显存加预算加总量 5% 严格小于总量 78%。运行中另限空闲峰值加预算。显存是设备总占用，采样峰值是下界。没有测量瞬时分配上界。
- 每行 JSONL 都先 flush 和 fsync。采样间隔超过一秒、指标失效、掉电、越线、异常退出或看门狗均停批。子命令预算为 119 秒，驱动需自行约束单进程时间。监控退出关闭私有 Job，操作系统回收后代，外层互斥脚本等待清空。只接受退出 0、有 released 回执、无 breach_flags 且最后一行 complete 为真的整批。硬终止可能只留下此前的完整行。不得从中断处续跑。
- 示例预算仅限空载。真实批每段另行核准，逐段使用新目录。监控记录和子进程日志都留在隔离区，日志可能含私有信息，不上传或提交。
