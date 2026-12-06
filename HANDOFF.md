# HANDOFF — 接手这个仓库前先读这里

> 给下一个会话（人或 agent）的交接说明。目标：读这一份 + 三个文件，5 分钟内能改代码、能判断改动是否安全。
> 最后更新：2026-12-06（以 `CHANGELOG.md` 顶部一节为准）

## 0. 当前状态（30 秒版）

| 项 | 值 |
|---|---|
| 最新提交 | `git log -1` 为准；推送后 CI 四个 job 应为绿（红叉只出现在 12-05 中午 mcp 2.x 兼容那几次尝试） |
| 技能 | 六个：中面网格 / 螺栓 / 焊缝 / **焊点 ACM** / **胶粘 ACM** / 衬套 |
| 今天做完 | 修 `process_part.py` 的 `mesh` 遮蔽 bug（22/22 件全挂）；拿 class5 副车架 STEP 跑通「拆分→中面网格→焊缝 RBE2」全链路：176 单件 / 31 个焊接螺母 / 136 条焊缝 / 63 327 壳 |
| 实测工作区 | `D:/workbuddySpace/hm/BIW_run_20261205/`（BIW 553）、`D:/workbuddySpace/hm/class5_run_20261206/`（副车架，含 README） |
| 下一步 | **先修 6.0 的四个工程缺陷**（拆分丢实例、seam_final 不导出 deck、遮蔽类 bug 无自检、批处理无 `--reset`），再回包边 |

## 1. 先读三个文件

| 顺序 | 文件 | 为什么 |
|---|---|---|
| 1 | `README.md` | 项目是什么、22 个工具、6 个 skill、已知限制 |
| 2 | `CHANGELOG.md` 顶部 3 节 | 最近改了什么、为什么，含负结果 |
| 3 | `tests/README.md` | 哪些测试能随手跑、哪些要占 license |

不需要读历史提交。需要某个决定的来龙去脉时，`CHANGELOG.md` 里基本都有。

## 2. 五分钟自检（不启动 ANSA、不占 license）

