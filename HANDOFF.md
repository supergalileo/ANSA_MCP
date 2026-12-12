# HANDOFF — 接手 CAEWeave 前先读这里

> 给下一个会话（人或 agent）的交接说明。目标：读这一份 + 三个文件，5 分钟内能改代码、能判断改动是否安全。
> 最后更新：2026-12-12（以 `CHANGELOG.md` 顶部一节为准）
>
> 命名：项目 2026-12-12 起叫 **CAEWeave**（智能 CAE 工作流自动化工具集）。
> **ANSA MCP** 降为「ANSA 连接器」的名字，模块名 `ansa_mcp_server.py`、22 个工具名、
> `ANSA_MCP_*` 环境变量、`ansa-mcp` 命令**都没改**——改文档时可以写 CAEWeave，
> 但不要动这些标识符，动了就破坏兼容。

## 0. 当前状态（30 秒版）

| 项 | 值 |
|---|---|
| 最新提交 | `git log -1` 为准；推送后 CI 四个 job 应为绿（红叉只出现在 12-05 中午 mcp 2.x 兼容那几次尝试） |
| 技能 | 十个：中面网格 / 螺栓 / 焊缝 / 焊点 ACM / 胶粘 adhesive / 衬套 / **刚度·模态工况头文件 VTD-DS-071** / **料厚灵敏度 DSA** / **叠层壳拓扑优化** / **流程编排**（后四个不吃 ANSA） |
| 今天做完（12-07） | 修完 6.0 的四项：拆分多实例丢几何、`seam_final` 不导出 deck、遮蔽无自检（新增 `tools/check_shadowing.py` + CI）、`parallel_batch --reset`。拆分修复经 ANSA 24.1.2 实测（双位置文件 2 PSHELL / 12 面 / bbox 160 mm）。**第二轮全量审查又修六处**：`ANSA_HOME` 自动发现（连同 doctor 扫盘 + 认配置）、导出/保存回读字节数、`ansa_shutdown` 从未优雅退出（`session` 未注入）、`ansa_open` 对 CAD/`.ansa` 的 `merge` 假承诺（实为整库替换，现需 `confirm`）、空模型 `verify` 报 `pass`、ANSA 崩溃只说「连不上」。**第三轮（12-08）**：`attach` 连错端口会掐掉在用的会话、自动启动无提示、`get_entity_values` 查不到就抛 traceback（改完还返回过空结果）、`mesh` 空操作报 ok、docstring 的 `NODE` 应为 `GRID` |
| 上一次实测工作区 | `<workdir>/hm/BIW_run_20261205/`（BIW 553）、`<workdir>/hm/class5_run_20261206/`（副车架，含 README）—— 本机已清，需要时重新生成 |
| 12-09 补 | 体积门（`volume_geom.py` / `volume_check.py` / `make_summary.py --geom`）、`--target` 目标尺寸参数、连接侧四处修复；本机 `~/.workbuddy/skills/` 的三个 skill 已整体换成仓库 HEAD，**别再用绝对路径 exec 旧副本**（见 §7） |
| 12-10 补 | 第七个技能 `biw-thickness-sensitivity` 继承进仓库并修掉 11 个缺陷（最狠的是把模型整段抄进 bulk → `#2452`，以及"每侧两个加载点"时扭矩算一半）。class5 静力 13 s / DSA 18 s / K=45 239 N·m/deg（dK/dt 与有限差分差 1.2 %）；Model3 34.5 min / K=10 111 N·m/deg / Top5 +5.38 %。新增 `tests/test_build_deck.py`（当时 63 checks，现 78），`test_no_abs_paths` 改为先剥 URL |
| 12-12 补 | `supergalileo/biw-skills` 并入：第八个技能 `biw-stiffness-header`（VTD-DS-071 扭转/弯曲/模态三工况，`scan_rbe2.py` + `build_cases.py`）。并入时**同类 bug 又中了一次**：`line[:8]` 取 `BEGIN BULK` 得 `"BEGIN BU"`，跟 `"BEGIN"` 比永远不等，带工况段的模型会被当裸 bulk → 新 deck 两份 `BEGIN BULK`。另补撞号检测（同号 `SPC1` 在 Nastran 是并集不报错）、死代码、RBE2 计数。新增 `skills/biw-stiffness-header/tests/test_build_cases.py`（72 checks） |
| 12-12 补（晚三） | 第十个技能 `biw-optimization-workflow`：只做编排（G0 基线 → G1 候选件 → G2 叠层 config），`plan.json` 钉住扭矩/座点/测量点/单位/K0 与 git 版本；门禁：DSA 的 k0 与 G0 差 >1% 停、候选件为空停、G2 未收敛则报告禁止写「刚度提升」。kg 预算原样传给 overlay，体积分数由 overlay 自己折算（它才知道面积与密度）。29 checks；G2→G3 未端到端验证 |
| 12-12 补（晚二） | `biw-thickness-sensitivity` 三个 P0：①多工况刚度约束从单一 `constraints.lower` 改为 `lower_by_case.<LABEL>`（KTOR N·m/deg 与 KBEND N/mm 共用一个下界必然失效），缺工况直接报错；②多工况 + `objective=stiffness` 直接拒绝（`DESOBJ` 只能一个，其余工况不会进 `.sens`）；③`response_sign` 显式定符号，删掉「90% 为负就整体取正」的统计翻转（会把真实负灵敏度洗成正的），`.sens` 块长度/响应名对不上一律失败，不再按量级猜。④`run_optistruct` 清理并校验 `.out/.0.sens/.slk` 三件套（只删前两个时，旧 `.slk` 会让排序对着上一次的响应名）。测试 63→78 checks |
| 12-12 补（晚） | 第九个技能 `biw-overlay-topology`（叠层壳拓扑优化）：候选钣金件复制一层、**共用原节点**、新单元号、按材料分 PSHELL（T0=0），体积分数约束下最小化柔度。Model3 实算：407 303 设计单元 / 13.83 m² / 79.2 kg 全保留，体积分数 0.1 → 7.9 kg；datacheck 8 583 608 DOF 与基线一致（证明无新节点）。卡片坑：自由格式 9 字段上限、DTPL 每卡 ≤6 PID 且 PID 不能续行、`MEMBSIZ` 走 `+` 续行、新编号要避开 CHEXA。新增 `test_overlay.py`（32 checks） |
| 下一步 | 6.1 的**包边**（`Hemming_Type`，接口与缝焊同源但未验证）；class5 若要用仓库版 `split_step` 重跑，注意它把 N 个实例放进**同一个 STEP**（补 SRR），和 12-08 临时方案「每实例一个 .stp」输入格式不同 |

