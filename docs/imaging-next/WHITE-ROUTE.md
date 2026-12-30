# CR396-STAGE2 · #404 WHITE-CACHE 主线可达性（返修版）

**后端安装/版本根条件与真实前端模拟端口派发路径已观察到；同一进程整表缓存的实际驻留、驱逐与成片未证。** 本项不宣称已完整证明受支持可达，不据此放行冷开、热切、切回、预览或导出。全部动态在隔离输出目录与统一门禁内执行，仅用合成夹具和公开随包材料。

[工具与复跑](../../engine/tools/imaging_next/white_route/README.md) · [#404 原受控错表](WHITE-CACHE.md) · [研究续篇](REVIEW-20261227.md) · [第三版规划](REVISION-3.md) · [看板](BOARD.md) · [台账](WORK.md)

## 0. 范围、版本与停止线

- 原研究项第二轮后备，仅做 #404 WHITE-CACHE 一个判别项；dsh 是唯一研究作者，独立验收判据由验收者掌握，主控统一集成。
- 工作树位于本机研究目录，分支 `research/cr396-stage2-white-route`；固定主线参考只读 `824f5f5e`（桌面版本 `4.0.2`），研究基线 `9fb59147`。
- 跨 M/R 适用范围：`824f5f5e` 与 `9fb59147` 之间 `engine/src/core`、`engine/src/pipeline/pipeline.cpp`、`desktop/src-tauri/src/packs/` 与 `packs.rs` 无差异，后端核心与 pack 结论适用于两者相同的这部分代码；但 `desktop/src/state/session.ts`、`sessionRuntime.ts`、`engine/host/main.cpp` 在两树间有差异，本项前端模拟端口串联只在固定主线 `824f5f5e` 上执行，不声称研究线桌面路径已复验。
- 只用合成夹具、公开随包 profile 与公开资源。未安装到用户环境，未读私库私图或任何原图，集成时只在研究 CI 检出阶段预取审计需要的两个固定提交，未改产品默认、安装检查、缓存、产品代码、依赖锁或测试判据，未重开旧实验，未重复 #404 的受控错表、整表、密度与宿主成片。输出与依赖只在仓外输出目录；系统 npm 缓存只读，前端验证按导出 `package-lock.json` 公开依赖的 integrity 直接定位 `content-v2` 复制到自有根私有缓存，不遍历 `index-v5`、不带入其他依赖或本机请求头，缓存根与各层目录拒绝链接并校验内容摘要；`--out` 原路径在 resolve 前拒绝链接、链接父目录、仓内与非空/旧批且不删除或覆盖旧目标。

## 1. 证据层级与回执口径

| 层级 | 内容 | 位置 |
| --- | --- | --- |
| 直接 CPU 执行（门禁内） | 固定主线原样 `pack_validate.rs`、`pack_install.rs`、`pack_registry.rs`、`pack_install_job.rs` 与 `packs.rs` 的 `profile_roots` 编译为隔离驱动；主线 `profile.cpp` 与 `setup_cache.cpp` 编译为 CPU 探针。在**注册表实际解析的安装根**上核对安装副本、索引、清单、payload 摘要与键 | 输出目录的 `backend/evidence.json`、`backend/receipt.json` |
| 模拟端口前端观察（门禁内） | 固定主线 `824f5f5e` 真实前端业务模块（session、filmActions、sessionRuntime、packRefs、sidecar、stocks、hostLifecycle）运行于真实安装注册表之上；仅 platform/host/pack 端口为模拟并标注，pack 端口调用真实主线 pack 驱动 | 输出目录的 `frontend/frontend-evidence.json`、`frontend/frontend-receipt.json` |
| 静态源码推导（固定锚点） | 104 个静态锚点与 24 个主线 blob SHA-256：选择、固定引用、会话 open/reload、单宿主单引擎、引擎级 `setup_cache` 与键遗漏、默认相机设置、烘焙参考光与别名规则 | `engine/tools/imaging_next/white_route/mainline_audit.py`；回执 `static_audit` |
| 未证 | 真实桌面/Tauri、`clearroll-host`/Vulkan/GPU、同进程整表缓存实际驻留与驱逐、冷开/热切/切回、查看/TIFF16 导出、用户环境安装、真实发生率、官方仓库签名与分发 | 两份证据与两份回执均含 `unproven` 与 `supported_path_fully_established: false` |

摘要口径：`receipt.json` 与 `frontend-receipt.json` 中的 `evidence_sha256` 是对应 `evidence.json` / `frontend-evidence.json` 文件的 SHA-256，不是回执文件自身的摘要；回执文件如需核对应另行计算其文件摘要。`supported_path_fully_established: false` 已同时写入后端与前端两份证据及两份回执，并随回执字段实核。

## 2. 后端直接观察

### 2.1 真实校验入口

- 主线 `pack_validate.rs` 对 `profile` 包只接受恰好一个 `files/<stock>.json`（4 MiB 上限），要求 `info.stock` 等于文件名、`data.wavelengths` 为 380–780 nm 每 5 nm 共 81 点、`log_sensitivity`/`channel_density` 81×3、`log_exposure` 递增及密度曲线匹配；**校验不读取也不限制 `info.reference_illuminant`**。
- 实测：合成 A（D55）、B（D65）、缺省参考光（`custom_missing`）、未知参考光 `D99`（`custom_unknown`）四份 payload 均通过主线 `validate_payload`；改坏波长首点按 `wavelengths` 原因拒绝，`derived_from` 简化别名按 `metadata` 原因拒绝。
- 引擎侧 `profile.cpp` 缺省 `reference_illuminant` 为 `D55`；`standard_illuminant` 只接受烘焙表 `A/D50/D55/D65/D75/E/Incandescent/Kinoton 75P` 及 `BB<temp>`/`T`/`K75P`/`TH-KG3`/`TH-KG3-L` 规则。`D55`、`D65` 均在主线资源 `spektrafilm_constants.bin` 中。作者套件对 `D99` 只实测到校验器接受与 `load_profile` 读出字符串 `D99`；烘焙表缺少 `D99`、建管线时在 `standard_illuminant` 拒绝，以及 `T`/`Incandescent`、`K75P`/`Kinoton 75P`、`BB<temp>` 等效别名规则，均属源码推演。独立批 `CR396S2-Q2-R1build03` 实测 `T`/`Incandescent`、`K75P`/`Kinoton 75P` 与 `D99` 拒绝，未实测 `BB<temp>`（见独立记录，不由作者套件声称已跑）。

### 2.2 安装、注册表、有效根与副本核对

- 主线 `pack_install.rs` 用 `installed_profile_stocks(root, &id)` 检查其他包已占用的片名；`pack_registry.rs` 对候选同 id 跳过（*An update is allowed to retain its own stock id*）。因此同一非内置包 id 可同时保留多个版本且共用同一片名；同一版本不同字节、其他 id 抢同名、覆盖内置名、清单长度或摘要不符、波长网格错与简化别名均拒绝且不改索引或生效版本。
- 实测（合成包 id `org.example.white-route`，片名 `custom`，版本 `1.0.0`/`2.0.0`）：A → B 升级后 active 为 B、installed 为 `[B, A]`，A 目录与 payload 摘要不变；相同字节重装幂等；A 变更字节、其他 id 同片名、内置 50D 遮蔽、清单长度错、摘要错、坏波长、简化别名均按对应原因拒绝且索引与目录不变。
- 安装副本与有效根：`profile_roots` 只在 `installed_manifest_if_usable` 通过时返回该固定版本的 `files` 目录。实测解析 A/B 根均为实际安装目录 `<packs-root>/<id>/<version>/files`，`index.json` 中两版的 `manifestSha256` 与磁盘 `manifest.json` 一致，manifest 中 payload 摘要与磁盘 payload 一致，且分别等于合成夹具 A/B 字节；根上加载的 profile 参考光为 D55/D65。缺省参考光与未知参考光也以独立可安装包经注册表解析实际根后验证：缺省加载为 D55，未知 D99 作为字符串加载但随后被烘焙表规则拒绝。
- 在同时安装 A、B 的对照根停用后，A/B 两版解析均被阻断；启用未安装版本 `9.9.9` 被拒绝，启用已知 B 恢复；显式卸载 A 后 B 仍可用而 A 的已存引用被阻断，不静默换版本。内置名遮蔽无法由安装器产生，因此“内置资源优先于额外根”的对照只在明确标注的**非注册表手工边界根**上观察，不当作受支持路径证据。
- 合规本地包与官方包的关系：合成包是自制本地 ZIP 夹具，经主线正式本地文件安装入口和完整校验安装；它不是官方仓库发布包，未使用也未伪造官方签名、索引或分发背书。本地 ZIP 安装成功只证明该受支持入口的校验与注册行为，不等于官方内容包签收。

### 2.3 整表键与缓存条件（CPU 探针与静态推导）

- 在注册表解析的实际安装根上，主线 `load_profile` 加载 A（D55）与 B（D65）的数据摘要相同（`eb142d8757b8d1d6`），窗口/曲面摘要相同；主线 `tc_lut_key` 对两者产生完全相同的键（`custom|29f59c4ff1d940ef|w1|s0|b0|cxy,0,1,6|6aced8c2f417140a|92727b1274cea9c7|f4:0`）。在内存中只改参考光键不变；改感光数组、窗口/曲面参数、窗口/曲面开关、模糊、压缩或片名任一项键均改变。
- 静态锚点：`tc_lut_key` 包含片名、感光数组摘要、窗口/曲面开关、模糊、输入压缩、窗口与曲面参数摘要、第四层参数，遗漏有效参考光；管线用缓存返回的表与**本次** `film.info.reference_illuminant` 计算 `tc_b_matrix`；`spk_engine` 持有 `profile_roots` 与 `SetupCache setup_cache`，`spk_engine_set_profile_roots` 只替换根列表，`spk_set_params` 重建管线仍传同一个 `engine->setup_cache`，引擎源码中没有清理或重新赋值 `setup_cache`。
- 默认相机设置下 `camera.filter` 为空且 `filter_uv[0]`/`filter_ir[0]` 为 0，`film_sensitivity` 在滤镜与 UV/IR 分支前返回，因此仅换参考光时感光数组逐位相同、键相同。若 `camera.filter` 命中已知滤镜名（`hanatos.cpp` 只匹配 `kCameraFilters` 中的名称）或 UV/IR 强度大于 0，`film_sensitivity` 会读取参考光；**依赖不等于对任意具体配置都必然改变键，需逐配置验证键是否相同**；默认设置下不触发该依赖，不能把非空滤镜一概列为确定阻断。
- 缓存四槽 LRU 与“四个其他不同键会逐出旧表”仅来自源码静态推导（`kMaxLuts = 4`、命中时 `std::rotate` 置前、插入后超限 `pop_back`）；实际驱逐未在本关运行或观察。
- 等效参考光别名与派生配方分开：`T` 与 `Incandescent`、`K75P` 与 `Kinoton 75P` 在 `standard_illuminant` 中解析为同一烘焙光谱，`BB<temp>` 为黑体别名；两版分别使用等效别名与规范名时正确表相同，不构成错表条件。该映射与 `D99` 被阻断在作者套件属源码推演；独立批 `CR396S2-Q2-R1build03` 实测 `T`/`Incandescent`、`K75P`/`Kinoton 75P` 与 `D99` 拒绝，未实测 `BB<temp>`，`BB<temp>` 仍仅源码推演，分列不混用。`derived_from` 是另一种“派生配方”别名，只带 `info` 与基片引用；主线 pack 校验要求完整渲染数据，因此这类 payload 被安装校验以 `metadata` 拒绝，不能当作受支持内容包。

## 3. 真实前端模拟端口串联

- 在仓外隔离目录用 `git archive` 导出固定主线 `824f5f5e` 的 `desktop/assets/scripts/schema` 与字体，系统 npm 缓存复制到自有根后离线 `npm ci --offline --no-audit --ignore-scripts --no-fund`，日志与依赖都在自有根。运行真实主线前端模块，仅 platform/host/pack 端口为模拟并在输出中标注；pack 端口调用编译后的主线 pack 驱动读取真实安装根，`fetch` 桩读取导出的主线 `StockCatalog.json`，无网络。
- 逐事件观察（真实安装根、真实侧车编解码、真实会话调度；模拟端口回执标注）：
  1. 预置 A 已安装、active 为 A、installed `[A]`；`boot` 后目录中 `custom` 的 pack 引用为 A。
  2. 新图 `photo1` 经真实 `selectFilmStock('custom')`：观察 `setProfileRoots([rootA])` 先于 `setParams`，增量同时含 `film_stock: custom` 与 `print_stock: kodak_2383`，参数请求根为 `[rootA]`；侧车保存 `packs.film={id, version:1.0.0}`；根上安装 profile 为 D55。
  3. 经真实主线本地安装器安装 B 后调用真实 `refreshPackCatalog()`：目录 pack 引用变为 B，而旧图 `photo1` 的已存引用仍为 A；随后 `requestPrint()` 走同会话 reload 分支：观察到 `setProfileRoots([rootA])` 与 `setParams`（同一会话、两项片名同发、根 `[rootA]`），**没有 `open`**。
  4. 新图 `photo2` 选择 `custom`：观察 `setProfileRoots([rootB])`、`setParams` 同发两项片名、根 `[rootB]`，侧车保存 B 引用；根上安装 profile 为 D65。
  5. 跨图 `open`：切回已存 `photo1` 观察 `setProfileRoots([rootA])` + `open`（路径 `photo1`、参数含两项片名、根 `[rootA]`），期间请求事件无 B 根；再切到已存 `photo2` 观察 `setProfileRoots([rootB])` + `open`（根 `[rootB]`），期间请求事件无 A 根。
  6. 旧图 `photo1` 再次选择同名 `custom`：真实 `filmActions` 未变片名保护保留旧引用 A，没有切到 B 根；普通调节 `setAdjustments` 触发 `renderView`，引用与根仍为 A。
  7. 保存后模拟应用重启（新模块图、同一模拟侧车存储、同一安装根）：`boot` 后目录 active 为 B，重开 `photo1`/`photo2` 分别按保存引用走 `open` 到 `rootA`/`rootB` 与 D55/D65；`photo2` 再经 `refreshPackCatalog` + `requestPrint` 观察同会话 reload 到 `[rootB]` 且无 `open`。最终注册表 active 为 B、installed `[B, A]`。
- 该串联证明真实主线前端模块在上述合成安装/选择/重开/调节/重载操作下实际派发的根、两项片名与会话形态，且 open 与同会话 reload 分列；但它依赖模拟 platform/host/pack 端口，**不是真实桌面、真实宿主或同进程引擎缓存驻留的观察**。

## 4. 边界、人工绕过与未证

| 类别 | 判断 |
| --- | --- |
| 已直接观察的后端与前端派发条件 | 同一非内置包 id 保留两个版本，同一片名，仅 `reference_illuminant` 由 D55 改为 D65；经本地 ZIP 正式入口安装，安装副本/索引/清单/有效根关联一致；真实前端模块在模拟端口下按已存引用走 open 或同会话 reload 并发送正确根与两项片名；主线 `tc_lut_key` 在注册表实际安装根上对两版键相同 |
| 产品明确阻断（实测拒绝且状态不变） | 覆盖内置片名；其他包 id 占用同名；同一版本改字节；清单长度/摘要不符；波长网格错（`wavelengths`）；`derived_from` 简化别名（`metadata`）；缺失/停用/未安装版本（阻断且不静默换版本）；未知版本启用被拒绝 |
| 条件不成立或等效，不是确定阻断 | 缺省参考光回落 D55（两版都 D55 则表相同）；未知参考光 `D99` 被烘焙表拒绝属作者源码推演、独立批实测 D99 拒绝，不生成错表；镜头滤镜命中已知名称或 UV/IR 强度大于 0 时感光数组可能依赖参考光，是否改变键须逐配置验证，不能一概视为确定阻断；等效参考光别名 `T`/`Incandescent`、`K75P`/`Kinoton 75P` 产生相同光谱（作者源码推演，独立批实测这两对），`BB<temp>` 仅作者源码推演、独立批未实测，均不构成错表；四个其他不同键逐出四槽旧表仅源码静态推导，实际驱逐未证 |
| 仅人工绕过（未作为受支持路径） | 直接改写已安装包 payload/manifest 或 `Packs/index.json`；手填 sidecar 固定引用；绕过注册表向宿主直发任意 `profile_roots`；把未注册目录当版本根；内置名遮蔽的“内置优先”对照只在标注的非注册表手工边界根上观察 |
| 未证（保留缺口） | 真实桌面/Tauri、真实 `clearroll-host` 与 Vulkan/GPU、同一引擎 `setup_cache` 的实际驻留/命中/驱逐、冷开/热切/切回、查看/TIFF16 导出、用户环境安装、真实发生率、真实内容包仓库签名分发与官方背书 |

## 5. 结论与停止

- **结论收窄：后端安装/版本根条件与真实前端在模拟端口下的 open/reload 派发路径已观察到；同进程引擎缓存驻留与成片未证，不能宣称已完整证明受支持可达。** 两份工具证据与回执均写明 `supported_path_fully_established: false` 并保留未证清单。
- 保持原边界：不改默认、安装检查、缓存、产品代码、依赖锁或验收判据；不重开旧实验；不重复 #404 受控错表；未获主控安排前不运行真实桌面、GPU、冷热、预览或导出。后续设备批若获放行，应只沿本项新增合规路径，沿用原宿主/资源停止线；出错、超线、设备异常或归属不清即停并保留整批。

## 6. 文件与复跑

- 新增/修改：`engine/tools/imaging_next/white_route/{README.md,mainline_audit.py,white_route.py,frontend_probe.py,harness.rs,probe_profile.cpp,probe_setup_key.cpp,frontend_integration.test.ts}`，`engine/tests/imaging_next/white_route/{test_white_route.py,test_frontend_probe.py}`，本文件及本项看板/台账条目。
- 复跑命令见[工具说明](../../engine/tools/imaging_next/white_route/README.md)：纯 Python 单元测试、后端 `white_route.py verify`、前端 `frontend_probe.py verify`；本机动态批次整批经统一门禁并保留锁、准入与隔离，输出目录在仓外且每次新建。原有研究套件证据（研究 01 的 1622 项与 02 独立工具链 69 项）保持原样，不因本项返修覆盖。
