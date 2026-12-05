# HANDOFF — 接手这个仓库前先读这里

> 给下一个会话（人或 agent）的交接说明。目标：读这一份 + 三个文件，5 分钟内能改代码、能判断改动是否安全。
> 最后更新：2026-12-05（以 `CHANGELOG.md` 顶部一节为准）

## 1. 先读三个文件

| 顺序 | 文件 | 为什么 |
|---|---|---|
| 1 | `README.md` | 项目是什么、22 个工具、4 个 skill、已知限制 |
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
skills/                五个技能；ansa-midsurface-mesh 是最大的一块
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

## 6. 待办（按优先级）

1. **`benchmarks/`**：把 540 件数据变成可复现的 20 件子集（合成或脱敏几何 + 期望产出 + 一键脚本）。卡在「哪些模型能脱敏出仓库」。
2. **版本矩阵**：23.0.0 / 24.1.2 / 25.x 各跑一次 smoke（ping + `ansa_status` + 小网格），做成表格而不是口头声明。
3. **胶接 / 包边**：`AdhesiveLine_Type`、`Hemming_Type`，接口与缝焊同源但未验证。
   点焊已于 2026-12-05 完成（`ansa-spot-weld`），见 CHANGELOG 顶部。
4. **网页侧**（API 做不了，需管理员）：About 描述仍是单技能文案、topics 为空、Discussions 未开。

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
- **点焊的 FE 名在 `RealizeConnections` 里被忽略**：必须用
  `connections.SetDefault(("SpotweldPoint_Type", X))`，否则换名字等于没换。

## 8. 一个新功能的推荐流程

1. 在 `CHANGELOG.md` 顶部新开一节，先写「要解决什么、为什么现在解决」。
2. 先补离线测试（会失败），再改实现。
3. 跑第 2 节全部命令 + `python ansa_doctor.py`。
4. 同步 `README.md` / `USAGE.md` / 相关 `SKILL.md`。
5. 小步提交 → 推送 → 看 CI 四个 job 是否全绿。