## 1. 先读三个文件

| 顺序 | 文件 | 为什么 |
|---|---|---|
| 1 | `README.md` | 项目是什么、22 个工具、8 个 skill、已知限制 |
| 2 | `CHANGELOG.md` 顶部 3 节 | 最近改了什么、为什么，含负结果 |
| 3 | `tests/README.md` | 哪些测试能随手跑、哪些要占 license |

不需要读历史提交。需要某个决定的来龙去脉时，`CHANGELOG.md` 里基本都有。

## 2. 五分钟自检（不启动 ANSA、不占 license）

```bash
python ansa_doctor.py                              # 环境是否可用；0=可用 1=配置要改 2=没 ANSA
python tests/test_ledger.py                        # 47 checks
python tests/test_checks.py                        # 25 checks
python tests/test_baseline.py                      # 7 checks
python tests/test_doctor.py                        # 20 checks
python tests/test_launch_home.py                   # 9 checks（ANSA_HOME 解析）
python tests/test_fmt.py                           # 13 checks（结果格式化契约）
python tests/test_sync_skills.py                   # 19 checks（技能安装副本同步）
python tests/test_no_abs_paths.py                  # 5 checks（文档里不许有盘符路径）
python tools/sync_skills.py --check                # 安装副本与仓库是否一致（应为 0）
python tests/test_shadowing_check.py               # 13 checks
python tests/test_mcp.py                           # stdio 契约，22 工具
python tools/check_shadowing.py                    # 模块名遮蔽（F823 类），应为 0 hit
python skills/ansa-midsurface-mesh/tests/test_nas_checks.py
python skills/ansa-midsurface-mesh/tests/test_material_binding.py
python skills/ansa-midsurface-mesh/tests/test_delivery_io.py
python skills/ansa-midsurface-mesh/tests/test_process_part_glue.py
python skills/ansa-midsurface-mesh/tests/test_split_instances.py        # 23
python skills/ansa-midsurface-mesh/tests/test_split_classes.py          # 38
python skills/ansa-midsurface-mesh/tests/test_parallel_batch_reset.py   # 15
python skills/ansa-midsurface-mesh/tests/test_volume_check.py           # 13, volume gate
python skills/ansa-midsurface-mesh/tests/test_target_length.py          # 7, --target plumbing
python skills/ansa-seam-weld/tests/test_seam_final_export.py            # 19
python skills/ansa-seam-weld/tests/test_connection_fixes.py             # 10, fake entities
python skills/ansa-bolt-connection/tests/test_bolt_files.py              # 4, fake ansa module
python skills/ansa-spot-weld/tests/test_spot_audit.py
python skills/ansa-spot-weld/tests/test_spot_verify.py
python skills/ansa-spot-weld/tests/test_spot_build_glue.py       # 21
python skills/ansa-adhesive-connection/tests/test_adh_audit.py    # 13
python skills/ansa-adhesive-connection/tests/test_adh_verify.py   # 11
python skills/biw-stiffness-header/tests/test_build_cases.py      # 72, VTD-DS-071 三工况
python skills/biw-thickness-sensitivity/tests/test_build_deck.py  # 78, DSA deck/parse
python skills/biw-overlay-topology/tests/test_overlay.py          # 53, 叠层设计域 + .dens
python skills/biw-optimization-workflow/tests/test_workflow.py    # 29, 编排门禁
```

