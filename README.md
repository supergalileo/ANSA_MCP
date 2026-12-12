# CAEWeave

**AI-Powered CAE Workflow Automation** ｜ 智能 CAE 工作流自动化工具集

> Connect Tools. Automate Workflows. Verify Engineering.

中文 · [English](README.en.md)

面向**汽车结构仿真**的 AI 驱动 CAE 自动化平台。把前处理里那些「重复、但有明确判据」的动作
——拆件与分类、抽中面、划网格、建螺栓/焊缝/焊点/胶粘/衬套、出刚度与模态工况、查模型到底改了什么——
变成 AI Agent 能直接调用的工具与技能：给一句任务描述，Agent 调 MCP 工具或跑技能脚本完成，
并在结束前**自证**结果（读回模型、比对快照、过 deck 门禁），而不是只回一句「已完成」。

当前执行平台是 **BETA CAE ANSA**（走官方 IAP 远程控制协议，不是模拟鼠标）；
架构按「连接器 + 技能」分层，为接入其它前处理软件与求解器留了位置，见下文 [技术架构](#技术架构)。

**当前版本**：以 [CHANGELOG.md](CHANGELOG.md) 顶部一节为准（版本号即日期，本文不再另写）。
实测环境 ANSA 24.1.2；随包的 API 索引取自 23.1.1 安装目录（5 689 条函数），
装的是别的版本就用 `tools/build_api_index.py` 重建，见 [USAGE.md](USAGE.md) 第 9 节。
最近三版：2026-12-12 品牌升级为 CAEWeave；同一天新增 `biw-overlay-topology`（叠层壳拓扑优化）
与 `biw-optimization-workflow`（把灵敏度与拓扑串成 G0→G1→G2 的编排层），并修掉 DSA 的多工况
约束与符号猜测；2026-12-10 新增 `biw-thickness-sensitivity`（OptiStruct DSA，**不需要 ANSA**）；
2026-12-05 新增 `ansa-spot-weld`（焊点 ACM）与 `ansa-adhesive-connection`（胶粘 adhesive）。

---

## 核心能力

| # | 能力 | 现状 | 具体是什么 |
|---|---|---|---|
| 1 | **AI 与 CAE 软件集成** | 已实现（ANSA） | 22 个 MCP 工具 + 10 个 Agent Skill。Agent 读懂任务后调工具，工具在 ANSA 进程内执行真实 Python，拿到的是数据库对象，不是截图识别 |
| 2 | **CAE 前处理自动化** | 已实现 | 装配 STEP 拆单件与分类、中面抽取（含二遍救援）、壳网格（`.ansa_mpar` + `.ansa_qual` 驱动）、螺栓（2 RBE2 + CBAR）、焊缝（RBE2 / CBAR / 实体 CHEXA+RBE3 / 四边形共节点四种表示）、焊点 ACM（按 2T/3T/4T/5T 分层）、胶粘 adhesive（胶厚按 shell gap）、橡胶衬套 CBUSH |
| 3 | **工程工作流自动化** | 已实现 | 目录批量（`_progress.jsonl` 断点续跑、分块、多进程并行）、单件全流程串成一条命令、跑完出四张交付表与质检门、失败件进 `_failed/` 不污染交付 |
| 4 | **模型质量检查与验证** | 已实现 | 模型快照 / 快照差异 / 结构自检；导出后把 `.nas` 读回来核对（`nas_checks.py`）；连接 deck 门禁（PSOLID→MAT1 闭环、自由节点、砖厚分布）；写操作幂等台账（`operation_id`）区分「API 返回了」和「模型真的变了」 |
| 5 | **仿真分析与刚度优化** | 已实现（工况 / DSA / 叠层拓扑 / 编排） | VTD-DS-071 扭转 / 弯曲 / 模态三工况头文件（两格式，RBE2 座点自动抓取 + 俯视图确认）；OptiStruct SOL 200 DSA 料厚灵敏度 → `.sens` 排序；叠层壳拓扑（共用原节点复制一层、T0=0，体积分数约束下最小化柔度）→ 加强位置；`plan.json` 把三段串成流程并设门禁。**刚度增益的结论必须 G3（真实板 + 焊点）复算**，不在仓库内 |
| 6 | **可扩展的软件连接架构** | 架构已就位，接入待做 | Connector 与 Skill 分层，连接器之间互不依赖；HyperMesh、其它前处理与求解器的接入是 [Roadmap](#roadmap--planned)，**目前没有代码** |

## 技术架构

```
AI Agent（WorkBuddy / Claude Code / Cursor / Codex）
      │  MCP（stdio）
      ▼
┌──────────────────────── CAEWeave ────────────────────────┐
│  Connector 层   ANSA MCP  ← 当前的第一个连接器            │
│                 ansa_mcp_server.py · 22 tools · 幂等台账  │
│                 ansa_iap.py（IAP 线协议，重写官方实现）    │
│  Skill 层       10 个 Agent Skill：SKILL.md + 可 exec 脚本│
│                 后四个只吃求解器 deck，不碰 ANSA           │
│  验证层         ansa_checks（快照/差异/自检）              │
│                 各技能的 deck 门禁与导出后读回             │
└──────────────────────────────────────────────────────────┘
      │  IAP：TCP 127.0.0.1:<port>
      ▼
BETA CAE ANSA 进程（-listenport 启动，脚本在进程内执行）
      │
      ▼
ansa.base / ansa.mesh / … → 真实 ANSA 数据库
```

**ANSA MCP 没有消失，它就是 CAEWeave 的 ANSA 连接器。** 品牌升级只改文档与元数据：
22 个 MCP 工具名、技能目录名、`mcp.json` 里的 `ansa` 条目、环境变量
（`ANSA_MCP_TIMEOUT` / `ANSA_MCP_RESULT_LIMIT` / `ANSA_MCP_WORKSPACE`）、
命令行 `ansa-mcp` / `ansa-mcp-doctor` 全部照旧可用（另加 `caeweave` 别名，见 [USAGE.md](USAGE.md) §2.5）。

### BIW 刚度优化的三段链

| 段 | 技能 | 回答什么 | 产物 |
|---|---|---|---|
| G0 基线 | `biw-optimization-workflow` | 口径是什么（扭矩 / 座点 / 测量点 / K0） | `plan.json` |
| G1 筛选 | `biw-thickness-sensitivity` | **哪些件**值得动（ΔK%/kg） | `sens_rank.csv` |
| G2 布局 | `biw-overlay-topology` | 在这件上的**哪里**加 | `.dens` + 阈值面积 / 增重 |
| G3 验证 | 不在仓库内 | 真实板 + 偏置 + 焊点后增益多少 | 复算 deck |

G0→G1→G2 由 `plan.py` 串起来，两次交接有门禁：DSA 读回的 K0 与基线差 >1% 就停；
G2 未收敛时报告只写「候选布局」，不写「刚度提升」。

### Roadmap / Planned

明确区分「已经跑过的」和「打算做的」——下面这些**还没有实现**，不要当现有功能用：

| 项 | 状态 | 说明 |
|---|---|---|
| HyperMesh 连接器 | Planned | 未实现、无代码。接入时按 Connector 层同一约定做（独立进程 + 协议 + 幂等台账），与 ANSA 连接器并列 |
| Abaqus / ANSYS 求解调用 | Planned | 未实现。当前对求解器的自动化是 OptiStruct（DSA 灵敏度、叠层拓扑，均 SOL 200），通过 `optistruct.bat` 提交并解析 `.sens` / `.dens`，不是通用求解封装 |
| Nastran 求解执行 | Planned | 目前只生成 Nastran 格式的工况文件（`.bdf`），不负责提交求解 |
| 几何前处理（CAD 修复 / 包边） | 部分 | 拆分与分类已实现；包边（`Hemming_Type`）未做，见 [HANDOFF.md](HANDOFF.md) 待办 |

## 目录

| 路径 | 内容 |
|---|---|
| `ansa_mcp_server.py` | FastMCP 服务，22 个工具 |
| `ansa_doctor.py` | 环境诊断：扫注册表/安装目录/PATH，列多版本，查 `mcp.json` 条目，打印可粘贴配置 |
| `ansa_checks.py` | 快照/差异/自检三项检查的注入代码 |
| `ansa_iap.py` | IAP 协议实现（重写了官方参考实现） |
| `ansa_ledger.py` | 写操作幂等台账 |
| `tests/` | 分层测试（12 个文件；除 2 个要真 ANSA 的，其余离线可跑），见 [tests/README.md](tests/README.md) |
| `docs/` | 设计调研与实测记录（如 [连接建模 API 调研](docs/connectivity_api_survey_2026-11-10.md)） |
| `tools/switch_ansa.py` | 列出本机 ANSA 安装并切换 MCP 配置里的 `ANSA_HOME` |
| `tools/build_api_index.py` | 从 ANSA 自带 Sphinx 文档生成 `ansa_api_search` 索引 |
| `tools/sync_skills.py` | 把 `skills/` 同步到 agent 的 skill 目录；`--check` 查漂移，`--install-hook` 装 pre-push 自动同步 |
| `skills/ansa-midsurface-mesh/` | 抽中面 + 划网格 Skill |
| `skills/ansa-midsurface-mesh/scripts/process_part.py` | 单件全流程：钣金判定 → 修复 → `Skin` → property 命名 → 划网格 → 保存 |
| `skills/ansa-midsurface-mesh/scripts/process_folder.py` | 目录批量：`_progress.jsonl` 断点续跑、分块、并行 worker、异常清单 |
| `skills/ansa-midsurface-mesh/scripts/parallel_batch.py` | 多进程批量驱动（绕开 MCP，几百件以上用） |
| `skills/ansa-midsurface-mesh/scripts/make_summary.py` | 跑完出四张交付表 + 质检门 |
| `skills/ansa-midsurface-mesh/scripts/deck_stats.py` | 直接从 `.nas` 算 quad 比、自由边、分块 |
| `skills/ansa-midsurface-mesh/scripts/mesh_engine.py` | 两条网格路线（`mesh.Mesh` / Batch Mesh），由 `.ansa_mpar` + `.ansa_qual` 驱动 |
| `skills/ansa-midsurface-mesh/scripts/split_step.py` | 装配 STEP 拆单件并分类（纯 Python，不占 license） |
| `skills/ansa-midsurface-mesh/scripts/casting_midsurf.py` | 二遍救援：`autosurf`（默认）或 `middle` 两条路，见下文 |
| `skills/ansa-midsurface-mesh/scripts/casting_batch.py` | 二遍救援的批量版，一件一个 ANSA 进程 |
| `skills/ansa-midsurface-mesh/scripts/rescue_midsurf.py` | 单件 `MidSurfAuto` 包装，已被 `casting_midsurf.py --casting autosurf` 取代 |
| `skills/ansa-midsurface-mesh/scripts/organize_output.py` | 把平铺输出目录按处理阶段分类（含"有疑问"与焊点/焊缝/粘胶参考件），出清单 + README |
| `skills/ansa-midsurface-mesh/scripts/inspect_model.py` | 只读巡检：实体数、分件 bbox 与厚度分布 |
| `skills/ansa-bolt-connection/` | 螺栓连接 Skill：从螺栓实体建 2 RBE2 + 1 CBAR（PBARL ROD） |
| `skills/ansa-bolt-connection/scripts/bolt_connection.py` | 两阶段：提螺栓轴线 → 建连接（孔心对齐、整圈抓取、多层合并、单层单片） |
| `skills/ansa-bushing-connection/` | 衬套连接 Skill：橡胶件 → 2 RBE2 + 1 CBUSH/PBUSH（零长度或真实长度） |
| `skills/ansa-bushing-connection/scripts/bushing_connection.py` | 两阶段：提橡胶轴线/板位 → 建 CBUSH（自动识别孔缘环、按板距定跨距、K1..K6 按衬套刚度公式生成） |
| `skills/ansa-seam-weld/` | 焊缝 Skill：焊缝管 → seam line → 连接管理器自动生成 SeamLine 连接 |
| `skills/ansa-seam-weld/scripts/seam_extract.py` | 逐根提取焊道中心线（15 点采样，处理 76mm 弦高的弯曲焊缝） |
| `skills/ansa-seam-weld/scripts/seam_build.py` | 装配 + 建线 + 阶梯挂件（distance × find_exactly）+ 一次性转 RBE2 |
| `skills/ansa-seam-weld/scripts/seam_chunks.py` | 自动布点失败的焊缝切段兜底 |
| `skills/ansa-seam-weld/scripts/seam_audit.py` | 离线几何核查：到最近节点距离、3mm 内不同零件数（不需要 ANSA） |
| `skills/ansa-seam-weld/scripts/seam_final.py` | 清理空连接、验收计数、自由节点检查 |
| `skills/ansa-seam-weld/scripts/rbe2_to_bar.py` | 后处理：把每个两节点 RBE2 换成 CBAR（PBARL ROD），并补回导出丢失的 DIM1 |
| `skills/ansa-seam-weld/scripts/solid_rep.py` | 实体焊缝：`RBE3-HEXA-RBE3` 出 CHEXA 砖 + 两侧 RBE3，并补上导出缺失的 MAT1 |
| `skills/ansa-seam-weld/scripts/shell_rep.py` | 四边形焊缝：`OVERLAP-SHELL` 出共节点 CQUAD4，统计重划与改属性副作用并列出失败焊缝 |
| `skills/biw-stiffness-header/` | 刚度/模态工况头文件 Skill：VTD-DS-071 扭转 / 弯曲 / 模态三工况（不依赖 ANSA） |
| `skills/biw-stiffness-header/scripts/scan_rbe2.py` | 扫 RBE2 主节点，按轮罩象限取 z 最高者，出俯视图供人工确认 |
| `skills/biw-stiffness-header/scripts/build_cases.py` | 三工况 × 两格式（optistruct/nastran）× 两输出（header/deck）；撞号工况卡主动报出 |
| `skills/biw-thickness-sensitivity/` | 料厚灵敏度 Skill：OptiStruct SOL 200 DSA → `.sens/.slk` 排序 + 报告（不依赖 ANSA） |
| `skills/biw-thickness-sensitivity/scripts/build_dsa_deck.py` | 生成 DSA deck 并自检：模型自带工况卡剔除、`DEQATN` 列位、扭矩由载荷坐标求和 |
| `skills/biw-thickness-sensitivity/scripts/parse_sens.py` | `.sens` → CSV：响应名按 `.slk` + config 严格对齐（对不上就失败）、单位换算、符号只按 `NEG` 前缀或 `response_sign`、读回基线 K0 |
| `skills/biw-thickness-sensitivity/scripts/make_report.py` | 柱状图 + Markdown 摘要（Top20、+10 % 叠加、低效件减重方案） |
| `skills/biw-overlay-topology/` | 叠层壳拓扑优化 Skill：候选钣金件复制一层（**共用原节点**、新单元号、T0=0）做附加材料设计域，体积分数约束下最小化柔度（不依赖 ANSA） |
| `skills/biw-overlay-topology/scripts/build_overlay.py` | 选域（盒/PID 白名单）→ 复制单元 → 追加 `DTPL/DRESP1/DCONSTR/DOPTPRM` → 回读自检（共节点、编号唯一、≤80 列、≤6 PID、T0=0） |
| `skills/biw-overlay-topology/scripts/postprocess.py` | `.dens` + `.out` → 阈值面积/等效厚度/增重、`K = T²/(2C)` 迭代曲线 |
| `skills/biw-optimization-workflow/` | 编排 Skill：G0 基线 → G1 候选件 → G2 叠层布局，用 `plan.json` 钉口径、交接处设门禁（不建模、不解算） |
| `skills/biw-optimization-workflow/scripts/plan.py` | init / baseline / candidates / overlay-config / gate / report；DSA 基线与 G0 差 >1% 即停 |
| `skills/ansa-spot-weld/` | 焊点 Skill：连接参考库 → 每点挂准层数 → ACM（CHEXA + RBE3） |
| `skills/ansa-spot-weld/scripts/spot_extract.py` | 连接库扫描：一个 CAD body 一个 PSHELL 组，输出坐标/尺寸/形状（点 vs 条） |
| `skills/ansa-spot-weld/scripts/spot_audit.py` | 离线核查：每点半径内几块板、最近节点、判定（不需要 ANSA） |
| `skills/ansa-spot-weld/scripts/spot_build.py` | 从高层数往下降 `find_exactly` 定层数，分组挂件，ACM 转 FE，失败点 RBE2 兜底 |
| `skills/ansa-spot-weld/scripts/spot_verify.py` | deck 门禁：PSOLID→MAT1 闭环、CHEXA 节点齐、自由节点 |
| `skills/ansa-adhesive-connection/` | 胶粘 Skill：胶带面 → 两侧选板 → adhesive（CHEXA + RBE3），胶厚按 shell gap |
| `skills/ansa-adhesive-connection/scripts/adh_audit.py` | 离线：每颗胶体两侧的两块板、胶型（结构胶/胶块/隔震胶）、gap 提示 |
| `skills/ansa-adhesive-connection/scripts/adh_build.py` | 显式连通性 + adhesive 实现 + 胶材料 + 按胶型分 PSOLID/part |
| `skills/ansa-adhesive-connection/scripts/adh_verify.py` | deck 门禁 + 砖厚分布（即胶厚），塌陷砖计数 |

接手这个仓库、或在新会话里继续开发，先读 [HANDOFF.md](HANDOFF.md)：当前状态、硬约定、未验证项、待办与踩过的坑。

## 工作原理（ANSA 连接器）

这一节说的是 CAEWeave 的 **ANSA 连接器**怎么工作。其它连接器（HyperMesh 等）尚未实现，
接入时沿用同一套约定：独立进程、真实协议、幂等写操作、可自证结果。

```
MCP 客户端 (stdio)
      │
      ▼
ansa_mcp_server.py ── FastMCP · 22 tools · 幂等台账
      │
      │ TCP 127.0.0.1:<port>，IAP 线协议
      ▼
ANSA 进程（以 -listenport 启动）
      │ 在自己的进程内执行脚本
      ▼
ansa.base / ansa.mesh / … → 真实的 ANSA 数据库
```

用的是 ANSA **官方**远程控制协议 IAP，不是模拟鼠标点击。脚本在 ANSA 进程内执行，
拿到的是真正的数据库对象，不是截图识别。

ANSA 官方参考实现（`<ANSA>/scripts/RemoteControl/`）有三个问题，本项目重写了协议层：

1. `recv()` 按 `length` 而非 `length-16` 读，且不处理 TCP 分片 → 大响应会损坏；
2. 字符串 TLV 解码引用了未定义变量 `length` → 直接抛异常；
3. 无握手重试，而 ANSA 先开端口、几秒后协议栈才就绪 → GUI 模式必失败（WinError 10054）。

### 两个关键实现细节

- **`print` 捕获**：ANSA 把 `sys.stdout` 接到自己的控制台，`redirect_stdout` 无效。
  服务端改为向执行命名空间注入私有 `print`，输出随结果回传。
- **跨调用状态**：每次调用都是全新脚本，但数据库是持久的。需要跨调用保存 Python 对象时
  用 `ansavars`（存在 `sys.modules` 里的一个字典）。

## 安装

**逐步安装说明见 [USAGE.md](USAGE.md)**（含 MCP 配置、Skill 安装、常见问题）。下面是速查：

```bash
pip install -r requirements.txt   # mcp 1.x（FastMCP）与 2.x（MCPServer）都支持
```

不知道 ANSA 装在哪、或者配置里的路径已经失效，先跑诊断——它会扫注册表、常见安装目录和 PATH，
列出本机所有 ANSA 版本，检查 `mcp.json` 里的 `ansa` 条目，并直接打印可粘贴的配置片段：

```bash
python ansa_doctor.py
```

退出码：0 = 可用；1 = 找到 ANSA 但配置要修；2 = 没找到 ANSA。

写入 MCP 客户端配置（WorkBuddy 是 `~/.workbuddy/mcp.json`）：

```json
{
  "mcpServers": {
    "ansa": {
      "command": "<python 可执行文件>",
      "args": ["<repo>/ansa_mcp_server.py"],
      "env": {
        "ANSA_HOME": "<ANSA 安装目录>"
      }
    }
  }
}
```

### 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `ANSA_HOME` | 未设置时自动发现（注册表 `BETA_CAE_Systems` → `PATH` → 各盘 `BETA_CAE_Systems\ansa*`），最后兜底 `<盘>:\Program Files\BETA_CAE_Systems\ansa_v23.0.0`（由 `%ProgramFiles%` 推导） | ANSA 安装目录（必须含 `ansa64.bat`）。设了就用，但**只认真的有 `ansa64.bat` 的值**——指错的旧值不会挡住自动发现 |
| `ANSA_MCP_TIMEOUT` | `600` | 单次脚本执行的默认超时（秒） |
| `ANSA_MCP_RESULT_LIMIT` | `120000` | 返回结果的最大字符数 |
| `ANSA_MCP_WORKSPACE` | 未设置 | 设置后所有写出路径必须落在该目录内 |
| `ANSA_API_INDEX` | 自动查找 | ANSA API 索引 JSON，供 `ansa_api_search` 使用 |

## 工具

| 工具 | 用途 |
|---|---|
| `ansa_status` | 连接状态、版本、模型统计、工作区、未决操作数（不会启动 ANSA） |
| `ansa_launch` | 启动 ANSA（`gui` / `batch`），可顺带导入文件 |
| `ansa_attach` | 接管一个自己手动启动的 ANSA（需带 `-listenport`） |
| `ansa_shutdown` | 退出本服务启动的实例；外部实例只断开不退出 |
| `ansa_open` | 导入文件，按扩展名自动选导入器。求解器 deck（`.nas`/`.inp`/…）有真 `merge`；CAD 与 `.ansa` 走 `base.Open`，**整库替换**，模型非空时必须 `confirm=true` |
| `ansa_save` | 保存 `.ansa`；目标已存在需 `overwrite=true`；写完回读字节数，0 字节算失败 |
| `ansa_export` | 导出求解器文件；目标已存在需 `overwrite=true`；写完回读字节数，0 字节算失败 |
| `ansa_model_info` | 模型统计；`detail=true` 按类型聚合属性/材料/零件 |
| `ansa_snapshot` | 给当前模型拍照：实体数、单元→属性映射、属性表（厚度/材料） |
| `ansa_diff` | 与快照逐单元比对：增 / 删 / **改属性**，附样本 id |
| `ansa_verify` | 结构自检：`counts` / `props` / `mats` / `rbe` / `free` / `quality`，外加 `native`（调 ANSA Checks Manager，仅供参考不算门槛）。空模型（无 SHELL/SOLID/CBAR）各项返回 `empty` 而不是 `pass` |
| `ansa_list_entities` | 列出某类实体的 id / 名称 / 指定字段 |
| `ansa_get_entity_values` | 读单个实体的完整编辑卡 |
| `ansa_mesh` | 划网格（`batch` 批处理生成器，或 free/best/map） |
| `ansa_screenshot` | 抓图：`target="viewport"` 只拍 3D 视口，`target="window"` 拍整个界面（菜单栏 / 工具栏 / 模型树 / 侧栏 / 命令行） |
| `ansa_gui_state` | 当前模块菜单、是否真是 gui 模式、当前 deck、所有可见窗口标题与尺寸 |
| `ansa_gui_menu` | 读或切换模块菜单（TOPO / MESH / VOLUME MESH / MORPH / HEXA BLOCK / CROSS / KINETICS） |
| `ansa_run_python` | **万能入口**：在 ANSA 里跑任意 Python |
| `ansa_run_async` | 后台线程派发长任务，立即返回 `job_id`，`print()` 实时落盘 |
| `ansa_job_status` | 查 job 状态并 tail 实时日志 |
| `ansa_step_history` | 最近 100 步的序列 / 状态 / 数量差值 |
| `ansa_api_search` | 查 ANSA Python API 签名和示例 |

### GUI 相关能力

ANSA 没有 HyperMesh 那种可注入的 Tcl 监听器，它的 IAP 本身就是"在可见 GUI 会话里执行
Python"，所以不需要额外 bridge。只有三件事需要专门处理：

| 需求 | 做法 | 限制 |
|---|---|---|
| 看几何 | `utils.SnapShot()` | 只拍 3D 视口（实测 1089×400） |
| 看整个界面 | `PrintWindow(PW_RENDERFULLCONTENT)` + GDI + 自写 PNG 编码 | 实测 3697×1346、98.6% 非黑；`utils.SnapShotWindow()` 要的是 ANSA 内部 BC 窗口名，主窗口取不到 |
| 长任务不卡客户端 | `ansa_run_async` 用 server 侧工作线程发包 | ANSA 侧仍是同步执行，GUI 会冻结，除非循环里调 `pump()` |

`pump()` 注入在 job 命名空间里，等价于 `guitk.BCApplicationProcessNonUserInputEvents()`：
ANSA 跑 IAP 脚本期间自己的事件循环不转，窗口不刷新，循环里定期调它才能看到进度。

> **为什么不用定时器排队**：`guitk.BCTimerSingleShot()` 从 IAP 脚本里注册，脚本一返回
> 定时器就不再触发（实测 job 永远卡在 `queued`，只有别处调用
> `BCApplicationProcessNonUserInputEvents()` 时才补跑）。HyperMesh MCP 的 `after 1`
> 能成立是因为 Tcl 解释器常驻；Python 侧没有等价物，延迟只能放在 MCP 端。

GUI 工具不模拟鼠标键盘，也不遍历菜单控件——所有操作走 Python API。

### `ansa_open` 的导入器路由

`base.Open` **只认 CAD 格式**，喂它 `.nas` 会报 `Not a valid CAD file !!`。所以按扩展名分流：

| 扩展名 | 导入函数 |
|---|---|
| `.step .stp .igs .iges .jt .x_t .sldprt .ansa …` | `base.Open` |
| `.nas .bdf .dat` | `base.InputNastran` |
| `.inp .inc` | `base.InputAbaqus` |
| `.key .k .dyna` | `base.InputLSDyna` |
| `.cdb .ans` | `base.InputAnsys` |
| `.pc` / `.rad` / `.pat` / `.stl` | 对应 `base.Input*` |

扩展名有歧义时（例如是 Nastran 的 `.dat`）用 `file_format="nastran"` 显式指定。

## 写操作安全

### 为什么需要幂等

一次调用可能在 **ANSA 已经开始改模型之后**才失败：客户端超时、socket 断开、
MCP 客户端被中断。此时"重试"会把改动**执行两次**——网格划两遍、位移施加两遍、
实体删两遍，大模型上极难发现。

所以每个写工具都带 `operation_id`。服务器在**发送脚本之前**先把操作记到
`.ansa_mcp_ledger.json`，事后再记录结果：

| 记录状态 | 用同一 id 重试时 |
|---|---|
| `success` | 返回存档结果，不再调用 ANSA |
| `pending` | 拒绝，返回 `OUTCOME_UNKNOWN` |
| `unknown` | 拒绝，返回 `OUTCOME_UNKNOWN` |
| `failed` | 允许重跑（已确认没落到模型上） |
| 参数不同 | 拒绝——这个 id 已属于另一个操作 |

记录落盘，MCP 服务重启后仍有效；上限 256 条，满了拒绝新写入而不是驱逐旧记录。

### 三种失败必须分开

| 情况 | 分类 | 行为 |
|---|---|---|
| 连不上 / 发送失败 | `TRANSPORT_FAILED` | 可安全重试，脚本没进 ANSA |
| 已发送、响应超时或断连 | `OUTCOME_UNKNOWN` | **不重试**，先回读模型 |
| 脚本自己抛异常 | `SCRIPT_ERROR` | 可重试，ANSA 明确报告失败 |

重连路径只重连、**不自动启动新 ANSA**——否则脚本会跑在空白库上，看着成功其实与模型无关。

### 证据分层

每次返回末尾有一行：

```
evidence: transport=ok · script=returned · model=GRID +1 · engineering=unverified
```

- `transport` —— 消息有没有送达
- `script` —— 脚本有没有正常返回
- `model` —— 调用前后实体计数实际变化（只读调用不测）
- `engineering` —— 永远 `unverified`

数量变化只能证明"数量变了"，不能证明"改对了"。

### 防误操作

| 保护 | 行为 |
|---|---|
| 覆盖保护 | `save` / `export` 目标已存在时默认拒绝 |
| 整库替换 | `open(merge=false)` 须显式 `confirm=true` |
| 严格布尔 | `confirm=1`、`"true"` 这类伪装值直接拒绝 |
| 外部会话 | `shutdown` 只退出本服务启动的实例 |
| 孤儿清理 | 按 ANSA **真实 PID** 并复核镜像名后才 taskkill |
| 工作区约束 | 设了 `ANSA_MCP_WORKSPACE` 后越界写出直接拒绝 |

## Skill：ansa-bolt-connection

把「螺栓实体 + 独立网格的壳模型」变成可求解的螺栓连接：每个螺栓一根梁、每侧一片 RBE2 蛛网（spider）。

- 拓扑：`RBE2_A(GN=孔心) + CBAR(PBARL ROD, DIM1=杆径) + RBE2_B(GN=孔心)`
- 孔心取自 ANSA 孔识别，再吸附到螺栓轴线；不从孔边节点取
- 从节点 = 孔半径 + 5 mm 内的整圈节点，靠**角度缺口 ≤45°**判完整性
- 多层板合并到同一片 RBE2；单层板（焊接螺栓/盲孔）只建 1 片、不建梁

安装：`python tools\sync_skills.py`（七个技能一起同步；`--check` 查漂移，别手工复制——12-08 就是旧快照把已修的 bug 又踩了一遍）。

用法（在 `ansa_run_python` / `ansa_run_async` 里执行）：

```python
exec(open(r"<skill>/scripts/bolt_connection.py", encoding="utf-8").read(), globals())

# 阶段 1：从螺栓 CATPart 提轴线（会替换模型）
run({"stage": "extract", "bolts": [r"<bolts>"], "work_dir": r"<workdir>"})

# 阶段 2：当前模型须已是结构网格
RESULT = run({
    "stage": "build", "work_dir": r"<workdir>",
    "single_side": ["A007S010401", "A007S010026"],
    "grab_grow": 5.0, "on_axis_tol": 3.0,
    "export_nas": r"<out>/model.nas", "save_ansa": r"<out>/model.ansa",
})
```

验收：每侧 `gap_deg ≤ 45`、RBE2 蛛网里自由节点 0、`.nas` 的 `PBARL` 第 41~48 列带直径。

已知坑（`CreateEntity` 建不了 CBAR/PBARL/GRID、`PBARL` 的 `DIM1` 导入导出双向丢失、
`.ansa` 在 batch 模式打不开）见 [SKILL.md](skills/ansa-bolt-connection/SKILL.md)
和 [references/api-verified.md](skills/ansa-bolt-connection/references/api-verified.md)。

## Skill：ansa-bushing-connection

把「橡胶衬套 + 两块独立网格的板」变成可求解的弹簧连接：一个 CBUSH、一个 PBUSH、每块板一片 RBE2 蛛网（spider）。

- 拓扑：`RBE2_A(GN=板A孔心) + CBUSH/PBUSH(K1..K6) + RBE2_B(GN=板B孔心)`
- 两种理想化，**刚度完全等价**（已实测到五位数字）：
  - `mode: "point"`（默认）—— 2 mm 元件在跨距中点，孔距由 RBE2 辐条承担
  - `mode: "spanning"` —— 元件长度 = 真实板距，网格点落在两块板的中面
- PBUSH 顺序固定为 **[`轴向`, `径向`, `径向`, `扭转`, `摇摆`, `摇摆`]**，写成别的顺序模型会静默错 4 倍
- 板位不用手输：沿轴线在橡胶跨度内做 1 mm 直方图，自动取两块板的 z 位置（class5 上误差 <0.5 mm）
- 孔缘环半径也从网格量（`_auto_band` 取"第一个已有 ≥6 个节点的半径"），不用假设 31.5 mm

安装：`python tools\sync_skills.py`（六个技能一起同步，别手工复制）。

用法（在 `ansa_run_python` / `ansa_run_async` 里执行）：

```python
exec(open(r"<skill>/scripts/bushing_connection.py", encoding="utf-8").read(), globals())

# 阶段 1：从橡胶 CATPart/STEP 提轴线（会替换模型），同轴件自动合并成一只衬套
run({"stage": "extract", "rubber": [r"<parts>/06_nonmetal"], "work_dir": r"<workdir>"})

# 阶段 2：当前模型须已是结构网格
RESULT = run({
    "stage": "build", "geo": r"<workdir>/bushing_geo.json", "work_dir": r"<workdir>",
    "mode": "point",            # 或 "spanning"
    "k_rad": 1000.0,            # 径向刚度占位值，N/mm
    "export_nas": r"<out>/model_with_bushings.nas",
})
```

刚度量级（class5，Ø63 孔、44/24 mm 跨距，`k_rad=1000 N/mm` 占位）：

| | K1 轴向 | K2/K3 径向 | K4 扭转 | K5/K6 摇摆 |
|---|---|---|---|---|
| BUSH_1 | 236.1 | 1000 | 27 430 | 161 333 |
| BUSH_2 | 432.9 | 1000 | 49 595 | 44 247 |

同一模型两种建法解出来的刚度一致（1000 N：+Z 165.6 N/mm、+Y 9913.9 N/mm），所以选哪种只看交付习惯，不看精度。

已知坑（CBUSH 不能用 `CreateEntity` 建、G0 是**网格号**不是坐标系、`ERROR #40` 零长度、
`ERROR #99` 缺 G0、ANSA 导出把 8 列 PBUSH 挤成 `27429.8161333.3` 丢 K5/K6）见
[SKILL.md](skills/ansa-bushing-connection/SKILL.md) 和
[references/api-verified.md](skills/ansa-bushing-connection/references/api-verified.md)。

## Skill：ansa-midsurface-mesh

把闭合薄壁 CAD 描述变成可求解的壳网格：抽中面、按目标尺寸划网格、把实测壁厚写进 PSHELL。

**只针对钣金件与少量等厚注塑件**：判据是几何（`DetectSolidDescription` 的墙体厚度 +
`max_sheet_thickness`），不是材料，所以等厚塑料面板可以走同一条管线；变厚度注塑件
（加强筋/凸台）、厚铸件、玻璃/泡沫/密封条一律拒绝。**划网格前先分类**：螺栓、衬套、
焊点小球、焊缝圆管、粘胶几何都是连接件，不属于这条管线，由 `split_step.py` 分到
`08_bolt` / `09_bushing` / `04_weld_spot` / `03_weld_seam` / `07_adhesive`；
需要**实体网格**的铸件/锻件进 `11_solid`（按名称判定，按墙厚复核）；只有 `01_sheet` 进网格。

安装：`python tools\sync_skills.py`（同步到 WorkBuddy 的技能目录；其它 agent 用
`--dest <skill 目录>`，或设 `ANSA_SKILLS_DIR`）。

用法（在 `ansa_run_python` 里执行）：

```python
# 单件：判定 → 修复 → Skin 抽中面 → property 命名 → 划网格 → 绑材料 → 导出并回读
PARAMS = {
    "catpart": r"<project>/B####_A##########.CATPart",
    "engine": "mesh",                       # "mesh" | "batchmesh"
    "mpar": r"<project>/5MM.ansa_mpar",
    "qual": r"<project>/5MM.ansa_qual",
    "out_dir": r"<out>",                   # _failed/ 落在哪里
    "min_edge_mm": 2.5, "max_edge_mm": 7.5, # 导出门禁，0 = 不查
    "material_map": r"<project>/materials.json",
    "save": r"<out>/A##########.ansa",
    "nas": r"<out>/A##########.nas",
}
exec(open(r"<skill>/scripts/process_part.py", encoding="utf-8").read(), globals())
RESULT
```

单件流程七步：

1. `base.DetectSolidDescription(estimate_thickness=True)` 一次调用同时给出**钣金判定**和壁厚估计；
   面积占比 <50% 或主导厚度 >4 mm 判为非钣金，直接跳过（返回 `-1.0` 表示估计失败，此时仍尝试抽中面）。
2. `base.Skin` 抽中面；抽不出时依次做 `CheckAndFixGeometry` → `RebuildTopology` 两级修复再试。
3. property 按编号重命名：原始几何 `A##########_origin`，中面 `A##########_T171`（厚度 ×100 四舍五入）。
4. `mesh.Mesh` 或 Batch Mesh 划网格，由 `.ansa_mpar` + `.ansa_qual` 驱动。
5. **绑项目材料**：按件号把 E/NU/RHO 写进 PSHELL 已指向的那个 MAT1，清掉会压过 NU 的 G，
   写完立即回读。材料表里没有该件号就拒跑，不回退到 CATPart 导入占位值。
6. **两阶段发布**：先写 `A001.__stage_<run>.ansa/.nas`，门禁过了才 `os.replace` 到正式路径。
7. **导出后回读**：`nas_checks.py` 解析导出的 deck——壳单元存在、PSHELL/GRID 引用齐全、
   每个 PSHELL 的 MID 收敛到同一个 MAT1、T 为正、无零面积/折皱单元、边长在上下限内、连通块数合规。
   任一不过 → `status = verify_failed`，产物移到 `<out>/_failed/`，正式路径一个字节都不动。

材料表（`materials.json`）格式：

```json
{
  "by_part_code": {
    "A0071800068": {"name": "DP780", "E": 210000, "NU": 0.29, "RHO": 7.85e-9,
                     "source": "materials.json#A0071800068"}
  }
}
```

`E/NU/RHO` 用模型原始单位，不做换算。同一份表也可以直接以 `PARAMS["materials"]` 传字典。

```python
# 批量：一个目录几百件，断点续跑
PARAMS = {
    "folder": r"<project>/parts",
    "out_dir": r"<out>",
    "engine": "mesh",
    "mpar": r"<project>/5MM.ansa_mpar",
    "qual": r"<project>/5MM.ansa_qual",
    "nas": True,
    "min_edge_mm": 2.5, "max_edge_mm": 7.5,
    "material_map": r"<project>/materials.json",
    "limit": 25,          # 本次最多处理 25 件，0 = 不限
    "resume": True,       # 按 _progress.jsonl 续跑
}
exec(open(r"<skill>/scripts/process_folder.py", encoding="utf-8").read(), globals())
RESULT["summary"]["issues"]      # 必须汇报，不能只报成功数
```

`process_folder.py` / `parallel_batch.py` 另有 `target_length`（批量用 `--target`），
会复制一份 mpar 并改写 `target_element_length`，不必手改参数文件。`mpar` /
`qual` 路径不存在会打印 WARNING，不再静默回落 ANSA 默认值。

**体积门（`0f-bis`）**：抽完中面还要证明网格体积等于几何体积。先在 ANSA 内用
`volume_geom.py` 对原始面划 2.5 mm 面网格、用散度定理算封闭实体体积，再
`volume_check.py` 比对每个 `.nas` 的 `A_mesh × T`，或 `make_summary.py --geom`
把判定并进汇总表。超差 exit 1；无基准的件单列 `体积无法校验清单.csv`。
这道门看不见「厚度内外同时偏」，只抓配错面。

```bash
python scripts/volume_check.py --parts <out> --geom <out>/_volume_geom.json --out <out>
python scripts/make_summary.py --out <out> --target 5.0 --geom <out>/_volume_geom.json
```

批量跑大目录的做法：每件追加一行到 `_progress.jsonl`；`limit` 分块；需要更快时开 3 个 ANSA 实例，
用 `only=<文件名清单>` 切不相交的子集、各自的 `_progress_w<n>.jsonl`、`write_summary=False`
（并发重写同一个 CSV 会冲突）。

在整车模型上的实测结果（ANSA 24.1.2，540 件目标，含标准件与厚板）：

| 批次 | 零件 | 出网格 | 非钣金 / 抽不出中面 | 壳单元 |
|---|---|---|---|---|
| 主线（Skin） | 540 | 382（70.7%） | 129 标准件 / 9 未解决 | — |
| Casting 二遍救援 | 24 | 20 | 4（需人工或质量等效） | — |
| **合计交付** | 540 | **402（74.4%）** | 129 标准件 / 9 未解决 | 1 742 602 |

标准件 129 件按件号/中文品名判定，不抽中面；402 = 382 主线 + 20 救援；
9 件未解决里 4 件是泡沫/贴条类厚壁件，需要质量等效而不是中面。

### 两条网格路线

`process_part.py` 是单件完整流水线（钣金判定 → 几何修复 → `Skin` 抽中面 → property 命名 → 划网格 → 保存）；
`mesh_engine.py` 只负责划网格，用 `PARAMS["engine"]` 切换。两条都吃 `.ansa_mpar` + `.ansa_qual`，
都**不负责抽中面**。

二遍救援有两条路（`casting_midsurf.py`）：
- **`autosurf`（默认）** `base.MidSurfAuto` —— 抽面 + 划网格 + 缝合一次完成，
  得到**单块连续网格**。代价是网格器不受 `.ansa_mpar` / `.ansa_qual` 控制，70 s/件。
- **`middle`** `MiddleGeometry` + 你自己的引擎 —— 受判据文件控制，但中面是离散面片，
  周界配对率低时网格会断成多块，8 s/件。

单块连续性优先选 `autosurf`；判据可追溯性优先选 `middle`。取舍详见
`skills/ansa-midsurface-mesh/SKILL.md` 的 0e 节。

| engine | 对应 GUI | 特点 |
|---|---|---|
| `"mesh"` | Shell Mesh > Mesh | 特征处理全生效，含会改几何的圆角锐化；`mesh_change_option` 控制 Change 档位 |
| `"batchmesh"` | Batch Mesh Manager | 多件并行、可重复，适合整车批量 |

**不要用网格指标去比较这两个引擎**：同一份中面、同一次会话里，`mesh.Mesh` 第一遍 204 单元 / aspect 2.864，
删掉再划第二遍 218 / 2.345，批处理第三遍 208 / 2.861。差异来自"第几遍"（`change_option = macro perimeters`
允许改写周长分布），不是引擎；要比只能在同一个 Skin 结果的**第一遍**上比。

判据文件确实生效的验证办法：复制一份 mpar 把 `target_element_length` 改成 8，网格边长应随之变化（实测 4.78 → 6.71 mm）。

详见 [skills/ansa-midsurface-mesh/SKILL.md](skills/ansa-midsurface-mesh/SKILL.md) 和
[references/ansa-api-verified.md](skills/ansa-midsurface-mesh/references/ansa-api-verified.md)，
后者记录了**验证过的签名**和**走不通的路**（例如 `BatchGenerator` 不接受尺寸参数）。

## 常用代码片段

```python
# 收集所有壳属性并按厚度分组
deck = base.CurrentDeck()
props = base.CollectEntities(deck, None, "__PROPERTIES__")
{str(p._id): base.GetEntityCardValues(deck, p, ["T"]) for p in props}

# 新建模型（清空）
session.New("blank")

# 给实体改名
ent = base.GetEntity(deck, "PSHELL", 100)
base.SetEntityCardValues(deck, ent, {"Name": "floor_panel"})

# 跨调用保存句柄
ansavars["my_props"] = base.CollectEntities(deck, None, "PSHELL")
```

ANSA 的 Python 绑定**没有 docstring**，签名靠 `ansa_api_search` 查；
实体字段名不要猜，用 `ent.card_fields(deck)` 列出来：

```python
ent = base.CollectEntities(deck, None, "PSHELL")[0]
fields = ent.card_fields(deck)      # ['keyword','PID','MID1','T',...]
base.GetEntityCardValues(deck, ent, fields)
```

## 测试

```bash
python tests/test_ledger.py          # 离线，不启动 ANSA，不占 license
python tests/test_checks.py          # 离线，快照/差异/自检的代码契约
python tests/test_baseline.py        # 离线，基线文件自检；给 out_dir 可断言真实跑完的结果
python tests/test_mcp.py             # MCP stdio 契约，不启动 ANSA
python tests/test_server.py batch    # 真实 batch 实例，跑完自动退出
python tests/test_gui_tools.py       # 真实 gui 实例，验截图/菜单/异步任务
python skills/ansa-midsurface-mesh/tests/test_volume_check.py   # 体积门，离线
python skills/ansa-midsurface-mesh/tests/test_target_length.py  # --target，离线
python skills/ansa-seam-weld/tests/test_connection_fixes.py     # 连接侧修复，离线
python skills/ansa-bolt-connection/tests/test_bolt_files.py      # 螺栓输入，离线
```

前四条不占 license，装完先跑它们。见 [tests/README.md](tests/README.md)。

## 已知限制

- **类型名是 deck 卡名**：Nastran deck 里节点是 `GRID`（不是 `NODE`），壳单元是 `SHELL`。
  `CollectEntities(deck, None, "NODE")` 会静默返回 0。
- **`base.GetKeywordFieldLabels` 在本版本返回空列表**，枚举字段用 `ent.card_fields(deck)`。
- **`ansa_screenshot` 需要 gui 模式**：batch 模式没有图形窗口，函数返回 0 但不产生文件。
- **只支持单实例**：一个服务端进程管一个 ANSA 进程。
- **IAP 是同步的**：ANSA 在主线程执行脚本且无法取消，长任务会冻结 GUI，超时后只能等它跑完。
- **连接做了四类**：螺栓（`ansa-bolt-connection`：2 RBE2 + 1 CBAR）、缝焊
  （`ansa-seam-weld`：RBE2 / CBAR / 实体 CHEXA+RBE3 / 四边形共节点）、点焊
  （`ansa-spot-weld`：ACM，按 ANSA 投影实测层数分组）、胶粘
  （`ansa-adhesive-connection`：adhesive，胶厚按 shell gap，按胶型分组）。
  包边（`Hemming_Type`）尚未实现。
- **胶接只接两块板**：`AdhesiveFace_Type` 传三个连通性时第三个会被静默丢掉，
  实测 3 串进、2 pid 出；多层胶要按对建。
- **点焊的 FE 名称开关不在 `RealizeConnections` 的参数里**：24.1.2 上对点焊传
  `{"SpotweldPoint_Type": X}` 会被忽略（传 `ZZZ_NONSENSE` 结果一样），真正生效的是
  `connections.SetDefault(("SpotweldPoint_Type", X))`。
  抽中面批处理里各零件仍是独立划网格、节点不共享，跨件连接得靠上面两个技能或另外定义。
- 服务端 stdout 必须保持干净（MCP stdio 通道），ANSA 子进程输出重定向到 `logs/ansa_<port>.log`。

## 实测性能（ANSA 23.0.0 / GT 710 / Win10）

| 操作 | 耗时 |
|---|---|
| 启动 ANSA（gui） | 12.8 s |
| 启动 ANSA（batch） | 4.0 s |
| 导入 64 MB STEP | 46.9 s → 11675 个 CAD 面、109 个 PSHELL |
| BatchMesh 3 个属性 | 16.7 s → 6341 个 SHELL 单元 |
| 截图（1920×1080） | 0.9 ~ 1.2 s |
| 抽中面 + 5mm 网格（17 件总成） | 278 s |

## License

MIT，见 [LICENSE](LICENSE)。
