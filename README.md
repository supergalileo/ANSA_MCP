# ANSA MCP + Agent Skills

让 AI 客户端（WorkBuddy / Claude Code / Cursor / Codex）直接操作 **BETA CAE ANSA**：
查模型、抽中面、划网格、赋厚度、建螺栓/焊缝/衬套连接、截图、导出求解器文件。

不是一个"帮你点菜单"的 RPA，而是走 ANSA 官方 **IAP 远程控制协议**，脚本在 ANSA 进程内执行，
拿到的是真实的数据库对象。

> **English.** An MCP server driving a live BETA CAE ANSA session over the official
> Inter ANSA Protocol, plus four reusable agent skills (mid-surface meshing, bolted
> joints, seam welds, rubber bushings). Write operations are idempotent
> (`operation_id`) and every reply carries layered evidence, so a caller can tell
> "the API returned" apart from "the model actually changed".
> ANSA 24.1.2 (23.0.0+), Windows, MIT.

| | |
|---|---|
| **版本** | 2026-11-28（以 [CHANGELOG](MCPandSKILL/CHANGELOG.md) 顶部为准） |
| **实测环境** | Windows 10 / ANSA 24.1.2 / Python 3.11 |
| **规模** | 22 个 MCP 工具 · 4 个 Agent Skill · 7 层测试 |
| **许可** | MIT |

---

## 仓库结构

全部可交付内容在 `MCPandSKILL/`（可直接打包分发）：

```
ANSA_MCP/
├── README.md                    ← 本文件（仓库首页入口）
└── MCPandSKILL/
    ├── ansa_mcp_server.py       FastMCP 服务，22 个工具
    ├── ansa_iap.py              IAP 协议层（重写了官方参考实现）
    ├── ansa_ledger.py           写操作幂等台账
    ├── ansa_checks.py           快照 / 差异 / 结构自检
    ├── skills/
    │   ├── ansa-midsurface-mesh/        抽中面 + 划壳网格 + 批量
    │   ├── ansa-bolt-connection/        螺栓 → 2 RBE2 + CBAR
    │   ├── ansa-seam-weld/              焊缝 → 4 种表示
    │   └── ansa-bushing-connection/     橡胶衬套 → RBE2 + CBUSH
    ├── tests/                   按代价分层的测试 + 实测基线
    ├── tools/                   API 索引构建、ANSA 版本切换
    ├── docs/                    设计调研与实测记录
    ├── USAGE.md                 逐步安装与排错
    └── CHANGELOG.md             每一条改动与原因
```

> 下文所有相对路径都以 `MCPandSKILL/` 为根。

## 快速开始

```bash
# 1. 装依赖（Python 3.10+）
pip install -r MCPandSKILL/requirements.txt

# 2. 写 MCP 客户端配置（WorkBuddy 为 ~/.workbuddy/mcp.json）
```

```json
{
  "mcpServers": {
    "ansa": {
      "command": "C:\\path\\to\\python.exe",
      "args": ["D:\\path\\to\\MCPandSKILL\\ansa_mcp_server.py"],
      "env": { "ANSA_HOME": "D:\\Program Files\\BETA_CAE_Systems\\ansa_v24.1.2" }
    }
  }
}
```

```bash
# 3. 装 Skill（复制到 agent 的技能目录）
cp -r MCPandSKILL/skills/ansa-* ~/.workbuddy/skills/

# 4. 验证（不启动 ANSA、不占 license）
python MCPandSKILL/tests/test_ledger.py    # 47 checks
python MCPandSKILL/tests/test_mcp.py       # stdio 契约 + 工具列表
python MCPandSKILL/tests/test_baseline.py  # 基线文件自检
```

连上之后先调 `ansa_status`（只读，不会启动 ANSA），再 `ansa_launch`。
完整步骤、常见报错见 **[USAGE.md](MCPandSKILL/USAGE.md)**。

---

## 22 个工具

| 分组 | 工具 |
|---|---|
| 会话 | `ansa_status` `ansa_launch` `ansa_attach` `ansa_shutdown` |
| 执行 | `ansa_run_python` `ansa_run_async` `ansa_job_status` |
| 文件 | `ansa_open` `ansa_save` `ansa_export` |
| 模型 | `ansa_model_info` `ansa_list_entities` `ansa_get_entity_values` |
| 检查 | `ansa_snapshot` `ansa_diff` `ansa_verify` `ansa_step_history` |
| 网格 | `ansa_mesh` |
| GUI | `ansa_screenshot` `ansa_gui_state` `ansa_gui_menu` |
| 文档 | `ansa_api_search` |