全部应为 0 退出。CI（`.github/workflows/offline-tests.yml`）跑同一组，矩阵是
Python 3.10/3.11/3.13 × mcp 1.x，外加 3.11 × mcp 2.x。

需要真 ANSA 的只有两条，别在 CI 里跑：`tests/test_server.py batch`、`tests/test_gui_tools.py`。

## 3. 目录职责

```
ansa_mcp_server.py     FastMCP 服务，22 个 @mcp.tool；工具实现都在这一层
ansa_iap.py            IAP 协议层（官方参考实现有 3 个 bug，这里是重写版）
ansa_ledger.py         operation_id 幂等台账（success/pending/unknown/partial/failed）
ansa_checks.py         快照 / 差异 / 结构自检的注入脚本
ansa_doctor.py         安装诊断：找 ANSA、校验 mcp.json、打印可粘贴片段
skills/                十个技能；ansa-midsurface-mesh 最大，焊点/胶粘是 12-05 新增，
                       biw-thickness-sensitivity（12-10）与 biw-stiffness-header（12-12）
                       纯求解器侧，不依赖 ANSA
  └─ scripts/nas_checks.py       导出后自证（读 .nas 回来判门禁）
  └─ scripts/material_binding.py  项目材料写入 MAT1 并回读
  └─ scripts/delivery_io.py       staging → 原子发布；失败件进 _failed/
tests/                 服务端测试 + baselines/（可执行基线）+ manual/
tools/                 build_api_index.py（API 索引）、switch_ansa.py（切版本）
```

## 4. 这个仓库的约定（改动时必须遵守）

