# RAW-02D · 本地人工 TIFF 接收与补测

[分组与预登记](RAW03B.md) · [接收器](../../engine/tests/imaging_next/raw02d/reference.py) · [色彩核验](../../engine/tests/imaging_next/raw02d/icc.py) · [统计](../../engine/tests/imaging_next/raw02d/diagnostics.py)

人工出口独立于四臂算法研究。由操作者在独立目录库使用对应编号副本，确认云同步与自动 XMP 关闭、导出完成。保留操作者设置，软件版本、相机配置、基础曲线、白平衡、镜头模块、裁切、锐化、降噪和不可关闭处理逐批记录。缺资料明示未知。工具不启动软件，不寻找侧车，也不读取设置文件。全部像素、设置、路径、文件摘要与处理日志留本机。

## 首次接收（2026-12-25）

只读一次，共检查 72 个编号槽。Capture One、Lightroom 和 DxO 的 Default 均缺 S01–S12，合计 36 项缺失。可选 Neutral 也各缺 S01–S12，另列 36 项。无已完成的外部参考，无配置或像素可核，未触发同编号的 PV1/PV2 五方配对。没有操作商业软件，没有以内部算法图替代。补图后用下方入口另存下一批，保留本次分母。

## 第二批 · 人工 Default

操作者确认导出完成。新批在原目录只读白名单逐槽确认，12 × 3 全到，缺号、重号均为 0，36 份文件互异。保留原 TIFF 及隔离副本。没有接触商业程序或侧车。可选 Neutral 未提供，未再次扫描。版本、导出配置、镜头校正、曝光和降噪等未得到逐项确认。

| 来源 | 主图 | 方向 | 色彩标记 | 严格接收结果 |
| --- | --- | --- | --- | --- |
| Capture One | 12 × RGB16 | 1 | 3144 字节 ICC，矩阵与 TRC 兼容 | 12 拒收，另有 8 位缩略图 |
| Lightroom | 12 × RGB16 | 省略 | 3144 字节 ICC，矩阵与 TRC 兼容 | 12 拒收，无方向标签 |
| DxO | 12 × RGB16 | 1 | 无 ICC，只有 EXIF sRGB 声明 | 12 拒收，另有 8 位预览 |

严格账本保留 36 项 REJECTED_INTAKE。另显式调用 `reference.observe_default(data, standard, app, expected_shape)` 检查主图。只接受单一 16 位主图，至多附带一张可识别、无嵌套、无重叠、边长均不超过主图四分之一且 ≤512 的 RGB8 小图。方向缺省只对 Lightroom 标记待核，DxO 单列无 ICC 情况。此入口只返回 DEFERRED_EXTERNAL，禁止回填严格通过。

全部主图未压缩，横幅 7008 × 4672，S07 竖幅 4672 × 7008。ClearRoll 对应 7028 × 4688，竖幅互换。尺寸差已否决全部跨软件逐像素差图。[观察工具](../../engine/tests/imaging_next/raw02d/observation.py) 从图心对齐原生坐标做独立检查。稀疏编码亮度相关须超过 0.5 并高于任一翻转相关 0.05 以上才支持方向。各九宫格以绿通道有符号梯度先 ±32 步长 4 再 ±4 步长 1 搜索整数偏移，峰值相关 <0.25 或偏移达 32 记不确定。偏移不用于校正。局部变化可提示有效视场、畸变、细节或锐化差异，无法分离成因。图册只展示原生主图和从图心同偏移截取的 512 方框，未缩放、自动旋转、重新配色或写入推断的 ICC。

## 如何补测

在研究树根目录使用有 NumPy、tifffile 的隔离 Python，压缩输入可能另需本地 imagecodecs。按研究线确认电源、余量和无竞争作业。Windows 的 $Gate 指向本机已安装的 experiment_gate.py。$TiffRoot 是人工导出的 TIFF 根目录，$Pairs 是独立验证过的 ClearRoll TIFF 根目录，$Private 是新建的独立私有目录。只处理已确认完成且最后写入距今至少 30 秒的文件。手动触发一次，不监视目录。

~~~powershell
$Tool = 'engine/tests/imaging_next/raw02d/reference.py'
python -B $Gate --run raw02d-intake01 --kind test --wait 120 -- python -B $Tool $TiffRoot "$Private/default01.json" --batch Default --pairs $Pairs
python -B $Gate --run raw02d-intake02 --kind test --wait 120 -- python -B $Tool $TiffRoot "$Private/neutral01.json" --batch Neutral --pairs $Pairs
python -B $Gate --run raw02d-selftest --kind test --wait 120 -- python -B -m unittest discover -s engine/tests/imaging_next/raw02d
~~~

- 输入结构为「CaptureOne、Lightroom、DxO」下各设 Default 和 Neutral，编号 S01 到 S12，扩展名 .tif 或 .tiff。只有 DxO 的 Default 允许在编号后加精确的 _DxO 后缀。任一同号双文件拒收，不按目录顺序推断编号。Neutral 可选，不共用分母。ClearRoll 对照为「Default 或 Neutral / PV1 或 PV2 / 编号.tif」。未准备可去掉 --pairs，仅做格式与端点检查。新批使用新标签和输出名，禁止覆盖。报告写成仅代表本次检查完成，须逐项核验。
- Default 保留各家的默认风格与镜头模块，ClearRoll 用同号两版默认风格。Neutral 在可行范围内关闭额外处理，ClearRoll 关闭胶片与额外调色。保持拍摄白平衡，不逐图匹配滑杆。未确认白点、中灰、视场、流程或设置相同，不能归因于解码或测量绝对色准。
- 先核实际原生尺寸、方向和视场，再决定是否允许差图。接收器限制单页、无子图、交错 RGB16、无损条带或标准分块、方向 1，检查数据跨度、完整解码、有效码值与 ICC。极低色数也会保守拒绝。低码值尺度预警需人工核实。内部 ICC 要求字节相等，外部兼容矩阵型另标，v2 允许 D65 介质白点，D50 媒体白点须有有效色适应矩阵。三通道曲线与 D50 原色相符仍不足以确认上游没错标。
- 配准以原生梯度核全局和九格。零位相关必须高于 0.25，严格超过其余 ±4 像素整数位移，且比翻转对照高 0.05 以上。无纹理、错位、不同尺寸或局部可疑均不作直接差图，不自动缩放、旋转或裁切。通过也不能排除亚像素偏移和局部光学校正。单独保留原始 TIFF。只有 screened 才返回同坐标端点交集，decoded 仅说明可解码。
- 公开状态只保留固定槽位，缺件 MISSING_NOT_PROVIDED，格式不合格 REJECTED_INTAKE，配置、参照或人工复核不全 DEFERRED_EXTERNAL。VALIDATED 须另有可追溯的全部设置与人工确认。合成自测不证明商业软件实拍。
