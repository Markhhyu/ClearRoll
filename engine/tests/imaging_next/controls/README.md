# B2 历史失败复现矩阵

从仓库根目录用配置了 NumPy、SciPy 和 Pillow 的 Python 运行。先由集成人按 [B0](../../../../docs/imaging-next/WORK.md) 核对本轮构建的宿主、引擎动态库、运行库和合并后的资源。用绝对路径，输出目录须新建或为空。独占硬件时段，脚本只使用合成输入。每项使用独立进程和目录，串行执行，前项失败不跳过后项。

```powershell
python -B -m unittest discover -s engine/tests/imaging_next/controls
python -B engine/tests/imaging_next/controls/run.py --host $hostExe --library $engineDll --resources $resources --output $newDirectory --timeout 180
```

`report.json` 逐项落盘，保留宿主、动态库和材料索引 SHA-256、命令、返回码、耗时、状态与测量摘要。各项日志为 `<id>/combined.log`。宿主与动态库均须来自同一核准构建。三个摘要不能替代完整资源或构建身份审核。保留每次原始结果，复测另开目录。

| 原始检查 | 独立控制 | 阻断的结论与下一步 |
| --- | --- | --- |
| `phase1` 原样跑 [phase1_realism_checks.py](../../phase1_realism_checks.py)，任一对滤色头最大差须大于 5 个 16 位码值 | `heads_default` 核对默认查表、零偏移等价和偏移响应。`heads_optical` 只启用参考光学开关。两者以 50D + 2383 的 0、0.4 偏移及实际计时节点核对路径，记录六对数值 | P 线不能用参考模式成功证明默认路径。还需核对查表中灰曝光比与光学滤色真值 |
| `pins` 原样跑 [minilab_hash_checks.py](../../minilab_hash_checks.py)，检查原始字节和测试夹具 | `catalog` 用 [目录校验器](../../minilab_catalog_check.py) 复核全目录。以 Portra 400 检查两种统一换行均兼容，篡改和缺失二进制表必须被拒绝 | B、P、L 线不能凭换行兼容忽略原脚本错误。区分原始哈希不符和全索引仅复制单组材料的夹具缺口。写入只发生在隔离夹具 |
| `lens` 原样跑 [lens_aberrations_engine_checks.py](../../lens_aberrations_engine_checks.py)，红通道单独偏移时全链绿色重心变化须小于 0.15 px | `lens_spot` 重放同一测试点，禁用时逐像素相等、红色外移，另列 RGB 重心和原绿色判据 | C、D 线不可据此认定几何或色彩耦合已经正确。仍需独立镜头节点分离复核 |
| `scan_gray` 复现 [physics_illuminants](../../../tools/film_assessment/assess_film.py) 的 160 灰块和扫描光 D65 最大通道均值差大于 0.002 的原判据 | `scan_chart` 另测 24 色中心，至少一块超过 0.002，记录数量和最差值。两者分别跑 PV1、PV2 的 live/full，检查观察光 A 差值大于 0.01、同为 D65 与只改扫描光差值小于 0.0002 | D 线不能用色卡响应覆盖灰块失败。结果只证实显示编码响应，仍需独立光谱积分验证扫描准确度 |

原始脚本里的断言可能中止后续子项。未看到执行证据的子项不可算通过。历史失败与各控制项分别判定，控制通过不改写原始失败。

| 汇总退出码 | 判据，靠上优先 |
| --- | --- |
| 124 | 任一项超过单项时限，记录 `TIMEOUT` |
| 2 | `NOT_RUN` 缺少输入或尚未执行，`ERROR` 执行异常、缺完成标记或证据不符。参数或输出目录有误也返回 2 |
| 1 | 所有任务均已执行，至少一个原始或控制判据 `FAIL` |
| 0 | 完整清单逐项 `PASS`，不代表 B5、实际照片或最终产品验收 |