1. **版本号就是日期**，只写在 `CHANGELOG.md` 顶部；README/USAGE 不自带版本号。
2. **每次改动同步文档**：行为变了 → `CHANGELOG.md`；命令变了 → `USAGE.md`；接口/参数变了 → `README.md` + 对应 `SKILL.md`。文档里不写易失效的行号，引用用章节名。
3. **小步提交**，一个逻辑一件事，中文 commit，附「为什么」。推送前跑第 2 节的离线测试。
3b. **改了 `skills/` 就同步安装副本**：`python tools/sync_skills.py`（pre-push 钩子已装，推送时自动跑；`--check` 可随时核）。安装副本落后于仓库的代价见第 7 节。
4. **新增功能必须带离线测试**：不启动 ANSA、不依赖网络、只用标准库或 `mcp`。真实 ANSA 的部分写成 `tests/manual/` 或标注需要 license。
5. **写操作必带 `operation_id`**；工具返回末尾保留 `evidence:` 一行，`engineering` 永远不自动升级。
6. **导出物才是交付物**：`.nas` 必须能通过 `nas_checks.py`；材料表没有该件号就拒跑，不回退导入占位值；失败产物进 `_failed/`，绝不出现在交付路径。
7. **mcp 1.x 与 2.x 都要能跑**：服务端用 `try FastMCP / except MCPServer` 双导入；测试里访问协议字段用 `field(obj, camel, snake)`（v2 全改蛇形）。
8. **技能脚本的兄弟模块**通过 `sibling(name, params)` 按绝对路径加载；`scripts_dir()` 的优先级是「显式参数 → 环境变量 → `__file__` → 从 cwd 向上找仓库 → `~/.workbuddy/skills`」。不要改成依赖 `sys.path`。
9. **不要给仓库套中间层目录**（曾经套过 `MCPandSKILL/`，导致 GitHub 首页 README 消失，已回退）。分发用 `git archive`。
10. **连接件不属于中面管线**：`split_step.py` 按族分文件夹（`02_fastener` / `03_weld_seam` / `04_weld_spot` / `05_glass` / `06_nonmetal` / `07_adhesive` / `08_bolt` / `09_bushing` / `10_unknown` / `11_solid`），**只有 `01_sheet` 进 `parallel_batch` / `process_folder`**。判定用名称优先、几何兜底，`test_split_classes.py` 锁住词序。实体网格件（铸件/锻件）只按名称进 `11_solid`——包围盒分不出深拉盒与铸件，真正的墙厚判定在 `process_part.py` 的 `not_sheet_metal`。
11. **不写机器相关的绝对路径**：文档/示例用占位符（`<case>` / `<out>` / `<repo>` / `<盘>:\...`）或仓库相对路径；真路径由参数或环境变量传入。代码里需要候选安装目录时，用「盘符 × 模板」生成（`ansa_doctor.INSTALL_TEMPLATES`、`parallel_batch._ANSA_TEMPLATES`），不要写具体盘符的 `Program Files\...`。`tests/test_no_abs_paths.py` 扫描活文档，`CHANGELOG.md` 作为历史记录豁免。

## 5. 已知未验证（别当成已验证去汇报）

