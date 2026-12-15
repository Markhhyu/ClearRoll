# R3-05 · 离线估计换片时的坐标复用机会

[第二轮证据](../../../../docs/imaging-next/ROUND-02.md) · [换片实验](README.md) · [模型与缓存边界](../../../../docs/imaging-next/DESIGN.md)

[分析器](reuse.py)只读 JSON，向标准输出写汇总，不启动宿主或访问图像。**整表命中时不需要坐标。** 同一片种连续切换多次或重复获取已缓存印相帧，不能因此增加坐标命中次数。一次完整的缓存查询才算一个事件。

## 用合成操作复查已知轨迹

沿用[实验工具](../README.md)中的 Python 3.11+ 和工作树外输出目录。下面的 `$r` 指已完成的第二轮输出目录，不会重跑设备。

```powershell
$t = 'engine/tools/imaging_next/timing'
& $py -B "$t/test_reuse.py" -v
if ($LASTEXITCODE) { throw '复用检查失败' }
& $py -B "$t/reuse.py" --churn "$r/host1/report.json" "$r/host2/report.json" "$r/host3/report.json"
if ($LASTEXITCODE) { throw '轨迹与已核准基线不符' }
```

只接受锁定的 R2 宿主、合成图、Vulkan 1.2、PV2、2383 及五种指定胶片。复查 [churn.py](churn.py) 的顺序、完整配对、渲染后端及时间汇总。逐片像素摘要必须与第二轮三次独立运行一致。跨设备或构建出现差异时需另做基线审核。每份报告代表一个新进程。打开 50D 并请求第一帧后，初始 A 已在整表缓存，累计 2 次命中、3 次未命中，CAM16 有 2 项，曝光表有 1 项。逐行核对前后快照衔接、占用、四次合并查询及整表未命中数。此处四次为特定版本的实测合计，含 CAM16，不能直接当作四次曝光表查询。

每行字段必须与原采集脚本完全一致。在已核定路线内，按顺序比较每行设置参数、取帧和复取帧的三项原始耗时，拒绝重复批次。数值相等的整数与浮点数视为相同。换片总耗时由前两项相加得到，仅用于一致性校验。此检查用于发现重复计数，不能证明采集来源或防止人为篡改。

## 获准记录的最小格式

先在可信环境独立审核清单、用途与采集完整性。数据保管人只提供去识别的 UTF-8 JSON。以下是虚构的单会话示例，简化的十六进制字符串不能用于实测。

```json
{
  "format": "reuse-v1",
  "approved": true,
  "manifest_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "sessions": [{
    "id": "99999999999999999999999999999999",
    "count": 2,
    "events": [
      {"seq": 1, "table": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "coord": "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd"},
      {"seq": 2, "table": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc", "coord": "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd"}
    ]
  }]
}
```

```powershell
& $py -B "$t/reuse.py" --events $events --expected-manifest $approvedSha
if ($LASTEXITCODE) { throw '离线事件检查失败' }
```

- `$approvedSha` 是独立核准的 B0 清单 SHA-256，不能从待验记录自行抄回。工具核对声明和结构，不鉴定记录来源、授权文件或事件记录端是否完整。
- 每个 `id` 为 32 位小写十六进制随机代号，代表一个从空缓存启动的独立引擎缓存生命周期。共享同一准备缓存的多个文档须按真实查询次序合在一起。清空或重启时另起一组。每组由采集端独立登记 `count`，`seq` 从 1 开始逐条加一。包括打开、预热和其他实际占用该缓存的查询。无法恢复初态或实际顺序时拒收。
- `table` 是完整有效曝光表身份的 64 位小写十六进制摘要，含模型、资源及全部生效设置。缺失时无法可靠模拟其后的四项淘汰，整组不得计入。仅有画布帧、片名或输出像素摘要时不能生成此字段。
- `coord` 是网格、精度、观察者及光谱轨迹、实际白点、算法与压缩参数、资源版本的完整摘要，格式同上。压缩已启用但键不全时写 `null`。关闭压缩写 `"off"`。同一整表不能声明相互冲突的坐标身份。
- 由获准的本地人员保管原始清单。禁止写入路径、姓名、照片、设备号、自由文本等额外字段。成功只输出汇总，错误返回非零。没有合规记录时，日常复用率保持未知。

## 解读输出

- `table_queries` 为窗口内的整表请求数。LRU 容量固定为 4，命中会调整最近使用次序。整表请求数等于 `table_hits + table_misses`。
- `coordinate_queries` 为曝光表未命中且启用压缩的请求数。关闭压缩的未命中记入 `compression_off_misses`，不访问或驱逐唯一的坐标槽。整表命中也不会刷新坐标槽。
- `unknown_keys_on_lookup` 只统计本次查询缺键。空槽首次访问必定不能复用。非空时任一侧键未知，该次记入 `uncertain`，所以一次缺键还会影响下一次查询。区间 `potential_reuses` 从确定可复用次数到该次数加未决次数，`coordinate_misses` 给出互补区间。它们是保守上下界，不是置信区间，不保证所有极值同时可达。
- `potential_rate_per_lookup` 除以坐标查询次数，`potential_rate_per_event` 除以全部整表请求数。分母为零时相应比例是 `null`。按事件汇总，长会话权重更大，不能当作平均用户体验。
- R2 输出分三个重叠窗口。`all` 包含预热，`measured` 去掉首对预热，`target` 在正式窗口内只取最后一步 B→A。过滤只改变分母，始终按原始完整顺序更新缓存。初始 A 参与两级缓存预热，不进入任何窗口的请求数。
- 宿主报告没有逐事件坐标键。按 R2 五片默认开启压缩的条件，只能给出未知键区间。另列的 `if_shared_default_d55` 是按[同一资源和压缩设置下五片共享坐标的 CPU 对照](geometry.cpp)模拟的条件次数。该条件只适用于这组已核对的默认输入。换成钨丝片、改变压缩参数或缺少片种标识时不得套用。报告不含完整压缩参数，需独立核对采集脚本与默认配置。
- 生产代码没有此坐标槽。模拟不代表产品已有命中、可节省的时间或真实换片频度。相同合成路线重复三次只验证可复现性，不能当作三个独立用户。