`ansa_run_python` 是万能入口：查不到封装时，直接在 ANSA 里跑任意 Python 并取回结果。

## 四个 Skill

| Skill | 做什么 | 输出拓扑 |
|---|---|---|
| `ansa-midsurface-mesh` | 薄壁 CAD → 中面 → 目标尺寸壳网格 → PSHELL 写实测厚度；支持目录批量、断点续跑、二遍救援 | CQUAD4 / CTRIA3 |
| `ansa-bolt-connection` | 螺栓实体 → 轴线 → 孔心对齐、整圈抓取、多层合并 | 2×RBE2 + CBAR (PBARL ROD) |
| `ansa-seam-weld` | 焊道中心线 → seam line → 连接管理器自动实现 | RBE2 / CBAR / CHEXA+RBE3 / 共节点 CQUAD4 |
| `ansa-bushing-connection` | 橡胶件 → 轴线 → 自动识别孔缘环与板距，按公式生成 K1..K6 | 2×RBE2 + CBUSH/PBUSH |

每个技能自带 `SKILL.md`（触发词、流程、坑表）与 `scripts/`（可直接 `exec`），
可单独使用，不必经过 MCP。

**实测规模**（BIW 540 件目标集）：出网格 382 件（70.7%），129 件标准件按件号排除，
壳单元 174 万；二遍 Casting 救援 24 件中救回 20 件。最新一轮 553 件见 CHANGELOG。

---

## 为什么写操作要带 `operation_id`

一次调用可能在 **ANSA 已经开始改模型之后**才失败（客户端超时、socket 断开）。
此时"重试"会把改动执行两遍——网格划两遍、连接建两遍，大模型上极难发现。

所以每个写工具都要求 `operation_id`，服务端在**发送脚本之前**先落盘记录：

| 台账状态 | 同一 id 重试时 |
|---|---|
| `success` | 返回存档结果，不再调用 ANSA |
| `pending` / `unknown` | 拒绝，返回 `OUTCOME_UNKNOWN` |
| `partial` | 拒绝（已改动一部分），先 `ansa_diff` 再换新 id |
| `failed` | 允许重跑（已确认没落到模型上） |

每次返回末尾带一行证据，四层分开看：

```
evidence: transport=ok · script=returned · model=GRID +1 · engineering=unverified
```

数量变化只能证明"数量变了"，不能证明"改对了"——所以工程正确性永远是 `unverified`，
要靠 `ansa_verify` 和人工验收。

其他保护：覆盖已有文件默认拒绝、整库替换需 `confirm=true`、严格布尔（`confirm=1` 直接拒）、
`shutdown` 只退出本服务启动的实例、孤儿进程按真实 PID 并复核镜像名后才 kill。

## 实测性能（ANSA 23.0.0 / GT 710 / Win10）

| 操作 | 耗时 |
|---|---|
| 启动 ANSA（batch / gui） | 4.0 s / 12.8 s |
| 导入 64 MB STEP | 46.9 s → 11 675 个 CAD 面、109 个 PSHELL |
| 截图（1920×1080） | 0.9 ~ 1.2 s |
| 抽中面 + 5 mm 网格（17 件总成） | 278 s |

## 已知限制

- **单实例**：一个服务端进程管一个 ANSA 进程；IAP 一个 TCP 流同时只能有一个请求。
- **IAP 是同步的**：长任务期间 ANSA GUI 会冻结，循环里调 `pump()` 才能刷新界面，且无法取消。
- **类型名用 deck 卡名**：Nastran deck 里是 `GRID` 不是 `NODE`，写错会静默返回 0 个实体。
- **不做整车装配**：各零件独立划网格、节点不共享，连接靠上面四个技能显式建。
- **工程判断不代劳**：工具能给计数、差异和结构自检，不能替你判断结果对不对。

## 文档

| 文档 | 内容 |
|---|---|
| [MCPandSKILL/README.md](MCPandSKILL/README.md) | 完整功能说明、工具细节、每个技能的用法与坑 |
| [MCPandSKILL/USAGE.md](MCPandSKILL/USAGE.md) | 从零安装、MCP 配置、Skill 安装、排错 |
| [MCPandSKILL/CHANGELOG.md](MCPandSKILL/CHANGELOG.md) | 按时间倒序的改动与原因（含负结果） |
| [MCPandSKILL/tests/README.md](MCPandSKILL/tests/README.md) | 七层测试怎么跑、基线怎么用 |
| [MCPandSKILL/docs/](MCPandSKILL/docs/) | 连接建模 API 调研等设计记录 |

## License

MIT，见 [MCPandSKILL/LICENSE](MCPandSKILL/LICENSE)。