| 项 | 状态 |
|---|---|
| ANSA 侧 `SetEntityCardValues(MAT1, {E,NU,RHO,Name,G})` | 只在 fake base 上测过；真实 ANSA 的字段名需第一次实跑确认（看 `log["material_binding"]`） |
| mcp 2.x | CI 全绿（含 stdio 契约），但没有在真人客户端里跑过 |
| 540 件基线 | 文档推导值，本机没有源模型；`test_baseline.py` 只验证基线与门禁，不复跑网格 |
| ANSA 23.x | 声明支持，仅在 24.1.2 上实测 |
| 焊点 ACM 的层数与元素数 | 24.1.2 上实测（2T 1 砖 / 3T 2 砖 / 4T 3 砖）；23.x 未跑 |
| 焊点 5T | 全量里只有 9 个，样本外推，未单独验 |
| 胶接只接两块板 | 是 ANSA 的限制（第三串连通性被静默丢弃），不是我们的取舍；3 层以上要按对建，未实现 |
| 胶厚的 0.3 mm 强制 | 只在 24.1.2 上跑过；`SpecifyGap` 是 session 级默认值，同会话第二次设会覆盖 |
| 胶型三分 | 是**按几何实测**分的（FOAM / 窄长条 / 胶块），库里没有类型标注；玻璃胶无法识别 |
| 缝焊的连接侧车 | 采集代码已加，`SeamLine_Type` 是否满足「容器 part id == 连接 id」**未实测**；规则不成立时 `conn_map.with_fe == 0` 并打印 `!!` |
| 焊点/胶粘侧车 | 20 点 / 20 件子集真跑通过（37 砖、338 砖逐位对平）；**全量 4 734 点还没带侧车重跑过**，已交付的两份 deck 没有侧车 |
| class5 副车架的网格与焊缝 | 全链路真跑（24.1.2），但材料是假设的 `STEEL_DC04`（E 210000 / ν 0.3 / ρ 7.85e-9），**没有项目材料表**；装配 deck 有 29 条 <1.5 mm 短边（最短 0.266 mm）未处理，源头是焊缝节点插入切壳（壳 +143 与之吻合） |
| 体积门的几何基准 | `volume_geom.run()` 需真 ANSA，只有 `shell_volume()` 用 fake 实体离线测过；25 件 class5 实测偏差 -0.90% ~ -0.09%（均值 -0.44%），**没有在其他车型/其他壁厚上验证过**。厚度内外同时偏的情况这道门抓不到 |
| 焊道分块兜底（`seam_chunks`） | 22 条难接焊缝切 97 段，只有 13 段接上；成功率低，别当作最终手段，只在「单板凸台/加强筋」处兜底 |
| 料厚灵敏度的 Model3 全链路 | ✅ 已实算（12-10）：204 MB deck、34.5 min、51 GB scratch（out-of-core）、K=10 111 N·m/deg、Top5 +5.38 %，与 12-09 手搭 deck 的报告逐位对齐 |
| 料厚灵敏度的 `objective=mass` + 贴近基线约束 | 只验证了"宽界不出刚度块"；"贴近基线出块"沿用 `references` 旧实测，本次没重跑 |
| 料厚灵敏度的弯曲工况 `KBEND` / `NEGKBEND` | 卡片按同一套规则生成，没有实算过 |
| `biw-thickness-sensitivity` 的多工况 `lower_by_case` | 只在文本夹具上验证卡片与拒绝逻辑，**没在真实模型上跑过多工况 mass 模式**（12-10 的 Model3 是单工况 DSA） |
| `.slk` 完整性校验 | `cleanup_stale` / `from_this_run` / `has_names` 都有离线测试，但**没有在真实 taskkill 截断场景下复现**过（不敢说已经堵住所有截断） |
| 模态灵敏度 | **未实现**，技能描述里的「模态响应」已删；`FREQ`+`EIGRL`+振型追踪属独立子模块 |
| `biw-overlay-topology` 的多材料质量预算 | **未实现**：`budget.mode=mass` 直接拒绝。`DRESP1 MASS` 要 PID 列表跨续行，该卡片没在 OptiStruct 2020 上实跑过；现在只用体积分数 |
| 叠层设计域的 INCLUDE / 大字段 / 未支持单元预检查 | 只在合成夹具上验证（include 递归、`GRID*` 16 列、`CQUAD8` 拦截）；**没有在真实多文件整车 deck 上跑过** |
| 叠层拓扑的刚度增益 | 共面共节点：面内偏高、面外缺平行轴（`2D` 对 `8D`），净误差方向不确定。Model3 只跑到 quick 8 轮，且未做第三阶段真实偏置+焊点复算 |
| 焊接螺母与橡胶件的处理 | class5 里按接口处理（不进壳网格、不建 CBUSH/CBAR），**这是判断不是验证**：对偶件不在模型内，没有两侧结构可连 |

## 6. 待办（按优先级）

### 6.0 这四个已于 2026-12-07 修完（当初的复现步骤留着，别再踩）

1. ✅ **`split_step.py` 丢多实例**（原最严重项）
   源 STEP 里一个 product 只有一个 BREP 表示，位置由 N 条 CDSR 给出，旧实现只写第一份。
   class5 上 16 条双实例焊道各只出 1 份几何（`JA10-34-8P8.stp` 里 `MANIFOLD_SOLID_BREP`
   = 1，而 CSV 写着 装配实例=2），31 个紧固件实例只剩 5 个文件。
   现由 `instance_placements()` 收全部位置、`clone_geometry()` 复制几何并追加进
   `SHAPE_REPRESENTATION` items；ANSA 24.1.2 实测双位置文件 = 2 PSHELL / 12 面 /
   bbox `[0,0,0,160,60,60]`。CSV 新列 **导出实例**。
   测试 `skills/ansa-midsurface-mesh/tests/test_split_instances.py`（含自造双位置 STEP，
   也可直接拿来给 ANSA 导入）。
2. ✅ **`seam_final.py` 不认 `PARAMS["nas"]`**
   `run()` 现在加 `nas` 分支：`OutputNastran` 后读回文件数 RBE2/GRID，RBE2 少于模型里
   的双节点 RBE2 抛 `MCP_VERIFY_FAILED:`，空文件也抛。测试 `test_seam_final_export.py`。
3. ✅ **遮蔽类 bug 无自检**
   `tools/check_shadowing.py`：AST 检查「函数内先读后赋值模块名」，CI 已接入，
   `tests/test_shadowing_check.py` 验证它抓得到真 bug 且全库 0 命中。
   先赋值后读取、参数、`global` 都不报 —— 别把规则改宽，否则误报会淹没它。
