# B2 机型反例夹具

从仓库根目录用研究环境运行。仅使用内存中的合成数组和仓内 [RAW01-C1.json](../../../../../docs/imaging-next/RAW01-C1.json)，不调用宿主、机型匹配器或 GPU。

```powershell
python -B -W error::RuntimeWarning -m unittest discover -s engine/tests/imaging_next/controls/camera -v
```

用 `synthetic_rows()` 生成 21 条可注错的记录，交给 `evaluate(rows)`。完整记录可乱序。每个 `make/model` 必须各有一条 `auto`、`off`、`absent`，输入编号和线性 RGB 逐项绑定。缺失、重复、错位或任何判据不符均抛出 `ValueError`。测试可通过 `declaration` 参数传入改坏的声明字节。

- 自动选择须命中 ILCE-7M4 和 ILCE-7RM2 各自的配置。`not_target` 只排除 A7M4，夹具支持空命中和这两种已登记的响应。A7 IV、A7M4、Sony Alpha 7 IV 保持待审，不能自行加入命中清单。
- 关闭与移除适配步骤使用相同的关闭配方。`node_present` 区分两条合成分支。两边各自核对固定输入、配方、含类型的 RAW 配置、零应用、单位响应、原始 TC-B 和像素，防止两侧一起漂移。
- 基础 TC-B 为非单位矩阵。正例的合成响应与它不可交换。按 `基础矩阵 × 响应` 组合，并用先响应再基础变换的结果复核像素。所有值均可用 float32 精确表示，逐数组比较形状、类型及每个分量的位模式。

通过仅证明 B2 判别器可识别指定错例。矩阵和像素为手造数值，不能证明实际命中、实际成像或校准精度。B1 关闭对照和 [C 范围签收](../../../../../docs/imaging-next/WORK.md#route-signoff) 仍须另验。工具始终返回 `c1_executed=false`。