```bash
python ansa_doctor.py                              # 环境是否可用；0=可用 1=配置要改 2=没 ANSA
python tests/test_ledger.py                        # 47 checks
python tests/test_checks.py                        # 25 checks
python tests/test_baseline.py                      # 7 checks
python tests/test_doctor.py                        # 16 checks
python tests/test_mcp.py                           # stdio 契约，22 工具
python skills/ansa-midsurface-mesh/tests/test_nas_checks.py
python skills/ansa-midsurface-mesh/tests/test_material_binding.py
python skills/ansa-midsurface-mesh/tests/test_delivery_io.py
python skills/ansa-midsurface-mesh/tests/test_process_part_glue.py
python skills/ansa-spot-weld/tests/test_spot_audit.py
python skills/ansa-spot-weld/tests/test_spot_verify.py
python skills/ansa-spot-weld/tests/test_spot_build_glue.py       # 21
python skills/ansa-adhesive-connection/tests/test_adh_audit.py    # 13
python skills/ansa-adhesive-connection/tests/test_adh_verify.py   # 5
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
skills/                六个技能；ansa-midsurface-mesh 最大，焊点/胶粘是 2026-12-05 新增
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
4. **新增功能必须带离线测试**：不启动 ANSA、不依赖网络、只用标准库或 `mcp`。真实 ANSA 的部分写成 `tests/manual/` 或标注需要 license。
5. **写操作必带 `operation_id`**；工具返回末尾保留 `evidence:` 一行，`engineering` 永远不自动升级。
6. **导出物才是交付物**：`.nas` 必须能通过 `nas_checks.py`；材料表没有该件号就拒跑，不回退导入占位值；失败产物进 `_failed/`，绝不出现在交付路径。
7. **mcp 1.x 与 2.x 都要能跑**：服务端用 `try FastMCP / except MCPServer` 双导入；测试里访问协议字段用 `field(obj, camel, snake)`（v2 全改蛇形）。
8. **技能脚本的兄弟模块**通过 `sibling(name, params)` 按绝对路径加载；`scripts_dir()` 的优先级是「显式参数 → 环境变量 → `__file__` → 从 cwd 向上找仓库 → `~/.workbuddy/skills`」。不要改成依赖 `sys.path`。
9. **不要给仓库套中间层目录**（曾经套过 `MCPandSKILL/`，导致 GitHub 首页 README 消失，已回退）。分发用 `git archive`。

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
| 焊道分块兜底（`seam_chunks`） | 22 条难接焊缝切 97 段，只有 13 段接上；成功率低，别当作最终手段，只在「单板凸台/加强筋」处兜底 |
| 焊接螺母与橡胶件的处理 | class5 里按接口处理（不进壳网格、不建 CBUSH/CBAR），**这是判断不是验证**：对偶件不在模型内，没有两侧结构可连 |

## 6. 待办（按优先级）

### 6.0 先修这四个（2026-12-06 实测暴露，都有复现步骤）

1. **`split_step.py` 丢多实例**（最严重，影响所有装配 STEP）
   29 个 `n_instances > 1` 的件，导出的单件文件里只有 1 个 `MANIFOLD_SOLID_BREP`
   （复现：`grep -c "=MANIFOLD_SOLID_BREP" out/03_weld_seam/JA10-34-8P8.stp` → 1，而 CSV 里 装配实例=2）。
   后果：镜像侧几何整块丢失（class5 里 16 个焊道定义各 2 实例，只出了 16 份），
   31 个紧固件实例也只剩 5 份，只能回整模型按面簇还原。
   修法：按 NAUO 链把每个实例的 `ITEM_DEFINED_TRANSFORMATION` 复合进导出，
   或对 `n_instances > 1` 的件在同一文件里复制几何。
2. **`seam_final.py` 不认 `PARAMS["nas"]`**：源码只用 `probe_xml` / `out_json`，
   文档说的「writes the deck」并不存在。手工补 `base.OutputNastran` 才拿到 deck。
   修法：加 `params.get("nas")` 分支 + 导出后跑 `nas_checks`。
3. **遮蔽类 bug 无自检**：`process_part.py` 里 `mesh = ...` 把模块名盖掉，
   22 个件全抛 `UnboundLocalError`，而且每个都在 0.7–5 s「干净地」失败，看起来像模型问题。
   修法：模块级加一条断言（`base`/`mesh`/`batchmesh` 若是模块则禁止同名赋值），
   或在 CI 里加 `pyflakes`（F811/F823 一类）。
4. **`parallel_batch` 无 `--reset`**：续跑状态在 `out/_driver/w*.jsonl`，
   只删 `_progress.jsonl` 不会重跑（会打印 `already recorded N, todo 0`）。今天为此空跑两次。
   修法：加 `--reset`，或在提示里写明要清理 `_driver`。

### 6.1 之后

1. **包边**：`Hemming_Type`，接口与缝焊同源但未验证。
   点焊（`ansa-spot-weld`）与胶粘（`ansa-adhesive-connection`）已于 2026-12-05 完成。
2. **胶接的失效表示**：现在只有 ACM 刚度砖；要做胶层失效得换 COHESIVE / CELAS，接口同源未验证。
3. **`benchmarks/`**：把 540 件数据变成可复现的 20 件子集（合成或脱敏几何 + 期望产出 + 一键脚本）。卡在「哪些模型能脱敏出仓库」。
4. **版本矩阵**：23.0.0 / 24.1.2 / 25.x 各跑一次 smoke（ping + `ansa_status` + 小网格），做成表格而不是口头声明。
5. **网页侧**（API 做不了，需管理员）：About 描述仍是单技能文案、topics 为空、Discussions 未开。

## 7. 踩过的坑（省你半天）

- **GitHub CI 装最新依赖**：mcp 2.x 会顶掉 1.x；锁版本要写在 `requirements.txt` 里，不能只靠本机环境。
- **`bash -e` 会让「预期非 0 退出码」的测试步骤直接失败**：捕获退出码前先 `set +e`。
- **文件编码/行尾**：仓库里混有 CRLF/LF，`git add` 会提示；功能不受影响，不要为了消除提示批量重写文件。
- **本机 pip 下载 `files.pythonhosted.org` 只有 ~25 KB/s**，装大包改用镜像 + 本地安装；`pip` 对清华索引会静默返回 none。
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

## 8. 一个新功能的推荐流程

1. 在 `CHANGELOG.md` 顶部新开一节，先写「要解决什么、为什么现在解决」。
2. 先补离线测试（会失败），再改实现。
3. 跑第 2 节全部命令 + `python ansa_doctor.py`。
4. 同步 `README.md` / `USAGE.md` / 相关 `SKILL.md`。
5. 小步提交 → 推送 → 看 CI 四个 job 是否全绿。