4. ✅ **`parallel_batch` 无 `--reset`**
   续跑读 `_progress.jsonl` **和** `_driver/wN.jsonl`，只删前者会打印
   `already recorded N, todo 0`。`--reset` 在算 prior 之前清两处，保留 `slices/`。
   测试 `test_parallel_batch_reset.py`。

### 6.1 之后

1. **包边**：`Hemming_Type`，接口与缝焊同源但未验证。
   点焊（`ansa-spot-weld`）与胶粘（`ansa-adhesive-connection`）已于 2026-12-05 完成。
2. **胶接的失效表示**：现在只有 adhesive 刚度砖；要做胶层失效得换 COHESIVE / CELAS，接口同源未验证。
3. **`benchmarks/`**：把 540 件数据变成可复现的 20 件子集（合成或脱敏几何 + 期望产出 + 一键脚本）。卡在「哪些模型能脱敏出仓库」。
4. **版本矩阵**：23.0.0 / 24.1.2 / 25.x 各跑一次 smoke（ping + `ansa_status` + 小网格），做成表格而不是口头声明。
5. **网页侧**（API 做不了，需管理员）：About 描述仍是单技能文案、topics 为空、Discussions 未开。
6. **`biw-overlay-topology` 后续**（按评审清单）：多材料质量预算（`DRESP1 MASS`，需先在
   2020 上验卡片）、多预算（1/2/3/4 kg）批量优化与方案对比报告、真实加强板 + 点焊连接
   建模（第三阶段）、用灵敏度先筛候选件再自动建叠层设计域。

## 7. 踩过的坑（省你半天）

- **复制的 BREP 表示必须有自己的一条 `SHAPE_REPRESENTATION_RELATIONSHIP`**：  把一个新 `ADVANCED_BREP_SHAPE_REPRESENTATION` 挂进 product 的 `items` 还不够，
  ANSA 会静默只认第一个 body（class5 实测：文件里 2 个 `MANIFOLD_SOLID_BREP`，
  导入只得 1 PSHELL / 6 面）。改 context 也没用，补 SRR 才有 2 PSHELL / 12 面。
  自造 fixture 若 `items` 里只有 BREP 表示，会绕过这个条件给假绿灯 ——
  fixture 里得放一个 `AXIS2_PLACEMENT` 在前面，像 CATIA 那样。
- **一个 product 的几何位置不在几何里，在 `CONTEXT_DEPENDENT_SHAPE_REPRESENTATION`**：
  源文件对该 product 只有一个 BREP 表示，N 个位置靠 N 条 CDSR。
  `instance_transforms()` 只记第一个到达的变换（分类要的就是这个，别改），
  导出走 `instance_placements()`。
- **`seam_final` 的 `nas` 参数会读回文件数 RBE2**：deck 里 RBE2 少于模型的
  双节点 RBE2 就抛 `MCP_VERIFY_FAILED:`，这是有意为之，不是误报。
