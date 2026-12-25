# RAW-02D · 本地人工 TIFF 接收与补测

[分组与预登记](RAW03B.md) · [接收器](../../engine/tests/imaging_next/raw02d/reference.py) · [色彩核验](../../engine/tests/imaging_next/raw02d/icc.py) · [统计](../../engine/tests/imaging_next/raw02d/diagnostics.py)

人工出口独立于四臂算法研究。由操作者在独立目录库使用对应编号副本，确认云同步与自动 XMP 关闭、导出完成。保留操作者设置，软件版本、相机配置、基础曲线、白平衡、镜头模块、裁切、锐化、降噪和不可关闭处理逐批记录。缺资料明示未知。工具不启动软件，不寻找侧车，也不读取设置文件。全部像素、设置、路径、文件摘要与处理日志留本机。

## 首次接收（2026-12-25）

只读一次，共检查 72 个编号槽。Capture One、Lightroom 和 DxO 的 Default 均缺 S01–S12，合计 36 项缺失。可选 Neutral 也各缺 S01–S12，另列 36 项。无已完成的外部参考，无配置或像素可核，未触发同编号的 PV1/PV2 五方配对。没有操作商业软件，没有以内部算法图替代。补图后用下方入口另存下一批，保留本次分母。

## 如何补测

在研究树根目录使用有 NumPy、tifffile 的隔离 Python，压缩输入可能另需本地 imagecodecs。按研究线确认电源、余量和无竞争作业。Windows 的 $Gate 指向本机已安装的 experiment_gate.py。$TiffRoot 是人工导出的 TIFF 根目录，$Pairs 是独立验证过的 ClearRoll TIFF 根目录，$Private 是新建的独立私有目录。只处理已确认完成且最后写入距今至少 30 秒的文件。手动触发一次，不监视目录。

~~~powershell
$Tool = 'engine/tests/imaging_next/raw02d/reference.py'
python -B $Gate --run raw02d-intake01 --kind test --wait 120 -- python -B $Tool $TiffRoot "$Private/default01.json" --batch Default --pairs $Pairs
python -B $Gate --run raw02d-intake02 --kind test --wait 120 -- python -B $Tool $TiffRoot "$Private/neutral01.json" --batch Neutral --pairs $Pairs
python -B $Gate --run raw02d-selftest --kind test --wait 120 -- python -B -m unittest discover -s engine/tests/imaging_next/raw02d
~~~

- 输入结构为「CaptureOne、Lightroom、DxO」下各设 Default 和 Neutral，编号 S01 到 S12，扩展名 .tif 或 .tiff，同号双文件拒收。首次只做 Default。Neutral 可选，不共用分母。ClearRoll 对照为「Default 或 Neutral / PV1 或 PV2 / 编号.tif」。未准备可去掉 --pairs，仅做格式与端点检查。新批使用新标签和输出名，禁止覆盖。报告写成仅代表本次检查完成，须逐项核验。
- Default 保留各家的默认风格与镜头模块，ClearRoll 用同号两版默认风格。Neutral 在可行范围内关闭额外处理，ClearRoll 关闭胶片与额外调色。保持拍摄白平衡，不逐图匹配滑杆。未确认白点、中灰、视场、流程或设置相同，不能归因于解码或测量绝对色准。
- 先核实际原生尺寸、方向和视场，再决定是否允许差图。接收器限制单页、无子图、交错 RGB16、无损条带或标准分块、方向 1，检查数据跨度、完整解码、有效码值与 ICC。极低色数也会保守拒绝。低码值尺度预警需人工核实。内部 ICC 要求字节相等，外部兼容矩阵型另标，v2 允许 D65 介质白点，D50 媒体白点须有有效色适应矩阵。三通道曲线与 D50 原色相符仍不足以确认上游没错标。
- 配准以原生梯度核全局和九格。零位相关必须高于 0.25，严格超过其余 ±4 像素整数位移，且比翻转对照高 0.05 以上。无纹理、错位、不同尺寸或局部可疑均不作直接差图，不自动缩放、旋转或裁切。通过也不能排除亚像素偏移和局部光学校正。单独保留原始 TIFF。只有 screened 才返回同坐标端点交集，decoded 仅说明可解码。
- 公开状态只保留固定槽位，缺件 MISSING_NOT_PROVIDED，格式不合格 REJECTED_INTAKE，配置、参照或人工复核不全 DEFERRED_EXTERNAL。VALIDATED 须另有可追溯的全部设置与人工确认。合成自测不证明商业软件实拍。