- **GitHub CI 装最新依赖**：mcp 2.x 会顶掉 1.x；锁版本要写在 `requirements.txt` 里，不能只靠本机环境。
- **`bash -e` 会让「预期非 0 退出码」的测试步骤直接失败**：捕获退出码前先 `set +e`。
- **文件编码/行尾**：仓库里混有 CRLF/LF，`git add` 会提示；功能不受影响，不要为了消除提示批量重写文件。
- **`~/.workbuddy/skills/` 是安装副本，不是仓库**：它不会跟着 git 提交更新。12-08 的 class5 全链路跑在 11-17 ~ 12-05 分批复制的旧快照上，把 12-07 已修的多实例 bug 和 abspath 修复**重新发现、重新修了一遍**。判断脚本版本先比对文件内容，别看目录名；跑仓库里的流程别用指向 `~/.workbuddy/skills/` 的绝对路径 `exec`/`open`，那会绕过 `scripts_dir()` 的仓库优先规则（`28fff35`）。现在用 `python tools/sync_skills.py` 同步（`--check` 查漂移、`--install-hook` 装 pre-push 自动同步），12-09 补装了漏掉的胶粘/焊点/衬套三个技能。
- **本机 pip 下载 `files.pythonhosted.org` 只有 ~25 KB/s**，装大包改用镜像 + 本地安装；`pip` 对清华索引会静默返回 none。
- **跑第 2 节的服务端测试要用 `.venv\Scripts\python.exe`**：系统 `python` 没装 `mcp`，`test_ledger` / `test_launch_home` / `test_fmt` / `test_mcp` 会一起报「Install either series」，看起来像代码回归。技能自己的离线套件只用标准库，系统 python 即可。
- **ANSA 的 `DEFINED=NO`**：不翻成 YES 就导出，MAT1 会被静默丢掉，PSHELL 仍指向 MID 1。
- **类型名用 deck 卡名**：Nastran deck 里是 `GRID` 不是 `NODE`。
- **`ansa_shutdown` 之后本会话的 `mcp__ansa` 工具会消失**：服务端进程随 ANSA 一起退出，
  工具表被剪掉，重连也拉不回来。要么重开会话，要么用 `ansa64.bat -nogui -nolauncher -exec`
  直接跑脚本（`--script` + `PARAMS` 注入，路径必须是纯 ASCII，中文目录会被转成 GBK 乱码）。
- **连接的 FE 名在 `RealizeConnections` 里被忽略**：点焊、胶面都一样（传 `ZZZ_NONSENSE`
  结果相同）。必须用 `connections.SetDefault((<Type>, X))`，否则换名字等于没换。
- **胶面表示名是下划线**：`AdhesiveFace_RBE3_HEXA_RBE3`；点焊是连字符 `RBE3-HEXA-RBE3`。
  抄错就静默用默认实现。
- **每个焊点/胶点自带一个 `CNCTN_PSW` 容器 part，part id == connection id**。这个类型
  `CollectEntities(deck, None, "CNCTN_PSW")` 返回 0、`GetEntity` 返回 None，只能靠
  `GetEntityPart(元素)` 反查。按层数/胶型分 part 就是靠这个映射。
- **连接在分组迁移后就忘了自己的 FE**：`GetFirstFeRep(conn)` 返回 None，
  也没有任何 part 的 id 等于连接 id。要留可追溯性，只能在迁移那次循环里把 EID 记下来
  （已实测：内部元素 id == 导出 deck 的 EID，逐位相同）。
- **deck 的砖数是 `CHEXA + CPENTA`**：两个面重合的砖会被 ANSA 写成 6 节点楔形。
  只数 CHEXA 会把 6 481 说成 4 168，看起来像「导出丢砖」。
- **`SetEntityCardValues(实体, {"PID": id})` 返回 0 是成功**，不是失败；必须回读 `PID` 确认。
- **`CreateEntity(deck,"MAT1")` 能建能读写，但没有属性引用它就不会被导出**；
  模型侧修好不等于 deck 对了，导出后还要补 MAT1。
- **胶带不是管**：`CreateCurvesAtTubesCenterLine` 对开口胶带返回空 dict，
  `CurvesFromEntities` 给的是逐面碎片（526 mm 胶带最长曲线 194 mm），拼中线必错。
- **`mesh` 是模块名，不能当变量**：`process_part.py` 的 `run()` 里写 `mesh = gate.get("mesh")`
  就把模块盖成局部变量，同一函数前面所有 `mesh.Mesh` 全部 `UnboundLocalError`。
  这类遮蔽在 22 个件上表现为「0.7 秒干净失败」，最容易误判成模型不可网格化。
- **整模型 STEP 导入 165–171 s，且 `base.Open` 替换数据库**：CAD 与装配网格不能同时持有。
  要「看 CAD 的实例位置」就必须先导出 deck 再重开 CAD，否则装配结果被冲掉。规划好顺序再动手。
- **同一零件的多个实例挂在一个 PSHELL 下**：ANSA 导入 STEP 后 177 个属性对应的是
  **定义**不是实例；要实例位置只能按面簇包围盒邻接做并查集还原（class5 还原出 31 个螺母、
  127 个焊道簇）。分类时注意 `welding` 是焊道不是紧固件，第一版把两者混在一起，表就多出 127 行。
- **单一材料被写成 N 个 MAT1**：一件一个 MAT1，数值相同也会让 `nas_checks` 判
  「无法证明是同一材料」。装配交付前合并成一个（回读 PSHELL 的 MID1/MID2/MID3 确认只指 1）。
- **装配后新出现的短边不一定是网格差**：焊缝/螺栓节点插进壳边会把壳切短（class5：29 条 <1.5 mm，
  壳数 +143）。逐件查干净、装配后才有 → 先怀疑连接插入，别回头重划网格。
- **裸 `client.execute` 没有前导**：`session` / `base` / `constants` 只在 `_build_script()`
  里注入。退出脚本写过 `session.Quit(0)`，每次 `NameError` 被 `except` 吞掉 →
  `exited_gracefully` 恒 false、一律 `taskkill /F`。要么用 `_build_script`，要么脚本内自己 import。
- **`base.Open()` 没有 `model_action`，打开即整库替换**（实测 8 个 GRID → 4 个）。
  `merge` 只对 `Input<Nastran|Abaqus|...>` 有意义；CAD / `.ansa` 想不毁模型只能 `confirm` 门禁。
- **`Output*` 的返回码不能当成功判据**：`OutputAbaqus(目录)` 回 0 且什么都不写，
  `SaveAs` 也回 0 但确实写成功。判据只有「文件存在且非空」。
- **空模型上自检会全绿**：0 个单元时 `props/mats/rbe/free/quality` 都叫 `pass`。
  导入静默失败是常见事故，所以现在空模型报 `empty`；新增检查项也要按这个来。
- **`ANSA_HOME` 指错比没设更坑**：写死的兜底路径让人以为是「没装 ANSA」。
  发现逻辑统一在 `ansa_doctor.collect_installations`，服务端和 doctor 必须共用一份。
- **`split_instances` 的自造 STEP 不能喂 ANSA**：24.1.2 / 25.0.0 都在翻译 ~25 % 处
  访问违例崩溃（`-1073741819`）。离线测试只当文本读，不受影响；导入实测用真 CAD。
- **执行模板只把最后一个「顶层表达式」当返回值**：脚本以 `if` / `for` 结尾时
  `result` 是空的，界面上表现为 `ok` 加一片空白（`ansa_get_entity_values` 就踩过）。
  写完脚本用 `tests/test_fmt.py` 里那条断言检查一遍。
- **`attach()` 必须先连后换**：旧实现先 `_close_client()`，端口错了就等于把手里的
  会话扔掉，后续调用还会自动起个空实例，把「空模型」当答案。
- **ANSA 崩了 / 会话没了，工具会自动起新实例**：所以任何「0 个单元」的答案都要先看
  结果头部有没有 auto-launch 提示，再决定信不信。
- **Nastran 卡片名占满第 1–8 列，不是 7 列**：`"DEQATN " + f8i(id)` 会让方程落在第 16 列
  （要求 17），`"BEGIN BULK"` 的前 8 列是 `BEGIN BU`，用 `line[:8].strip() == "BEGIN"` 判不出来。
  两处都踩过，一次是 `#1601`，一次是"整段 case control 被当成 bulk 抄进去 → `#2452`"。
- **`.sens` 只写"目标 + active 约束"**：约束满足了就不 active，刚度块直接消失；写
  `KTOR ≥ 1.0` 的"非绑定约束"在 K 为正时等于白写（K 为负时反而被违反、出块——别把
  "能出块"当成配置对了）。要稳定拿到就把它设成目标（`NEGKTOR`）。全局 `DESOBJ` 指向含
  `DISP` 的 `DRESP2` 还会报 `#557`，得写进子工况。
- **8 字符字段连科学计数法都只能占 8 列**：`"%.3e" % 1.235e8` = `1.235e+08`（9 字符）→ 整行串位。
  兜底要用 `%.2e`。同理 `f8(1.0)` 写出 `"       1"`，`DCONSTR` 会把它当 TABLEDi 编号。

## 8. 一个新功能的推荐流程

1. 在 `CHANGELOG.md` 顶部新开一节，先写「要解决什么、为什么现在解决」。
2. 先补离线测试（会失败），再改实现。
3. 跑第 2 节全部命令 + `python ansa_doctor.py`。
4. 同步 `README.md` / `USAGE.md` / 相关 `SKILL.md`。
5. 小步提交 → 推送 → 看 CI 四个 job 是否全绿。
