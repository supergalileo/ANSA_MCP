# 变更记录

按时间倒序。每条只写「改了什么、为什么」，不写「优化了体验」这类空话。

> **命名说明**：项目自 **2026-12-12** 起更名为 **CAEWeave**（智能 CAE 工作流自动化工具集 /
> AI-Powered CAE Workflow Automation），**ANSA MCP** 转为其中「ANSA 连接器」的名字。
> 本文件中 12-12 之前的条目保留当时的旧名，属历史记录，不回溯改写。

**当前版本：2026-12-12**。版本号就是日期，以本文件最上面的一节为准；
README / USAGE 不再各自写版本号，改动到这里就同步。

## 2026-12-12

### 新增：第十个技能 `biw-optimization-workflow`（编排，只做流程不做力学）

前两个技能各自完整，但中间那段一直是人肉：从 `sens_rank.csv` 挑 PID、手填进叠层 config、
再把两边的 K 抄到一张表里比。换个人重跑就对不上，且错了看不出来。

这一层只持有**流程与状态**：不解析 FE、不拼卡片、不调求解器。

| 阶段 | 它做什么 | 门禁 |
|---|---|---|
| G0 基线 | 从 `.out` 读 K（compliance 的 `T²/(2C)` 或 `KTOR`），把扭矩/座点/测量点/单位写进 `plan.json` | 两种算法都在时相差 >1% 判为口径冲突，停止 |
| G1 候选件 | 读 `sens_rank.csv` + `sens_meta.json`，按 \|ΔK\|/kg 选 Top-N | DSA 读回的 k0 与 G0 差 >1% 拒绝；全为负 dK 拒绝（先查符号） |
| G2 布局 | 用候选 PID 与 **kg** 预算生成 overlay config | config 未生成/未收敛 → 报告禁止出现「刚度提升」 |

**kg 与体积分数分开的原因**：换算要用面积和密度，那是 `build_overlay.py` 读出来的；
编排层算就等于第二个人又算一遍且无人复核。所以 overlay 新增 `budget.mass_kg_target`：
由它自己折算成体积分数，并把结果写进 `*_summary.json` 的 `budget` 段。

产物：`plan.json`（唯一状态）、`overlay.json`、`opt_report.md`。报告里 G2 未收敛时固定写
「不得据此写刚度提升」——叠层模型面内高估、面外缺平行轴，方向不确定。

测试 29 checks，全部基于合成产物，不占 license。**未做端到端**：G2→G3 的数值链路要等
一份 `mode=final` 真正收敛的算例才能算验证过。

### 修订：`biw-thickness-sensitivity` 三个 P0（多工况约束 / 目标静默 / 符号猜测）

评审在代码里找到的问题都成立，逐条修。

**1. 多工况共用一个刚度下限（真 bug）**

`constraints.lower` 是标量，`emit_case_cards` 把它原样写进每个工况的 `DCONSTR`。
`KTOR` 是 N·m/deg、`KBEND` 是 N/mm，量级差几个数量级 —— 必然有一个约束不生效，
而 `.sens` 又只保留「目标 + active 约束」，于是那道工况的刚度块直接消失。改成：

```json
"constraints": { "lower_by_case": { "TORSION": 2.58e9, "BENDING": 2.01e4 } }
```

多工况缺哪个就报错（不再默认 1.0）；单工况保留标量 `lower`（含 `null → 1.0` 的旧行为与警告）。

**2. 多工况 + `objective=stiffness` 静默只优化第一个工况**

`DESOBJ` 只能指向一个响应，其余工况的刚度既不进 `.sens`、也没有 `DCONSTR` 兜着。
现在这种组合**直接拒绝**，并说明两条出路：`objective=mass` + 分工况下限，或拆成单工况。

**3. 灵敏度符号不再自动猜测**

原来「非零项 ≥90% 为负就整体乘 −1」，会把真实的负灵敏度（加厚反而变柔）洗成正的。
现在符号只来自两处：响应名的 `NEG` 前缀，或配置 `response_sign`（只接受 ±1，其它值报错）。
90% 为负只打印提示，让用户决定是改测量点还是显式翻转，工具不替物理做决定。

**附带（同类：宁可失败也别给个像样的错结果）**

- `.sens` 块长度 ≠ 设计变量数 → 直接失败（按行号对 PID 会整体错位）；
- `.slk` 与 config 推断都对不上块数 → 直接失败，删掉「按量级猜名字」的兜底（`guess_names` 已删）；
- 基线 `KTOR` 读到负值 → 提示检查 fl/fr 与载荷方向（仍按 |K| 输出）。

**4. `run_optistruct.py` 的产物完整性**

旧逻辑只删 `.out` 和 `.0.sens`，**不删 `.slk`**：上一轮的响应名会被 `parse_sens` 当成这一轮的，
比读不到更隐蔽。现在：

- 启动前 `cleanup_stale()` 清三件套；
- 提前终止要等 `.slk` 已写出响应名（`C;K"..."`）才动手；
- 杀进程后等文件大小稳定，再逐个校验 `.out/.0.sens/.slk` 存在、非空、mtime 不早于本次启动；
- 任一不合格返回 1，并提示「去掉 `--stop-at-sens` 重跑」。

**没做**：模态灵敏度。技能描述里「与模态响应」是超范围声明（代码只有 STATICS），
这句已删；模态（`FREQ` 响应 + `EIGRL` + 振型追踪/MAC）留独立子模块，不在本版。

测试 63 → **78 checks**：分工况下限、缺工况报错、多工况 stiffness 拒绝、`response_sign` 显式翻转与
非法值、块长度失败、响应名失败、`.slk` 清理与 mtime 判定。

### 修订：`biw-overlay-topology` 按审查意见改掉一处力学错误、三处求解控制

评审提了 10 项，这里逐条落地或明确不做的理由。

**力学（这条是硬错误）**：原文写「两层共面叠加 `2D`，真实 2t 整板是 `4D`」。
`D = Et³/12(1-ν²)`，整板厚度 2t 时 `D_bonded = 8D`，比值是 **4 倍**不是 2 倍。
同时把「刚度增益偏乐观」改成方向不确定——面内共节点连续传力会**高估**（真实点焊只在
焊点传剪力），面外无厚度偏置、缺平行轴项（`2D` 对 `8D`）会**低估**，净误差取决于焊点
布置与搭接形式。结论从「偏乐观」改为「只用于位置筛选，增益必须第三阶段复算」。

**DESMAX 分档**：新增 `mode: quick|final`，quick=8（首轮筛选）、final=80（正式方案）；
显式 `desmax` 覆盖 mode。`--dry-run` 在 `<40` 且带 `MINDIM` 时打印提醒。
`MINDIM` 同时和平均单元尺寸比一比，不在 3–12 倍就警告。

**DESOBJ 落点**：旧逻辑按「哪行有 `DISPLACEMENT/STRESS`」插 `DESOBJ`，且只看文件级
是否已有——没有输出请求的模型一条都插不上，多工况模型会插进第一个工况。现在按
`target_subcase` 定位，插在该工况块内；多工况不指定直接报错；并校验该工况有
`SPC`/`LOAD`。`DESGLB` 也从 I/O 段挪回 case control。

**编号撞车**：`DRESP1`/`DCONSTR`/`DTPL` 的编号先扫模型是否已占用，撞了自动让开
（自由格式行按逗号取字段，固定格式行按 8 列取）。

**输入预检查（静默少选停了）**：

| 情况 | 旧行为 | 现在 |
|---|---|---|
| `INCLUDE` | 当普通行跳过，网格没进设计域 | 递归展开（相对路径、环检测、深度≤8），找不到就报错 |
| `GRID*`/`CQUAD4*` 大字段 | 按 8 列读，坐标/节点全错 | 16 列解析，摘要记行数 |
| 区域内 `CQUAD8`/`CTRIA6` | 静默不选 | 报错并给出类型计数 |
| 选中单元引用 `PCOMP`/未解析 PID | 静默用 MID 1、厚度 0 | 报错 |
| `MAT1` 密度单位 | 直接相乘，增重可差几个数量级 | 按 t/mm³ 校验 1e-11..1e-6，越界报错 |

**选域与载荷口径**：`region` 与 `pids` 同时给时必须写 `selection`，不再靠隐式优先级；
`moment_Nm` 改为必填，`postprocess.py` 没有 `--moment-nm` 也不再有 2000 N·m 的隐式默认，
改为从摘要读。

**没做的（写进 SKILL 与 §5，而不是假装支持）**：多材料质量预算（`DRESP1 MASS` + PID
列表）——该卡片未在 OptiStruct 2020 上验证，现在 `budget.mode=mass` 直接拒绝并说明
原因；多预算批量优化、真实加强板 + 焊点建模仍是待办。

测试从 32 → **49 checks**：新增「无输出请求仍有 DESOBJ」「多工况只进目标工况」
「INCLUDE 递归 / 缺失报错」「大字段解析」「CQUAD8 与未解析 PID 拦截」「单位/密度/
扭矩/selection 四类守卫」「编号自动让号」。Model3 真实模型 dry-run 复现
407 303 单元 / 13.83 m² / 79.2 kg / 平均单元 5.8 mm（`MINDIM` 3.4 倍）。

### 新增：第九个技能 `biw-overlay-topology`（叠层壳拓扑优化）

料厚灵敏度只能回答「哪些件值得动」，回答不了「在这件上的**哪里**加材料」。这个技能补上后半段：
把候选钣金件复制一层当设计域，让优化器在质量预算内决定材料落在哪。

**不是新算法**：用的就是 OptiStruct 标准壳单元拓扑（密度法）。新的是建模方式——
复制单元与底层**共用原节点**（不建节点、不加 RBE2），单元号全新，按底层 `MAT1` 拆成独立
`PSHELL`（`T` = 加强层厚度，`T0` 留空即 0），于是 `K(ρ) = K0 + Σρ^p·Ke`，
优化只作用在新增的那一层。

| 文件 | 作用 |
|---|---|
| `scripts/build_overlay.py` | 选域（几何盒 / PID 白名单）→ 复制单元 → `SOL 200` + `DTPL/DRESP1/DCONSTR/DOPTPRM` → 回读自检 |
| `scripts/postprocess.py` | `.dens` + `.out` → 阈值面积/等效厚度/增重、`K = T²/(2C)` 迭代曲线 |
| `references/overlay-topology.md` | 原理、卡片全字段、与 Free-size/Topography 的边界、共面叠层 2D vs 4D 的局限 |
| `tests/test_overlay.py` | 32 checks，纯文本夹具，不占 license |

**Model3 BIW 实算**（同日，`BIW_torsion_20261212`）：候选区 400 < x < 3000、|y| ≤ 820、
−120 < z < 420，选中 407 303 个壳单元（13.83 m²），按材料分 16 个 PSHELL；全保留 79.2 kg，
体积分数 0.10 → 预算 7.9 kg。datacheck 通过，自由度仍是 8 583 608——
**与基线一字不差，这是「共用原节点」最直接的证据**。

**卡片坑（都是这台机器上撞出来的，测试已锁）**：

| 报错 | 原因 | 正确做法 |
|---|---|---|
| `#1993 free format cannot contain more than 9 fields` | 自由格式每行最多 9 字段 | 优化卡用 8 列定列 |
| `#1485 field 2 unrecognized label` / `#1490 unexpected continuation card` | `DTPL` 不接受 PID 续行 | 每卡 ≤6 个 PID，多的另开一张 |
| `#1000 field #9 Expected <name>ID, found "MEMBSIZ"` | 关键字挤在 PID 位 | `MEMBSIZ` 单独一条 `+` 续行 |
| `ERROR 13 Element repeated` | 新单元号只避开了壳单元 | 从**全部 C 卡**（含 CHEXA/CTETRA）取最大号 |
| 质量算成 3.4e9 kg | `MAT1` 的 G 留空，误把 NU 当 RHO | RHO 取第 6 字段 |

另外两条口径写进 SKILL：`PARAM,POST,-1` 在 OptiStruct 2020 上**不生成 `.pch`**，
密度要靠 `DENSITY,OPTI,DES,TOPO,YES` 出 `.dens`；纯扭下 `θ = 2C/T`，所以每轮
compliance 可直接折算成刚度，不必等位移后处理。

### 改名：项目品牌升级为 CAEWeave

不是重构，是定位升级。项目从「一个 ANSA MCP 工具」改成「面向汽车结构仿真的 AI 驱动 CAE
自动化平台」，因为能力早就不止驱动 ANSA 一家：有两个技能根本不碰 ANSA（吃求解器 deck），
还有一套模型自证与工作流编排。

| 项 | 旧 | 新 |
|---|---|---|
| 项目名 | ANSA_MCP | **CAEWeave** |
| 英文副标题 | — | AI-Powered CAE Workflow Automation |
| 中文名 | — | 智能 CAE 工作流自动化工具集 |
| 理念 | — | Connect Tools. Automate Workflows. Verify Engineering. |
| ANSA MCP 的角色 | 项目本身 | **CAEWeave 的 ANSA 连接器**（模块名、工具名、配置键不变） |

**刻意没改的**（改了就破坏兼容，一律保持原样）：

| 保留项 | 值 |
|---|---|
| MCP 服务模块 | `ansa_mcp_server.py`（不进包重命名，`py-modules` 原样） |
| 22 个工具名 | `ansa_status` / `ansa_run_python` / … 全部不变 |
| `mcp.json` 服务键 | `ansa` |
| 环境变量 | `ANSA_MCP_TIMEOUT` / `ANSA_MCP_RESULT_LIMIT` / `ANSA_MCP_WORKSPACE` |
| 状态文件 | `.ansa_mcp_state.json` / `.ansa_mcp_ledger.json` |
| 技能目录 | `skills/ansa-*`、`skills/biw-*` 八个，一个没动 |
| 控制台脚本 | `ansa-mcp` / `ansa-mcp-doctor` 保留为别名 |

**改了的**：

- `README.md` / `README.en.md` 首页重写：品牌块、定位、六项核心能力（逐条标「已实现 / 架构已就位 /
  Planned」）、技术架构图（Connector 层 + Skill 层 + 验证层）、Roadmap 表。
- `pyproject.toml`：`name = "caeweave"`、版本随日期到 `2026.12.12`、description/keywords 重写、
  新增 `caeweave` / `caeweave-doctor` 两个 console script（`ansa-mcp*` 同时保留）。
- `USAGE.md` 标题与首段、`HANDOFF.md` 头部命名说明、`README.en.md` 架构段。
- `ansa_mcp_server.py` 顶部 docstring 加一段：本模块即 CAEWeave 的 ANSA 连接器，改名后
  模块名与工具名保持不变——只有注释，无代码改动。

**为什么 Roadmap 要单列**：HyperMesh 连接器、Abaqus/ANSYS 求解调用、Nastran 提交求解
都**没有实现**。旧 README 从没承诺过，新文案里也不能暗示；所以单独一张表标 `Planned`，
并写清「当前唯一的求解器自动化是 OptiStruct SOL 200 DSA」。

### 补：GitHub 仓库名改为 `CAEWeave`

仓库从 `supergalileo/ANSA_MCP` 改名为 `supergalileo/CAEWeave`。GitHub 对旧 slug 仍然重定向，
老链接不会 404，但文档里不该留旧地址：

| 位置 | 改动 |
|---|---|
| `README.en.md` | `git clone` / `cd` / `uvx --from git+…` 三处换成新 slug，去掉「slug 暂时没变」的注记 |
| `USAGE.md` | `uvx --from git+…` 换成新 slug |
| `pyproject.toml` | `Homepage` / `Source` / `Changelog` 三条 URL |
| `.github/ISSUE_TEMPLATE/config.yml` | 两条 contact link |
| 本地 git | `origin` 换成新 URL（否则每次 push 靠重定向） |

`CHANGELOG.md` 自身的历史条目里若出现过旧地址，保留不改——那是当时的记录。

### 新增：第八个技能 `biw-stiffness-header`（VTD-DS-071 刚度 / 模态工况头文件）

`supergalileo/biw-skills` 仓库并入本仓库。那个仓库里只有两个技能，`biw-thickness-sensitivity`
与这里 12-10 收的那份**逐字节相同**（`diff -rq` 零差异），所以真正新增的只有这个：

| 文件 | 作用 |
|---|---|
| `scripts/scan_rbe2.py` | 扫全部 RBE2 主节点 → 按轮罩窗口分四象限取 z 最高者 → 出俯视图 SVG，四个候选圈出来标节点号 |
| `scripts/build_cases.py` | 三工况（扭转 / 弯曲 / 模态）× 两格式（optistruct / nastran）× 两输出（header 片段 / 完整 deck） |
| `references/vtd-ds-071.md` | 规范要点：三条分支差异、式 (1)–(12)、取值点规则、求解设置 |
| `SKILL.md` | 第 0 步"必须确认 4 个 RBE2 座点"是硬门禁——抓错点算出来的刚度看着合理却全错 |

`biw-skills` 那个仓库可以归档了：内容已全部在这里，且带离线测试。

### 修：并入时抓出七处，一处是同类 bug 第二次出现

| # | 文件 | 问题 | 后果 | 修法 |
|---|---|---|---|---|
| 1 | `build_cases.py` | `key = line[:8]` 取 `"BEGIN BULK"` 得到 `"BEGIN BU"`，和 `"BEGIN"` 比**永远不等** → 有工况段的模型被当裸 bulk | 生成的新 deck 里有两份 `BEGIN BULK`，`ERROR #2452`，一个单元都没算；模型自带的 `SOL/CEND/SUBCASE` 也被抄进去 | 改判 `line.upper().lstrip().startswith("BEGIN BULK")`；自带工况段丢弃并打印行数 |
| 2 | `build_cases.py` | 模型 bulk 里残留的 `SPC1 1` / `FORCE 2` 会和生成的**同号** | Nastran 对同号 `SPC1` 是**并集不报错**，边界悄悄多出一组约束，结果看着对却错 | 新增 `find_card_collisions()`：命中的卡打到控制台，同时写进 `cases_summary.json` 的 `card_collisions` |
| 3 | `assets/config.example.json` | `"model"` 写的是本机桌面路径 | 换机器直接跑不起来，且违反「文档不写机器路径」 | 换成 `<case>/BIW.nas`（`test_no_abs_paths` 照样过） |
| 4 | `build_cases.py` | `main()` 里 `if ... bending_auto_load ...: box = None; grids_load = None` 两个变量后面没人用 | 死代码，看不出是漏了逻辑还是删剩的 | 删掉 |
| 5 | `scan_rbe2.py` | 打印 `"%d 张 RBE2，%d 个主节点" % (len(spiders), len(spiders))` | 两个数永远相等；两张卡共用一个主节点时卡数就被少报 | `read_rbe2` 同时返回卡数，改签名 |
| 6 | `scan_rbe2.py` | 注释写"每 6 个取 1"，代码画的是全部点 | 注释与实现不符，后人会照着注释去"修" | 注释改成实情（主节点两千量级，抽稀会漏塔顶点） |
| 7 | `scan_rbe2.py` | `open(path, "w").write(...)` 不关文件 | Windows 上句柄未释放，紧随其后读同一文件偶发空 | 改 `with open(...)` |

第 1 条值得单独记：12-10 收 `biw-thickness-sensitivity` 时，同一个坑以「模型整段抄进 bulk」的形式
出现过一次，当时的修法是"只取 BEGIN BULK 之后的段"。这次换到兄弟技能里，同一个 `BEGIN BULK`
判定用了另一种写法，又挂了一次——**卡名占 8 列的定列格式**是根源，不是哪一处的笔误。

### 新增：离线测试 72 checks

`skills/biw-stiffness-header/tests/test_build_cases.py`，不启动求解器、不占 license。钉住的是：

- `F = 2.0e6 / b` 用的是前减左右 **y 距**（1200 mm → 1666.7 N），力值按数字断言，不只比卡片格式；
- `EIGRL` 字段序 `SID, V1, V2, ND`，且 ND 是整数（写成实数 `ERROR #1000`）；
- 裸 bulk（无 `BEGIN BULK`/`ENDDATA`）与带工况段两种输入，后者**必须**只有一份 `BEGIN BULK`；
- `--emit header` 不含模型 bulk，`--emit deck` 含；nastran/optistruct 的输出卡与 PARAM 数量差异；
- 座点号不存在时退出码非 0；
- `scan_rbe2`：续行从节点计数、四象限取 z 最高、`|y|<150` 前后中点、SVG 是合法 XML 且标出了节点号。

### 顺带

- `README.md` / `README.en.md` / `USAGE.md` / `HANDOFF.md` / `tests/README.md` 的技能数统一到八个
  （en 那份原来还写着 4 个，USAGE 写着六个），CI 加上新测试。
- `tools/sync_skills.py` 是 glob 的，第八个技能自动进同步范围，无需改代码。

## 2026-12-11

### 改：pre-push 钩子不再吞掉同步输出

`tools/sync_skills.py --install-hook` 装的钩子原来是：

```sh
"$PY" "$SYNC" --quiet >/dev/null 2>&1
```

两个毛病：一是输出全进了 `/dev/null`，同步真失败时屏幕上什么都没有，仍然「静默漂移」；
二是无论成败都 `exit 0`，连"这次 push 带着旧副本"这种事都没有痕迹。

现在的行为分三档，**依然永远 `exit 0`，不阻塞 push**：

| 情形 | 表现 |
|---|---|
| 装配副本本来就一致 | 不出声（`--quiet` 只打 `synced`，钩子只在里面有 `updated` 时才转发） |
| 这次补装/更新了副本 | 一行 `pre-push: synced (N skill(s) updated)` |
| 同步失败（rc≠0） | stderr 三行：失败码、工具的原始输出、怎么修 |

`tests/test_sync_skills.py` 补 4 条不启动任何东西的检查：钩子文本含失败告警、以 `exit 0` 收尾、
不吞输出、带 `MARKER` 好让 `--install-hook` 能刷新旧版本。15 → 19 checks。

实跑确认两条路径：副本一致时无声；塞一个 rc=3 的假同步脚本进去，stderr 打出告警、push 照过。

## 2026-12-10

### 新增：第七个技能 `biw-thickness-sensitivity`（OptiStruct DSA 料厚灵敏度）

从 `_dist` 的分发包继承进仓库。这是本仓库第一个**不依赖 ANSA** 的技能：输入求解器 deck，
用 OptiStruct SOL 200 的原生设计灵敏度（DSA）算出每个 PSHELL 厚度对扭转刚度/弯曲刚度的
偏导，出排序、柱状图与减重方案。

| 文件 | 作用 |
|---|---|
| `scripts/inspect_model.py` | 只读体检：规模、质量、包络、厚度、已有工况卡、节点校验 |
| `scripts/build_dsa_deck.py` | 生成 SOL 200 DSA deck + 自检（列位/列宽/节点/符号/工况卡剔除） |
| `scripts/run_optistruct.py` | 跑求解器，`.0.sens` 落地即提前终止；求解器按「盘符 × 模板」自动发现 |
| `scripts/parse_sens.py` | `.sens` → CSV：响应名、单位换算、符号归一、回读基线 K0，写 `sens_meta.json` |
| `scripts/make_report.py` | 柱状图 + Markdown 摘要（Top20、+10 % 叠加、低效件减重） |
| `references/*.md` | VTD-DS-075 要点、已验证卡片模板、报错对照 |
| `examples/*.md` | 副车架 / Model3 两份完整实算报告（历史记录，路径按当时保留） |

### 修：随包脚本的 11 个缺陷（全部在 OptiStruct 2020 上实测确认）

审查不是读代码找"像 bug 的地方"，而是把 class5 副车架真的跑了一遍（静力 13 s、
SOL 200 + DSA 18 s），拿 `.out`/`.sens`/`.pch` 对照。发现的问题按严重度：

| # | 文件 | 问题 | 证据 | 修法 |
|---|---|---|---|---|
| 1 | `build_dsa_deck.py` | 把输入模型整段抄进 `BEGIN BULK`。模型自带 `SOL/CEND/SUBCASE/BEGIN BULK` 时就出现**两个** `BEGIN BULK` | `*** ERROR #2452 BEGIN BULK repeated in the input file`，`PROGRAM STOPPED`，一个单元都没算 | 只取 `BEGIN BULK` 之后的 bulk 段；模型自带的 `SPC/SPC1/SPCADD/FORCE/MOMENT/LOAD/PLOAD*` 一并剔除（编号会跟新生成的撞），剔了多少写进 `dropped_case_cards` |
| 2 | `build_dsa_deck.py` | `DEQATN` 卡名只占 7 列（`"DEQATN " + id`），方程落在第 16 列而不是 17 | 与本技能自己的 `references` 规则冲突，实测同一写法在换行位置后报 `#1601` | 卡名 `ljust(8)`，ID 占 9–16，方程从 17 起 |
| 3 | `build_dsa_deck.py` | `f8(1.0)` 写出 `"       1"`，`DCONSTR` 下界变成整数 | 规则明确：整数下界被当 TABLEDi 编号（`Missing TABLEDi #1`） | 新增 `f8r()`：实数字段一律带小数点；`f8`/`f8r` 的科学计数兜底改成 `%.2e`（`%.3e` 是 9 字符会串位） |
| 4 | `build_dsa_deck.py` | 扭矩用 `F = abs(load[0].fz)`，即"每侧只有一个加载点" | class5 每侧 2 个点（±500 N），按 `load[0]` 得 T=380 000 N·mm，实际 760 000；`C=T·L` 差一倍 | 改成 `Mx = Σ(y·Fz − z·Fy)` 按坐标求和，任意布点都对；`torque_Nmm` / `ktor_constant_C` 写进返回值 |
| 5 | `build_dsa_deck.py` | 刚度响应用 `DCONSTR … 1.0` 兜底"非绑定约束"，而**约束满足就不会 active**，`.sens` 里没有刚度块 | 实测：`fl/fr` 配反时 K=−2.592E+09 被违反→出块；配正后 K=+2.592E+09 满足→只剩 MASS 一块 | 加 `objective` 模式：默认 `stiffness`（`DESOBJ(MIN)=20` 指向 `NEGKTOR`，目标必成块，不需要基线 K）；`mass` 模式要求 `constraints.lower≈基线×0.995`，缺了就警告 |
| 6 | `build_dsa_deck.py` | `DESOBJ(MIN)` 写在 `CEND` 之后（全局） | `*** ERROR #557 DRESP1 2 is not referenced from within a static SUBCASE` | `DESOBJ` 写进 `SUBCASE 1`；`DESSUB` 只在 mass 模式写（否则 `#553 Nonexistent constraint #30`） |
| 7 | `parse_sens.py` | 块名按"条数"对齐。位移响应落在 SPC 自由度上时不单独成块（实测 4 个位移响应一个块都没有） | 块数 ≠ 响应数时 dK 会贴到错的 PID 上 | 名字来源三档：`.slk` → 按 config 推断（`MASS`? + `KTOR/KBEND`，含 `NEGKTOR` 符号）→ 量级猜 |
| 8 | `parse_sens.py` | 符号归一 `neg >= 0.9*len(vals)`：薄弱件灵敏度**正好为 0.0**，25 件里 6 个 0 就把归一稀释掉 | 报告整篇负数（"Top5 各 +10 % 厚 → −15.24 % 刚度"） | 只统计非零项；`NEGKTOR` 前缀按 `-1` 换算 |
| 9 | `make_report.py` | SVG 里 `width="100%%"`（未被 `%` 格式化的字面量）、减重候选把负灵敏度件也算进去、"效率 ≤ 中位"缺失 | SVG 不是合法属性；负灵敏度件被当成"低效"列进减薄名单 | 修字面量；候选只取 `dK>0 且 dM>0`，按效率中位数筛，件数不足 40 时不"全选" |

顺带：`run_optistruct.py` 里写死的 `F:/Altair/2020/...` 换成自动发现（`OPTISTRUCT_BAT` >
`--solver-bat` > config > 扫盘），`.out` 轮询只读末尾 64 KB（大模型 `.out` 几十 MB）；
`inspect_model.py` 空模型/指错文件不再抛 `ValueError`，直接报"没有可统计的内容"并 exit 1，
有 CHEXA/CPENTA/CTETRA 时提示"质量只算 PSHELL"。

### 实算：class5 副车架（66 899 壳 / 41 万自由度）

| 项 | 值 |
|---|---|
| 生成 deck | 7.2 MB，10 s（模型自带 `SOL 101/CEND/SUBCASE` → 剔除 1 SPC1 + 4 FORCE） |
| 求解（SOL 200 + DSA，8 线程，`--stop-at-sens`） | **18 s**，0 个 ERROR |
| 基线刚度 K0 | 2.592×10⁹ N·mm/rad = **45 239 N·m/deg**（单点测法；报告口径两点平均是 50 972，差在测点选择） |
| dK/dt（DSA 切线） | PID 5 = **7 073** (N·m/deg)/mm |
| 同一件的有限差分（+10 %，另跑 2 次 SOL 101） | **6 987** (N·m/deg)/mm，DSA 高 **1.2 %**（切线 vs 割线，方向与量级都对） |
| 排序 | PID 5 / 13 / 11 / 14 / 12 / 3 …，与 `examples/01` 的 25 件排序一致 |

也就是说 `C = T·L`、单位换算、符号归一三处现在互相对得上；改之前的 `F·L*L` 版本在这份
"每侧两个加载点"的模型上会把绝对值算成一半，而排序看不出来——这类错误最容易蒙过关。

### 实算：Model3 白车身（1 435 909 GRID / 1 332 662 单元 / 135 PSHELL / 8.6 M 自由度）

| 项 | 值 |
|---|---|
| 生成 deck | 204 MB，10 s（纯 bulk 模型，没有 case control 可剔） |
| 求解（14 线程，`--stop-at-sens`） | **34.5 min**（静态 + DSA 迭代 0），0 个 ERROR；scratch 峰值 **51 GB**（out-of-core，估算上限 126 GB） |
| 基线刚度 K0 | −5.793×10⁸（`NEGKTOR`）→ **10 111 N·m/deg**，与 `examples/02` 手搭 deck 的 10 110 一致 |
| Top 灵敏度 | 174 = **+1080**、13 = +658、201 = +630、215 = +590、33 = +555 (N·m/deg)/mm |
| Top5 / Top20 各 +10 % 厚 | **+5.38 % / +10.22 %**（`examples/02`：+5.38 % / +10.22 %） |
| 最低效 40 件各 −10 % | 减重 **9.0 kg（2.3 %）**，刚度 **−0.17 %**（`examples/02`：8.9 kg / −0.16 %） |

前十名的 PID 与数值与 2026-12-09 那份手搭 deck 的报告**逐位对齐**，差在 dM 来源
（本次用几何 `mass/t`，报告当时读 `.sens` 的 MASS 块）与 40 件选取的边界。

### 修（第二轮，mass 模式实测又抓出两个）

| # | 问题 | 证据 | 修法 |
|---|---|---|---|
| 10 | 第一轮把 `SENSITIVITY/SENSOUT/OUTPUT,HGSENS` 顺手缩进了 `objective=stiffness` 分支 | mass 模式跑完 25 s、**没有 `.0.sens` 也没有 `.0.slk`**，`.out` 一句报错都没有——最阴的一种失败 | 三条 I/O 请求无条件写进 `SUBCASE 1` |
| 11 | `DESOBJ(MIN)` 的位置只对了一半 | `#557` 有两种相反措辞：含 `DISP` 的 `DRESP2` 要写在子工况**内**，`MASS` 要写在第一个子工况**之前**；摆反都直接停机 | 按 `objective` 自动选位置 |

`parse_sens` 的 K0 正则原来要求带符号（`[-+]`），而 `RETAINED` 表里正值写作 `2.592E+09`，
mass 模式下就读不出 K0；已放宽为可选符号。

### 新增：离线测试 63 checks（不启动求解器、不占 license）

`skills/biw-thickness-sensitivity/tests/test_build_deck.py`：造 8 个 GRID 的固定格式小模型，
把上面 9 个缺陷逐条钉住（重复 `BEGIN BULK`、`DEQATN` 列位、`DCONSTR` 小数点、扭矩求和、
`fl/fr` 配反的警告、同节点除零、缺节点、覆盖保护、`NEGKTOR` 符号、0 值不稀释归一、
SVG 是合法 XML、减重名单排除负灵敏度）。已接进 CI 与 `tests/README.md`。

`tests/test_no_abs_paths.py` 改为先剥掉 `http(s)://` 再匹配：`<svg xmlns="http://…">`
会被读成 `p:/` 的假阳性。

### 未验证 / 别当成已验证

| 项 | 状态 |
|---|---|
| Model3 白车身（8.6 M 自由度）全链路 | ✅ 已实算：34.5 min，K=10 111 N·m/deg，Top5 +5.38 %，与手搭 deck 的报告逐位对齐（见上） |
| `objective=mass` + 贴近基线的 `DCONSTR` | ✅ 已实测（class5）：`lower=2.580e9` → `RETAINED` 标 `A`，`.sens` 两块，dK 与 stiffness 模式逐位相同 |
| 弯曲工况 `KBEND` | 卡片按同一套规则生成，**没有实算过**；`dKB_N_per_mm` 列未验证 |
| `NEGKBEND` | 同上 |
| 23.x / 25.x | 只在 2020（本地唯一一份）上跑过 |

## 2026-12-09

### 改：全项目不写机器相关的绝对路径

示例里的 `D:/case/...`、`C:\path\to\python.exe` 换到下一台机器就是错的，而且真被
照抄过——那次运行在找一个不存在的盘。现在：

| 位置 | 做法 |
|---|---|
| 文档 / SKILL 示例 | 一律占位符：`<case>` / `<out>` / `<project>` / `<parts>` / `<repo>` / `<盘>:\...` |
| `mcp.json` 示例 | `"command": "<python 可执行文件>"`、`"ANSA_HOME": "<ANSA 安装目录>"` |
| 安装目录候选列表（`ansa_doctor` / `parallel_batch` / `switch_ansa` / `build_api_index`） | 改成「盘符 × 模板」生成，不再写 `C:` / `D:` / `F:` 具体盘，`F:\ANSA` 这类自定义根进模板 |
| 服务端兜底 `DEFAULT_ANSA_HOME` | 由 `%ProgramFiles%` 推导，不再写死 `C:\Program Files\...` |
| 测试里的假路径 | 用 `tempfile` / `os.path.abspath` 现算 |

新增 `tests/test_no_abs_paths.py`：扫活文档（README / USAGE / HANDOFF / SKILL / references /
docs / tests README）**和 Python 源码**里的盘符路径，发现就失败。`CHANGELOG.md` 作为历史
记录豁免——按当时的路径保留，不改写；`tools/split_instances.py`（12-08 的临时脚本，
未入库、带操作者本机路径）豁免。

### 新增：`tools/sync_skills.py`，技能安装副本不再靠手工复制

12-08 的教训（见下节「起因」）本质上是**安装副本落后于仓库**：`~/.workbuddy/skills/`
里三个技能是 11-17 ~ 12-05 分批复制的快照。这次核查又发现 **胶粘 / 焊点 / 衬套三个技能
根本没装**——agent 侧调用它们会直接找不到技能。

`tools/sync_skills.py`（纯标准库）：

| 用法 | 作用 |
|---|---|
| `python tools/sync_skills.py` | 仓库 `skills/` → 安装目录，按内容比对复制，并删掉仓库已移除的旧文件 |
| `--check` | 只比对，有漂移 exit 1（可进脚本/CI） |
| `--dest DIR` | 换目标（另一个 agent 的技能目录，或另一台机器） |
| env `ANSA_SKILLS_DIR` | 不给 `--dest` 时的默认目标；优先级 `--dest` > 环境变量 > WorkBuddy 默认 |
| `--no-prune` | 保留仓库里已删除的文件 |
| `--install-hook` | 写 `.git/hooks/pre-push`，推送前自动同步；找不到 `python` 会退回 `.venv` 解释器，且永不阻塞推送 |

它**只碰 `skills/` 下真实存在的六个目录**，用户装的其它技能不动。
本次执行：补装 3 个缺失技能，六个目录 66 个文件全部与仓库逐字节一致（`--check` 返回 0），
pre-push 钩子已装。新增 `tests/test_sync_skills.py`（15 checks）。

### 起因：这次是在一份旧副本上重跑，两个「新发现」其实是重复劳动

12-08 的 class5 全链路（拆件 → 中面网格 → 焊缝 → 焊接螺母 → 交付）跑在
`~/.workbuddy/skills/` 里，那份**不是仓库**，是不同时间分批复制的安装快照：
seam-weld 停在 11-21/22，parallel_batch 停在 11-28，midsurface / bolt 停在
12-05（`489e8e6`）。逐文件与 git 历史比对能精确对上这些提交。

后果是 12-07 仓库里已经修好的两个 bug 被重新踩了一遍：

| 12-08「发现」 | 仓库早已修好 |
| --- | --- |
| 多实例件只导出一份几何，31 个螺母只剩 5 个 | `8c4b683`（12-07 22:40），commit message 写的就是 class5 这 16 条焊道和 31 个紧固件 |
| `parallel_batch.py` 相对路径让 worker 秒退 | 仓库 `parallel_batch.py` 已有 `abspath`，且多处理了 `materials` |

所以本次**丢弃这两份修复**，以仓库实现为准。仓库的 `28fff35` 还专门修过
「仓库里跑测试时旧副本先命中」，但 12-08 全程用绝对路径 `exec`/`open`
指向 `~/.workbuddy/skills/`，绕过了 `scripts_dir()` 的优先级。
晚上已把三个 skill 的安装副本整体换成仓库 HEAD，分叉消除。

**策略差异，别混用**：12-08 的临时方案（`tools/split_instances.py`）是
「每个装配实例导出一个独立 `.stp`」，仓库修复是「一个 STEP 里放 N 个 body
并补 `SHAPE_REPRESENTATION_RELATIONSHIP`」（后者经 ANSA 24.1.2 实测
12 PSHELL）。前者不进仓库；`tools/split_instances.py` 的自造 fixture 喂给
ANSA 会崩（见 12-08 那条记录）。

### 新增：体积门 —— 中面网格 × 板厚要等于几何体积

单元数、边长 P50、厚度名、quad 比全都能通过，中面却可能是错的：丢一个面、
厚度配错面、网格太粗。唯一能抓住它们的是让网格复现零件的体积。

| 文件 | 跑在哪 | 作用 |
| --- | --- | --- |
| `scripts/volume_geom.py` | ANSA 内 | 原始面划 2.5 mm 面网格，散度定理 `V = Σ dot(p0,(p1-p0)×(p2-p0))/6` 算封闭实体体积 → `_volume_geom.json` |
| `scripts/volume_check.py` | 纯 Python | `.nas` 里所有壳单元面积和 × PSHELL 的 `T`，与基准比；超差 exit 1，另出 `体积超差清单.csv` / `体积无法校验清单.csv` |
| `scripts/make_summary.py --geom` | 纯 Python | 判定并进 `汇总.csv`（体积判定 / 体积偏差% / 几何体积mm3 / 网格体积mm3），另写 `体积校验.csv` |

为什么不用 `base.CalcSolidVolume`：它只吃 VOLUME / SOLID，STEP 导入产生的是
FACE（NURBS），`DefineVolumeFrom` 也不接受面列表。只能划一次面网格再积分。

class5 的 25 件实测：偏差 **-0.90% ~ -0.09%**，均值 **-0.44%**，0 超差、
0 无基准。全部略偏小是中面内接于曲面的多边形损失，不是缺陷。

**这道门看不见的**：厚度内外同时偏。`T` 同时进入 `V_mesh` 和几何体积的壁厚，
系统性偏移会抵消。它抓「配错面」，不抓「卡尺错」。

解析 `.nas` 踩的坑已写进脚本注释：ANSA 写固定 8 列宽，两个负数紧贴
（`-495.048-402.845`），`split()` 会整行丢弃（A_mesh = 0）；正则也不行，
两个各占满 8 列的正数会粘成一个数（A_mesh 大 6 倍）。只有按列切片可靠，
且卡片名自带数字（`CQUAD4` 的 4），必须从第 9 列开始解析。

### 新增：`--target` 把目标单元长度变成参数

`mpar` 里默认 `target_element_length = average`，`mesh.SetMeshParamTargetLength`
要的是 ANSA defaults 的**键名**不是数字，传数字字符串回答 `Invalid label given`
且不给任何警告。`process_part.mpar_with_target()` 复制 mpar 并改写那一行；
`parallel_batch.py --target 8` → `process_folder.py` → `process_part.py` 三跳
透传。实测 `--target 8` 的 P50 为 7.67–7.86 mm。缺 mpar / qual 现在会打印
WARNING，不再静默回落 ANSA 默认值。

### 修：连接侧四处

| 文件 | 问题 | 修法 |
| --- | --- | --- |
| `shell_rep.py` | 四边形 realize 后残留 0.005–0.05 mm 的 RBE2，求解器会拒绝 | 抽 `cleanup_rigid()`：按「连接是否认领」删 RBE2，删 <2 节点的 RBE3；孤儿 PSHELL **只报告不删**（删 PSHELL 曾让 GRID 重编号 74 个） |
| `seam_final.py` | 只按 part 数判好坏，四边形下「两个 part + 无单元」算好 | 抽 `connections_without_fe()`，报告 `n_conn_no_fe`，新增 `delete_no_fe` |
| `seam_chunks.py` | 硬编码 RBE2，四边形流程会把 RBE2 蛛网塞回去 | 抽 `realize_chunks()`，新增 `fe_type` 参数 |
| `bolt_connection.py` | 目录只扫 `.catpart`，装 STEP 的目录返回空且无报错 | `BOLT_EXT` 扩到 8 种 CAD 格式；路径不存在告警；无面 / 无轴线的件写 `bolt_skipped.json` |

### 新增测试（全部离线，不占 license）

- `skills/ansa-midsurface-mesh/tests/test_volume_check.py`（13）：固定 8 列解析、
  面积与 T、阈值、三张 CSV、exit code、散度定理单位四面体
- `skills/ansa-midsurface-mesh/tests/test_target_length.py`（7）：mpar 改写、
  三跳透传、`write_runner` 注入
- `skills/ansa-seam-weld/tests/test_connection_fixes.py`（10）：三个抽出的
  辅助函数，fake 实体，不 fake 整条 ANSA 会话
- `skills/ansa-bolt-connection/tests/test_bolt_files.py`（4）：8 种后缀、
  缺失路径告警、skipped 明细

为可测性把三处散在 `run()` 里的逻辑抽成独立函数，外部行为不变。
`volume_geom.run()` 仍需真 ANSA，只有 `shell_volume()` 用 fake 实体离线测过。

## 2026-12-08

### 新增：需要实体网格的件单独进 `11_solid`

`split_step.py` 多一个类别：**铸件 / 锻件 / 厚壁件** 归到 `11_solid`，不进中面管线。
判据**只看名称**（铸件/铸造/锻件/铸铝/铸铁/厚壁/casting/forging/forged）。
故意不加几何规则：同样 100×80×60 的 bbox，既可能是 1 mm 深的冲压盒，也可能是 60 mm
的铸件，按包围盒判会把深拉件全判成实体件。真正的检测在 ANSA 里——主导墙厚超过
`max_sheet_thickness` 的件由 `process_part.py` 记成 `status=not_sheet_metal`，
汇总表的 `06_非钣金_未纳入` 就是实体网格候选，操作者把这些 STEP 挪进 `11_solid/`。

顺带：`SOLID_BODY` 这种通用英文名不触发（词表里没有裸 `solid`），已用测试钉住。

### 改：中面技能写明适用范围，连接件按族分开归档

两件事一起做：

1. **范围写清楚**。`ansa-midsurface-mesh` 以前只说「thin-walled 闭合实体」，
   没说不吃什么。现在 SKILL.md 有 *Scope* 一节：**只做钣金件 + 少量等厚注塑件**，
   判据是几何（墙体厚度 ≤ `max_sheet_thickness`），不是材料；变厚度注塑件（筋/凸台）、
   厚铸件、玻璃/泡沫/密封条、以及全部连接件都明确列为不支持。
2. **分类落到文件夹**。`split_step.py` 原来把 `螺栓`、`衬套` 都塞进 `02_fastener`，
   而 `胶` 写在非金属词表里 —— 粘胶几何会落到 `06_nonmetal`，没名字的还可能落进
   `01_sheet` 被当钣金划网格。现在按族分开：

   | 类别 | 词/规则 | 文件夹 |
   |---|---|---|
   | 螺栓 | 螺栓/螺钉/螺柱/bolt/screw | `08_bolt` |
   | 衬套 | 衬套/导套/bushing/sleeve | `09_bushing` |
   | 粘胶 | 胶/adhesive/mastic/glue/sealer | `07_adhesive` |
   | 紧固件 | 螺母/垫圈/卡扣/铆钉/堵盖 | `02_fastener` |
   | 焊缝圆管 / 焊点小球 | 名称或回转体 | `03_weld_seam` / `04_weld_spot` |
   | 无 bbox / 判不出 | — | `10_unknown`（原 `09_unknown`） |

   判定顺序：实体名 → 产品名 → 回转体 → bbox。专有词优先于通用词（`橡胶衬套`
   是衬套不是橡胶件，`结构胶` 是胶不是密封条）。**只有 `01_sheet` 进中面管线**。
   新增 `tests/test_split_classes.py`（32 checks）锁住这套词序与目录映射。

### 改：胶粘不叫 ACM，统一叫 adhesive

`ACM` 是 BETA 里点焊那套「六面体 + RBE3」表示的叫法，挪到胶粘上就是错的称呼。
本次把**所有指胶粘的地方**从 ACM 改成 adhesive：README 的技能列表/目录表/连接四类、
USAGE 的技能表与边界、`ansa-adhesive-connection/SKILL.md` 的 description（触发词里
的 `"adhesive as ACM"` 也删了）、脚本 docstring 与示例文件名（`adh_ACM.nas` →
`adh_bond.nas`）、HANDOFF 的技能表与待办。侧车 CSV 的 `rep` 列对胶粘写 `adhesive`
（点焊仍写 `ACM`），`test_adh_verify.py` 的 fixture 同步。

点焊（`ansa-spot-weld`）那边仍叫 ACM —— 那是它的原始语境，不改。
本文件里 2026-12-05 / 12-07 的**历史条目保留原文**（当时就是这么写的），
以本条为准。另外英文 README 的「adhesive 未实现」改成已实现（它在 12-05 就做完了，
一直没同步）。

### 修：`ansa_attach` 连错端口会先把手里的会话掐掉

`attach()` 先 `_close_client()` 再连新端口。端口写错（或那个 ANSA 已经退出）时，
握手失败，而**原来那条能用的连接已经被关了**；下一次工具调用于是走了
「自动启动」，对着一个空模型回答 `diff` / `verify` —— 看起来像「模型里什么都没有」。
实测：`attach(59999)` 失败后，后续调用连的是新起的空实例——`ansa_diff` 答
`no snapshot named 's1'`、`ansa_verify` 数出 `GRID 0`；修复后同一步骤里
`ansavars['mark']` 仍读回 `7`，会话没被动过。

改法：先连后换，失败就什么都不改；失败提示也分两种——还有会话在就明说
「端口 N 的会话没动」，真的没有才提示下一次调用会自动起一个空实例。

### 修：工具调用悄悄自动启动 ANSA，结果像是「你的模型是空的」

`ensure()` 在没有连接时会自己起一个实例（这是设计），但返回里没有任何提示。
只要上一轮 ANSA 崩了、或 `attach` 失败，`ansa_verify` / `ansa_diff` 就会对着
一个刚建的空库作答，且完全看不出区别。现在这类调用的结果头部带一行
`> ANSA was not connected; this call started a fresh <mode> instance on port N -
the model is EMPTY`，只提示一次（后续调用已经连着，不再重复）。

顺带修了个证据质量问题：`run()` 原来在 `ensure()` **之前**数实体，自动启动那一次
必然数不到客户端，于是每个变更都写「census failed」。现在先确保连接再 census，
自动启动后的第一次变更也能给出真实 delta。

### 修：`ansa_get_entity_values` 查不到 id 抛 traceback；改完又返回空

两个问题叠在一起：

1. 缺 id 时脚本 `raise ValueError`，一个只读查询被渲染成一整段 traceback。
   现在返回 `{"found": false, "note": ...}`，并提示「类型要用 deck 卡名（GRID 不是 NODE）」。
2. 改成 `if/else` 之后返回**空结果**——执行模板只把**最后一个顶层表达式**当返回值，
   脚本以 `if` 结尾就什么也不返回，界面上表现为 `ok` 加一片空白。改成先攒 `out`
   再以 `out` 收尾。`tests/test_fmt.py` 断言这条脚本必须以表达式结尾。

### 改：`ansa_mesh` 没划出单元也算成功

`CreateFreeMesh` / `CreateBestMesh` / `CreateMapMesh` 什么都没找到时同样返回 0，
`BatchGenerator` 对着没有几何的属性也会「成功」。现在元素数没变就加一行
`> no elements were created - the selection may have no geometry, or it was
already meshed`；普查失败则改说「是否划出来未知」。

### 文档：`NODE` 改成 `GRID`

`ansa_list_entities` / `ansa_get_entity_values` 的 docstring 示例用的 `NODE`，
而 Nastran deck 里节点是 `GRID`。`CollectEntities('NODE')` 返回 0，读起来像
「模型里没有节点」。两处都改成 `GRID` 并注明原因。

### 记：`split_instances` 的自造 STEP fixture 喂给 ANSA 会崩，别拿它做导入实测

本轮验证 `ansa_open` 时把 `test_split_instances.build_step()` 的输出直接导进 ANSA：
**24.1.2 与 25.0.0 都在翻译进度 ~25 % 处访问违例退出**
（`ANSA stopped working due to an unhandled error(-1073741819)`，装目录下留 `.dmp`）。
12-07 那条「自造 60 mm 立方体 × 2 位置，ANSA 24.1.2 导入 2 PSHELL / 12 面」的结果
用**当前**这份 fixture 复现不出来，所以测试文件顶部的「valid enough for ANSA to import」
已经不成立，改成了明确警告。离线用例只把文件当文本读，不受影响；要做导入实测得用真 CAD。
顺带：这个崩溃正好验证了本轮「ANSA 崩了要说崩了」那条——旧输出只会说
`ANSA is not reachable`，现在会报 pid 已消失 + 日志路径。

### 修：`ANSA_HOME` 不设/设错就起不来，尽管机器上装着两套 ANSA

服务端的兜底是写死的 `C:\Program Files\BETA_CAE_Systems\ansa_v23.0.0`。本机装在
`F:\BETA_CAE_Systems\ansa_v25.0.0` 与 `F:\Program Files (x86)\...\ansa_v24.1.2`，
于是**不设 `ANSA_HOME` 必然失败**：`ansa_launch` 报 `ansa64.bat not found`，
`ansa_doctor` 报 `no_ansa` 并退出 2 —— 而 `mcp.json` 里那一条明明是对的。

改法：`resolve_ansa_home()`（`_has_bat` 认 `ansa64.bat`）——
环境变量**只有真的含 `ansa64.bat` 时才胜出**，否则走 `ansa_doctor.collect_installations()`
取最新可用安装；发现过程异常只退到兜底值，不让服务端起不来。启动时 `cwd` 跟着
`ansa_bat` 的父目录走，不再读模块级的常量。实测：不设环境变量，`ansa_launch(batch)`
2.1 s 起来，`ansa_status` 报 25.0.0。

`ansa_doctor` 同步两处：新增**各盘扫描**（`C:`–`Z:` 上 `BETA_CAE_Systems\ansa*`、
`Program Files*\BETA_CAE_Systems\ansa*`，盘不存在就先跳过，不递归）；把 `mcp.json`
里 `ansa` 条目的 `ANSA_HOME` 作为候选安装纳入（`extra_folders`），`pick_home` 才认得出
它。实测同一台机器：修复前 `installs found: 0 / status no_ansa / exit 2`，修复后
`2`（25.0.0 / 24.1.2，来源 `disk scan`）、`status ok`、`exit 0`、推荐值就是配置里的 24.1.2。

### 修：`ansa_export` / `ansa_save` 不看产物，写没写出来都报 ok

`base.OutputAbaqus(目录)` 返回 0、一个字节都没写，工具却回 `ok`（旧输出：
`"return": 0` 加一句 `transport=ok`）。交付物的定义是文件，不是「没有抛异常」。

改法：生成脚本里在 ANSA 侧 `getsize`，0 字节 `raise MCP_PRECONDITION: ...`，
走「脚本拒绝输入、模型没动」这条干净失败路径；成功时回报 `bytes`。`SaveAs` 同理
（它返回 0 但确实写成功，所以判据只能是字节数，不能是返回码）。实测：正常导出
`bytes: 262`；把目录当文件名时回
`MCP_PRECONDITION: OutputAbaqus wrote nothing to E:/... (return=0)`。

### 修：`ansa_shutdown` 从来没优雅退出过，每次都 `taskkill /F`

退出脚本是裸 `client.execute`，而 `session` 只在 `_build_script()` 的前导里注入，
于是每次都是 `NameError: name 'session' is not defined`，被 `except` 吞掉，
`exited_gracefully` 恒为 `false`，一律强杀 —— 强杀是会丢未保存模型的。

改法：脚本自己 `from ansa import session as _s`，超时给到 15 s。实测
`{"exited_gracefully": true, "shutdown": true}`，`tasklist` 无残留。

### 修：`ansa_open` 的 `merge=true` 在 CAD / `.ansa` 上其实是整库替换

`base.Open()` 没有 `model_action`，打开即替换整个数据库；工具文档却写「merge=True
追加」，而 `confirm` 只在 `merge=false` 时要求。也就是说**默认参数就是那条会毁模型的**
（实测：当前 8 个 GRID，`open(_t_a.ansa, merge=true)` 之后剩 4 个）。

改法：`base.Open` 路径加守卫——在 ANSA 里先数实体，模型非空且没给 `confirm=true` 就
`raise MCP_PRECONDITION:` 拒绝，输出里 `mode` 明确写 `replaced`。求解器 deck 仍按
`model_action=merge_model/overwrite_model` 走，`merge` 对它们才有意义。文档同步
（README 工具表、函数 docstring）。实测：无 `confirm` 被拒且模型不变（GRID 仍 4），
带 `confirm` 才替换。

### 改：空模型的 `ansa_verify` 报 `empty`，不再报 `pass`

0 个单元时 `props` / `mats` / `rbe` / `free` / `quality` 全是 `pass`。「什么也没找到」
和「什么也没问题」输出一样，而导入静默失败正是最常见的一种事故。现在以
`SHELL+SOLID+CBAR > 0` 判定，为空时这几项返回 `empty` 并附 `model_empty` 说明；
真的发现缺陷仍是 `warn` / `fail`。实测：空模型 5 项全 `empty`；建 1 个 CQUAD4 后
`props/mats/rbe` 回到 `pass`。

### 改：ANSA 崩了要说崩了

连接断掉时统一回「ANSA is not reachable…」，读起来像网络抖动，把真正的原因
（进程没了）和日志路径藏了。现在 `ensure(allow_launch=False)` 先查记录里的 `ansa_pid`，
已消失就报 `ANSA pid N is gone - the process exited or crashed after the script was
sent...; ANSA log: <路径>`，并提示结果可能是半应用。这条是本次实测撞出来的：
25.0.0 导入测试用的合成 STEP 时访问违例（`-1073741819`）直接崩了。

## 2026-12-07

### 修：`split_step.py` 多实例只导出一份，镜像侧几何整块丢失

多实例件的几何在源 STEP 里只有**一个** BREP 表示，装配位置由 N 条
`CONTEXT_DEPENDENT_SHAPE_REPRESENTATION` 给出。`instance_transforms()` 每个 rep
只记第一个到达的变换，导出时也只写这一份，于是其余位置**没有任何几何**，而且
不报错。class5 上：16 条双实例焊道各只出 1 份几何（`JA10-34-8P8.stp` 里
`MANIFOLD_SOLID_BREP` = 1，而 CSV 写着 装配实例=2），31 个紧固件实例只剩 5 个文件。

修法：新增 `instance_placements()`（按每条装配路径累计变换，路径数有上限 64 防环），
导出时对第 2..N 个位置用 `clone_geometry()` 复制一份几何（新 id、内部引用重写、
外部引用保持指向共享上下文），复制后的 BREP 表示追加进产品的
`SHAPE_REPRESENTATION` items —— importer 只认这个列表，一项就是一个 body。
每份各自 `bake_ids()`。CSV 新增 **导出实例** 列；装配实例与导出实例不一致时打 `!!`。

实测（自造 60 mm 立方体 × 2 位置，ANSA 24.1.2 导入）：修复前 1 PSHELL / 6 面；
修复后 2 PSHELL / 12 面，`base.BoundBox` = `[0,0,0, 160,60,60]`，6 个面的 min_x > 50。
单实例件仍为 1 份、1 PSHELL。

**真实模型的第二次修复：副本还需要一条 SRR 桥接。** 拿 class5（51 MB / 45 产品 /
177 实体 / 79 实例）重拆，`JA10-34-8P8.stp` 文件里确实有 2 个
`MANIFOLD_SOLID_BREP`，ANSA 却只建 1 个 body / 6 面 —— CATIA 风格的文件里，
product 表示的 `items` 前面还有 `AXIS2_PLACEMENT` 之类的项，光把副本 BREP 表示
挂进 `items` 不够。逐项实验（只加 SRR / 只改 context / 两者都加）：

| 变体 | ANSA 结果 |
|---|---|
| 只把副本挂进 `items` | 1 PSHELL / 6 面（静默丢） |
| 只把副本 context 改成原 context | 1 PSHELL / 6 面 |
| 补一条 `SHAPE_REPRESENTATION_RELATIONSHIP(shell, 副本)` | **2 PSHELL / 12 面** |

所以复制时同时克隆原 SRR（名称/描述照抄，两端换成 shell 与副本）。自造的
fixture 原本 `items` 里只有 BREP 表示，恰好绕过了这个条件，给了假绿灯；fixture
已改成 `(#56,#16)`（placement 在前），并加了
`test_copied_rep_has_relationship` 断言「每个 BREP 表示都有对应 SRR」。

class5 全量重拆（176 件，34.5 s）：装配实例总数 **227**（修复前口径 176），
29 个多实例件（25×2、2×4、1×10、1×12）全部与「导出实例」列一致。ANSA 实测三条路径：

| 文件 | 实例 | ANSA 结果 |
|---|---|---|
| `03_weld_seam/JA10-34-8P8.stp` | 2 | 2 PSHELL / 12 面 / bbox x 232→280 |
| `03_weld_seam/JA10-34-8Z1__s01.stp`（拆分件） | 2 | 2 PSHELL / 8 面 |
| `02_fastener/HXM113-0800.stp` | 12 | 12 PSHELL |

### 修：`seam_final.py` 不认 `PARAMS["nas"]`，文档说的「writes the deck」不存在

`run()` 只写 `probe_xml` / `out_json`，每个用例都得手工补 `base.OutputNastran`。
现在加 `nas` 分支：导出后读回文件，数 `RBE2` / `GRID` 卡；deck 里的 RBE2 少于模型里
的双节点 RBE2 就抛 `MCP_VERIFY_FAILED:`，空文件同样抛错，GRID 不一致只打印。
不传 `nas` 则不导出（保持 report-only）。

### 修：`parallel_batch.py` 无 `--reset`，续跑状态删不干净

续跑读**两处**：`_progress.jsonl`（合并）和 `_driver/wN.jsonl`（每 worker）。
只删合并文件没用 —— 每个 worker 的日志仍标着「这件做完了」，于是打印
`already recorded N, todo 0` 空跑。2026-12-06 为此白等两次。

新增 `--reset`：在计算 prior **之前**清掉两处状态（`slices/` 与 `supervise.log` 保留，
那是上一次运行的证据）。`nothing to do` 的提示也改成直接告诉操作者加 `--reset`。

### 新增：模块名遮蔽的静态自检（F823 类）

2026-12-05 的 `mesh = gate.get("mesh")` 把模块盖成局部变量，22 个件在 0.7–5 秒内
「干净地」全挂，看起来像几何问题。pyflakes 抓不到（它不知道哪些名字是模块），
pylint 的 W0621 要拉一整套 lint。

`tools/check_shadowing.py`：纯 AST、无依赖。规则只有一条 —— **函数内某名字
既被赋值、又在首次赋值之前被读取，且该名字是模块级导入名或 ANSA 注入模块**，
就是 UnboundLocalError。先赋值后读取不报（那是合法写法），参数、`global` /
`nonlocal` 也不报。CI 里新增一步跑它，`tests/test_shadowing_check.py` 同时验证
它能抓到真 bug、且全库 0 命中。

### 新增测试

- `skills/ansa-midsurface-mesh/tests/test_split_instances.py`（20 项）：自造双位置
  STEP，断言输出文件里 2 个 body、第二份坐标 +100、`SHAPE_REPRESENTATION` 列出两个
  BREP、单实例仍 1 份
- `skills/ansa-midsurface-mesh/tests/test_parallel_batch_reset.py`（15 项）
- `skills/ansa-seam-weld/tests/test_seam_final_export.py`（19 项）
- `tests/test_shadowing_check.py`（13 项）

## 2026-12-06

### 修：`process_part.py` 局部变量 `mesh` 遮蔽模块名，网格阶段必挂

`run()` 在导出校验段里写了 `mesh = gate.get("mesh") or {}`，而同一函数的
网格段用的是模块 `mesh`（`mesh.ReadMeshParams` / `mesh.Mesh`）。Python 因此把
`mesh` 判成整个函数的局部变量，走到网格段时抛
`UnboundLocalError: cannot access local variable 'mesh'`。

对小车的副车架 STEP（class5，45 产品 / 177 实体）跑 22 个钣金件，**22/22 全挂在同一行**，
每次 0.7–5 秒就返回，看起来像是「模型不可网格化」。改名成 `gate_mesh` 后同一批件
21/22 一次通过（剩下 1 件是 2 条 1.248 mm 的翻边短边撞上门禁，放宽到 1.0 mm 后通过）。

### 实测：装配 STEP 的分类口径在这类副车架上成立

同一份 51 MB / 45 `/ 177 / 79` 的装配 STEP，拆分得 176 个单件：钣金 22、焊缝 143、
紧固件 5（M6/M8/M10/M15 焊接螺母 + 1 个块状件，共 31 个实例）、橡胶 6（12–14 个实例）。
`welding` 体经渲染确认是**六边形截面焊缝条**（截面 3.99–4.0 mm 占 140/145），
不是结构管，也不是螺母——按 `weld_seam` 归类是对的。

焊道 145 条中心线 → 136 条接上两块板并实现为 RBE2（2 257 个），9 条在整个模型里
只有一块板（对偶件不在本模型），按 `seam_final` 删除未用连接。装配 deck：
65 427 节点 / 63 327 壳（60 160 quad + 3 167 tria）/ 2 257 RBE2 / 1 个 MAT1 / 0 自由节点。

## 2026-12-05

### 新增：连接侧车 `connections.csv`，把 deck 单元接回连接

三种连接在交付的 `.nas` 里**都不带 connector 信息**：焊点 CHEXA 只按 PID 分层数、
RBE3/RBE2 连 PID 都没有；胶粘同理；deck 里没有 SET、没有逐连接注释、Nastran 也没有
元素名字段。连接实体（ANSA 侧）本来带着 id、类型、位置、直径、user_attribute、连通 pid，
但那一份 `OutputConnections` XML 只留在运行目录里。

**唯一可用的窗口是分组迁移那一次**，实测确认（24.1.2，全量焊点模型）：

- 模型里的元素 id 与导出 deck 的 EID **逐位相同**：`SOLID 6 620 / RBE3 44 352 / RBE2 253`，
  两个集合差集都是 0，min/max 一致。所以侧车可以直接写内部 id。
- 迁移之后链路彻底断掉：`GetFirstFeRep(connection)` 返回 **None**，并且没有任何 part 的 id
  还等于连接 id（`CNCTN_PSW` 容器在元素搬进 `SPOT_WELD_<n>T` 后就没了）。
  连接在模型内也不知道自己连着哪些单元了。

实现：

- `spot_build.py` / `adh_build.py` 在迁移循环里顺手记下每个连接的 EID，写
  `<deck>.connections.csv`：连接 id、类型、来源 CATPart、CAD body 名、板件（件号）、
  坐标、分组、层数/直径、表示、砖/RBE3/RBE2 数量与 EID。EID 用 `a-b;c` 区间串，
  4.4 万个 RBE3 才写得下。
- 胶粘在**强制厚度第二遍之后**采集——`EraseConnectionFeRep` + 重转会换 EID，早采就是错的。
- `spot_verify.py` / `adh_verify.py` 加 `--map`：deck 里有表里没有的单元（孤儿）、
  表里有 deck 丢了（过期）、一个 id 被两个连接认领，都阻断。
- 焊点侧车同时带上 audit 里的 body 名与**件号**（原来报告里只有 `pid:4` 这种会话内数字）。

实测（两个子集真跑 ANSA，不是推演）：焊点 20 点 37 砖 / 216 RBE3 / 3 RBE2，
胶粘 20 件 338 砖 / 1 138 RBE3 / 14 RBE2，两侧逐位对平，`map_matches_deck` 通过。

缝焊：采集代码已加（`seam_build.conn_map`），但 `SeamLine_Type` 是否同样满足
「容器 part id == 连接 id」**未实测**，且缝焊没有门禁脚本、没有 deck 导出环节，
所以没接对账。规则不成立时会打印 `!!` 并把 `conn_map.with_fe` 留成 0——失败得很大声。

### 修正：门禁把 CPENTA 当实心单元（此前 36% 的单元在门禁视野之外）

`adh_verify.py` 原来只认 `CHEXA` / `CTETRA`。553 件胶粘 deck 里有 **2 313 个 CPENTA**
（占 6 481 个实心单元的 35.7%）根本没进门禁，畸形、厚度、塌陷都没查。

- 起因是我把 `CHEXA 4 168` 与报告的 `6 481` 对不上，误判成「导出静默丢砖」。
  实际是 ANSA 把两个面重合的砖写成 6 节点楔形：`4 168 + 2 313 = 6 481`，一块没丢。
- 现在 `CPENTA` 计入 `solids_total`，畸形判据按节点数（8 / 6 / 4）。
- 楔形**不是**缺陷（体积中位 24.8 mm³），但跨面节点对距离在合拢棱上恒为 0，
  所以厚度不再用于楔形；改用四面体求和的**体积**判断退化。
- **行为变化**：零体积实心单元现在**阻断**（原来只报不拦），塌陷成 0 厚的砖因此会让门禁失败。
- 全量胶粘 deck 复核：`solids_total 6 481`、零体积 0、自由节点 0、材料闭环，门禁 ok。


### 修改：塌陷胶砖强制 0.3 mm，并把这件事强制汇报

第一版胶厚严格按 shell gap，结果 392 个连接里有 **146 个**至少一块砖厚度 <0.01 mm
（共 676 块砖）——两中面重合的地方 gap 就是 0，砖退化。

- 新增第二遍：只对这批 `EraseConnectionFeRep`，再 `SpecifyGap=0.3` + `ForceGap=true`
  重转；其余连接不动，仍按各自 shell gap。
- 为什么必须两遍：`SpecifyGap` 是 **session 级**的 pattern 默认值，设了就影响之后所有
  realization，没法在同一次调用里"只强制薄的"。
- 汇报是硬要求：日志打印 `!! N of M bonds realised with a collapsed brick...`，
  `report["collapsed"]` 带 `collapsed_before` / `collapsed_conn_ids` / `realized` /
  `collapsed_after` / `thickness_after`。重转后仍塌陷的进 `still_collapsed_ids`。
- 本次实测：146/146 重转成功，重转后 **0 块塌陷**，这批砖厚 min 0.162 / 中位 0.69 / max 2.18；
  全 deck `CHEXA 6 481`、`RBE3 19 011`、`RBE2 219`，自由节点 0，材料闭环，门禁 ok。
- 参数：`force_collapsed`（默认 true）、`force_gap`（默认 0.3）、`collapse_threshold`（默认 0.01）。
- 测试增加 4 项（塌陷判定、未测量的不强制、阈值生效、砖厚取跨面对），共 17 项。

### 新增：`ansa-adhesive-connection` 技能（胶粘 ACM，胶厚按 shell gap）

胶接此前一直是「接口同源但没验证」。这一版做成可跑的技能，并在 553 件模型上跑通。
先做的是**只读勘察**，因为能不能分「结构胶 / 玻璃胶 / 隔震胶」直接决定技能形态：

- **库里没有任何类型标注**：CATPart 名称只有「胶接连接参考源_xxx」，body 名是 `SHELL52` /
  `MSBR1` 这类序号，二进制里也没有中文类型词。所以胶型只能**实测**，且只能分出三类：
  `FOAM`（按名称，42 个，宽 56 mm、面积 2.4 万 mm²）、窄长条（≤15 mm 宽）403 个、其余胶块 448 个。
- **玻璃胶无法识别**：要按「贴着玻璃件」判，可 5 个玻璃件在本模型里是非钣金、没建网格。
  这类胶条落进「胶块」组并如实说明，不硬造一个玻璃胶组。

**实现上的四个硬约束，全部实测**：

- `AdhesiveFace_Type` **只接两块板**：三串连通性进去，XML 里只有两个 pid，第三个被静默丢掉。
  所以板对在离线阶段选好（`adh_audit.py`，优先选**跨在胶体两侧**的一对，而不是最近的一对）。
- `AutoSetConnectivityInConnections` **不支持胶面**：它只挂上胶体自己的 pid。
  必须自己写连通性；用 part 实体生成的字符串虽然是 `-6`（无 module id 的哨兵），
  管理器仍能解析成正确的 pid。
- 表示名是 **`AdhesiveFace_RBE3_HEXA_RBE3`（下划线）**，不是焊点那套 `RBE3-HEXA-RBE3`（连字符）；
  且和焊点一样，`RealizeConnections` 里的名字被忽略，真正开关是
  `SetDefault(("AdhesiveFace_Type", rep))`。
- 胶厚按 shell gap：`SpecifyGap` 留空、`ForceGap` false，砖高就是两中面的距离——
  实测中位 **0.56 mm**（p90 2.69），但有 **676 块塌陷成零厚**（两中面重合处），逐条计数上报。

**实测（553 件模型，381 个 deck）**：893 颗胶体 → 403 颗能接上两块板（结构胶 273 / 胶块 127 /
隔震胶 3），402 个连接、392 个挂满两板，出 ACM 359 个 → `CHEXA 4 969`、`RBE3 15 739`、
RBE2 兜底 217；`ADH_STRUCT / ADH_PATCH / ADH_FOAM` 各一个 PSOLID + 一个 part，
胶材料 E 2000 / ν 0.4 / ρ 1.2e-9 补写进 deck，自由节点 0、材料闭环。
另外 82 颗只有单侧板、408 颗 9–34 mm 内没有任何网格节点——它们的配对件不在 540 件集里，不是建错。

**为什么不用胶带中心线**：胶体是 5–7 面开口带，`CreateCurvesAtTubesCenterLine` 返回**空 dict**；
`CurvesFromEntities` 给的是逐面碎片（526 mm 长的胶带上最长曲线只有 194 mm），拼「两条长边」会得到错中线。
所以改用面表示，语义也更贴：胶带本身就是结合面。

**测试**：`skills/ansa-adhesive-connection/tests/` 两个离线套件 14 项（审计配对与胶型 9、deck 门禁与砖厚 5）。

### 新增：`ansa-spot-weld` 技能（焊点 ACM，层数实测）与 BIW 553 件全量实测

点焊是 BIW 里数量最大的一类连接（本模型 5 792 个），此前只有缝焊技能，点焊一直是
「接口同源但没验证」的状态。这一版把它做成可跑的技能，并在真实模型上跑通。

**层数不能从焊球读出来。** 连接参考库里每颗焊点就是一个 8×8×8 mm 立方熔核
（4 个面、最近球心间距 15.1 mm），3T 焊点**不是**三个叠起来的 body，"小球"只是屏
幕上的样子。所以层数是**板子的属性**，只有两个来源：离线球半径（会多算）和 ANSA
自己的投影（权威）。技能走后者：`find_exactly` 从 5 降到 2 逐级试，第一个能满足的
n 就是该点的层数；降序让「球多算成 4T、实际 3T」自动收敛到 3。

**实测（8 件样本，205 931 壳）**：球半径 r=6 报 99×2T / 115×3T / 11×4T，ANSA 实测
99×2T / 117×3T / 7×4T——球多算 4 个 4T，从不多算成 3T。223 个点里 209 个出 ACM
（+2 152 RBE3、+329 CHEXA），14 个 ACM 建不出的用 RBE2 兜底，自由节点 0。
`CHEXA = 99×1 + 106×2 + 7×3 = 329`，**每个板间隙一块砖**，2T 一块、3T 两块、4T 三块。

**全量（381 个 deck，1 591 934 壳，215 s）**：4 734 个点在模型里，层数 2T 2 621 /
3T 1 812 / 4T 279 / 5T 9；4 721 个挂上并出 FE（ACM 4 375 + RBE2 346），CHEXA 6 451、
RBE3 43 304、自由节点 0、`PSOLID`→`MAT1` 全闭环。1 068 个点没有板可挂——它们的
配对件不在 540 件目标集里，不是失败。

**四个负结果，都实测过**：

- `RealizeConnections(conns, {"SpotweldPoint_Type": X})` 对点焊**忽略** X：
  传 `ZZZ_NONSENSE` 与 `RBE3-HEXA-RBE3` 得到完全相同的 209 个成功、2 152 RBE3、
  329 CHEXA。真正生效的是 `connections.SetDefault(("SpotweldPoint_Type", X))`，
  session 级、会粘住。这是本技能最容易踩空的一处。
- `SOLID-NUGGET` 与 `RBE3-HEXA-RBE3` 在本版本是**同一套实现**，元素数逐位相同；
  `NumberOfHexas` / `NumOfSupportLayers` / HAZ 分区在默认值下不改变任何结果。
- `find_exactly=0` **不是**「不限」：225 个点，0 个挂上，每个组都空。
- `Height=1.0` + `SpecifyHeight=true` 没救回被拒的 14 个点，拒绝是几何性的，不是
  厚度退化。

**导出仍会丢焊点材料**：`PSOLID 9/10/11` 指向 deck 里不存在的 `MAT1`（与实体焊缝
同一个坑）。`patch_weld_materials()` 用模型里材料实体的真实 E/NU/RHO 补写，全量
补了 29 个 MID（382–410）。另：`OutputNastran(path)` 只收文件名，传 `(deck, path)`
会 `TypeError: argument 1 must be str, not int`。

**分流与目录**：`spot_extract.py` 按「一个 CAD body 一个 PSHELL 组」扫库（`ANSAPART`
会把整个 CATPart 收成一个，查 part 拿不到 body），6 943 个连接体分成点 5 792 / 条
768（焊缝 268、胶粘 883）/ 未知 383。本次把 553 件按 钣金 389 / 紧固件 133 /
其他非钣金 18 / 焊点 / 焊缝 / 胶粘 硬链接到不同目录，钣金网格沿用 11 月那批 381 个
5 mm deck（Skin 失败的 11 件按约定不再上 casting）。

**测试**：`skills/ansa-spot-weld/tests/` 三个离线套件 20 项（审计 5、deck 门禁 6、
降级挂接 9），不启动 ANSA。CI 的离线 job 一并跑。

### 新增：焊点按层数分 PSOLID 与 part

原来所有焊点共用一个 `PSOLID`、各自散落在 `CNCTN_PSW` 容器里，deck 里看不出哪块砖是 2T、
哪块是 4T。现在每个层数一套：

- `SPOT_WELD_2T` / `_3T` / `_4T` / `_5T`，各建一个 `PSOLID`（都指 steel）和一个 `ANSAPART`；
- 迁移是**按连接号精确对位**，不靠距离猜：ANSA 给每个焊点一个 `CNCTN_PSW` 容器，
  **part id 就等于 connection id**（实测 solid part 100000 ↔ conn 100000），
  用 `GetEntityPart(element)` 逐元素反查，`AddToModelContainer(part, ents)` 搬进去；
- 每个点搬完校验砖数是否等于 `层数-1`，不一致的逐条列出（本次全量 mismatch = 0）；
- 原先 realize 自建的那个 `PSOLID` 变空后删掉，否则 deck 里会留一个没有单元的属性。

全量：2T 2 621 点/2 542 砖、3T 1 812/3 404、4T 279/666、5T 9/8，砖数合计 6 620 与 deck 逐位一致；
RBE3 43 352 全部随点入组。`brick_count_mismatch_total = 0`，`spots_without_fe = 253`
（正是降 RBE2 的那批）。测试 20 项（新增分组 4 项）。

两条坑：`CollectEntities(deck, None, "CNCTN_PSW")` 返回 0，`GetEntity(deck,"CNCTN_PSW",id)`
返回 None，只能靠 `GetEntityPart` 反查；`SetEntityCardValues(solid, {"PID": id})` **返回 0 是成功**，
必须回读 `PID` 确认。

### 修改：RBE2 兜底焊点也按层数进 part

上一版只把出 CHEXA 的焊点归组，253 个降 RBE2 的点留在 `CNCTN_PSW` 里，`spots_without_fe`
报 253 —— 看起来像"没建出来"，其实它们有 FE，只是表示不同。现在按层数一并入组：

- 分组时同时收 `SOLID` / `RBE3` / `RBE2`（仍然靠 `GetEntityPart` 反查连接号）；
- 标了 `rep_used == "RBE2"` 的点不计入砖数校验，单列 `rbe2_spots` / `rbe2` 计数；
- 结果：`spots_without_fe = 0`，253 个兜底点分布为 2T 79 / 3T 110 / 4T 57 / 5T 7。

全量四个组：2T 2 621（2 542 ACM / 79 RBE2）、3T 1 812（1 702/110）、4T 279（222/57）、
5T 9（2/7）；砖仍 6 620、RBE3 44 352、RBE2 253，`brick_count_mismatch_total = 0`。
测试 21 项（新增兜底入组 1 项）。

### 修改：焊点六面体属性统一指到 steel

焊点 `CHEXA` 的 `PSOLID` 之前靠 ANSA 在 realize 时自建材料，导出又把材料丢掉（`PSOLID`
指向不存在的 MID）；补写时取的是模型里碰巧存在的材料值。现在：

- `weld_material` 参数（默认 `{"name":"steel","E":210000,"NU":0.3,"RHO":7.85e-9}`）；
  realize 后把本次新建的每个焊点 `PSOLID` 指到名为 `steel` 的 MAT1（没有就建一个），
  `_assign_material()` 依次试 `MID` / `Material` / `MAT` 并回读确认；
- 导出后 `patch_weld_materials()` 用**钢的数值**补写缺失的 MAT1，不再沿用模型值，
  已存在的 MID 一个字节都不动；数值按 Nastran 8 列紧凑写法（`7.85-9`），与 ANSA 自身一致。

实测（全量）：`PSOLID 440 -> MID 383 -> MAT1 383 = 210000 / 0.3 / 7.85-9`，
门禁 `psolid_material_closure` 通过。另一个负结果：`CreateEntity(deck,"MAT1")` 能建、
能读写，但**只要没有属性引用它就不会被导出**（探针：建出 id 3，deck 仍只有 MAT1 1..2），
所以模型侧修好不等于 deck 就对了，两处都要做。

测试 16 项（新增钢材料 4 项）。

### 修改：焊点默认直径 8 mm -> 6 mm

CAD 连接库里每颗焊点是 8×8×8 mm 的**建模块**，不是设计熔核直径。原来直接把几何尺寸写到
卡片 `D` 上，等于把每条焊缝做宽 33%。现在 `diameters.default` 默认 **6 mm** 并对所有焊点生效，
几何尺寸要写得用 `use_measured_diameter: True` 显式打开；每个点实际写入的值记在报告里
（`dia_used` / `dia_source`）。

同一批焊点只改 `D` 的全量对比：

| `D` | ACM | RBE2 兜底 | CHEXA | RBE3 | 自由节点 |
|---|---|---|---|---|---|
| 8 mm | 4 375 | 346 | 6 451 | 43 304 | 0 |
| **6 mm** | **4 468** | **253** | **6 620** | **44 352** | **0** |

小熔核装得下更多接头，93 个原本降 RBE2 的点改成了 ACM；直径一致后 `PSOLID` 从 29 个并成 1 个。
`CHEXA` 仍等于 Σ(层数-1)，6 620 与 deck 逐位一致。

### 新增：`HANDOFF.md` 交接说明

- 上下文变长后要换会话继续开发，散落在对话里的决定会丢。新增 `HANDOFF.md`：
  先读哪三个文件、五分钟自检命令、目录职责、9 条硬约定、未验证项、待办、踩过的坑、新功能流程。
- README / README.en 加指针；本地 `.workbuddy/memory/MEMORY.md` 另存一份压缩版（不入库）。

### 兼容 mcp 2.x，补 issue 模板

- **mcp 2.x**：2.x 把 `FastMCP` 改名 `MCPServer`（路径 `mcp.server.mcpserver`），
  旧代码 `from mcp.server.fastmcp import FastMCP` 直接 ModuleNotFoundError。
  现在服务端先试 1.x、失败再试 2.x，`@tool()` / `run()` / `instructions=` 三种写法两版一致；
  `requirements.txt` 与 `pyproject.toml` 去掉 `<2` 上限。
  CI 矩阵增加 `Python 3.11 + mcp>=2` 一档，1.x 三档保持。
  doctor 不再显示 `fastmcp ok/missing`，改为 `server API 1.x FastMCP / 2.x MCPServer`。
- `.github/ISSUE_TEMPLATE/`：`bug_report.yml`（要求 doctor 输出与脱敏确认）、
  `install_help.yml`（安装问题必须贴 doctor --json 与配置条目）、`config.yml`（关闭空白 issue）。
- 说明：Discussions 需要仓库管理员在网页 Settings 打开，API 无法代做。

### 新增：安装诊断、可安装包、离线 CI、英文 README

对外部用户而言，最贵的一步从来不是功能，是"装不上"。这一版补齐这一层：

- `ansa_doctor.py`（新）：按 `ANSA_HOME` → 注册表 `BETA_CAE_Systems` → `PATH` → 常见安装目录
  找 `ansa64.bat`，列出本机所有版本（可用在前，缺 bat 的标 BAD），再校验 `mcp.json` 里的
  `ansa` 条目（命令、脚本路径、`ANSA_HOME`），最后打印可直接粘贴的配置片段。
  退出码 0/1/2 = 可用 / 配置要改 / 没找到。只读，不改配置。
  本机实测：识别 24.1.2 与 23.0.0 两套安装，当前配置判为 coherent。
- `pyproject.toml`（新）：`pip install .` 或 `uvx --from git+…` 可装，控制台脚本
  `ansa-mcp` / `ansa-mcp-doctor`。包安装不带 6 MB 的 API 索引，用 `ANSA_API_INDEX` 指回仓库。
- `.github/workflows/offline-tests.yml`（新）：Python 3.10/3.11/3.13 跑
  ledger 47 / checks 25 / baseline 7 / doctor 16 / MCP 契约 / 技能 49 项，不启动 ANSA。
- `README.en.md`（新）：英文版（What it does / Architecture / 22 tools / 4 skills /
  Install 3 steps / Evidence / Known limits），中文 README 顶部加语言切换。
- `tests/README.md`：补 doctor 与技能套件，注明 CI 只跑离线部分。

### 新增：导出自证、材料回读、失败件不丢

三件事都是同一个洞：`measure()` 读的是 ANSA 内存里的模型，求解器读的是导出的
`.nas`，两者可以不一致，而在此之前没有任何一步验证导出物。

- `scripts/nas_checks.py`（新）：纯标准库解析 deck（小字段/大字段/逗号自由字段），
  检查壳单元、PSHELL/GRID 引用、MID→MAT1 闭环且只认一个材料、T 为正、零面积、
  折皱四边形、边长上下限、连通块数、未引用节点；返回 failures/notes/mesh 三份事实。
  可单独跑：`python scripts/nas_checks.py a.nas --min-edge 2.5 --max-edge 7.5`。
- `scripts/material_binding.py`（新）：按件号把 E/NU/RHO 写进 PSHELL 已指向的 MAT1，
  清掉会压过 NU 的 G，写完在 ANSA 里回读；PSHELL 引用 0 个或多个 MAT1 时直接拒；
  材料表里没有该件号就拒跑，不回退 CATPart 导入占位值（B004 实测 NU 0.30 vs 0.29 就是这个坑）。
- `scripts/delivery_io.py`（新）：所有写出先落 `A001.__stage_<run>.ansa/.nas`，
  门禁通过才 `os.replace` 到正式路径；失败产物移入 `<out>/_failed/` 并带唯一后缀，
  已存在的交付文件一个字节都不动。空文件拒绝发布。
- `process_part.py`：接上三者。门禁不过 → `status = verify_failed`，`log["export_gate"]`
  记录原因与实测指标；材料/导出异常同样走保留路径，不再留下半成品。
- `process_folder.py` / `parallel_batch.py`：把 `min_edge_mm` / `max_edge_mm` /
  `max_components` / `expected_components` / `strict_unused_nodes` /
  `materials` / `material_map` / `require_materials` 透传到 worker；
  `verify_failed` 进 PUBLISHED（续跑跳过）与 `redo_failed`（改参数后可重跑）。
- `make_summary.py`：对每个交付件重跑一次 deck 回读（`--min-edge` / `--max-edge` /
  `--max-components` / `--strict-unused-nodes` / `--materials`），CSV 增加
  `边长范围` / `材料` 两列，另出 `_summary_gate.json` 审计记录。
- 测试：`skills/ansa-midsurface-mesh/tests/` 四套离线用例共 49 项（nas_checks 15、
  material_binding 17、delivery_io 11、process_part 胶水 6），不启动 ANSA、不占 license。

### 结构：取消 `MCPandSKILL/` 包装层，内容回到仓库根

- 11-26 那次 `git mv` 把服务端和四个 skill 收进 `MCPandSKILL/`，本意是「单仓即分发包」。
  副作用是 GitHub 只在根 / `.github/` / `docs/` 找 README，仓库首页因此变成空白，
  只好在根上另写一份摘要——两份 README 必然漂移。
- 现在全部移回根：`ansa_*.py`、`skills/`、`tests/`、`tools/`、`docs/`、`USAGE.md`、
  `CHANGELOG.md`、`LICENSE`、`requirements.txt`。移动全部识别为重命名，`git log --follow` 仍能回到原始提交。
- 根 README 直接用原来的详细版（原 `MCPandSKILL/README.md`），删掉另写的首页摘要；
  相对链接在根目录下逐个校验有效。
- 分发打包改用 `git archive`（或压缩除 `.git` 外的目录），不再需要中间层。
- MCP 配置里 `ansa` 服务的 `args` 要指回根路径 `ansa_mcp_server.py`。

### 文档对齐

- `USAGE.md`：版本行去掉写死的日期（此前停在 2026-11-26，落后两版）；
  `test_ledger` 检查数 35 → 47；自检一节补 `test_baseline.py`；
  「边界」一节补上衬套——「连接只做了两类」是衬套技能出现前的说法。
- `README.md`：标题改为 Agent Skills（四个）；测试一节补 `test_checks.py` / `test_baseline.py`；
  版本行改为指向本文件，不再自带日期。
- `docs/connectivity_api_survey_2026-11-10.md`：参考资料表里的内部交接文档改为「不随仓库分发」，
  避免点开 404。

## 2026-11-28

### 修复：`organize_output.py` 幂等对账 + Casting `middle` 兜底证据

- 整理脚本原来按「汇总表记录」计划移动，源文件还躺在 `casting/` 子目录里时，
  计划数与目标目录已有文件重复计数，对账表报"差 -18"这类假差异。
  现在计划阶段就跳过"目标已存在 / 源即目标"的条目，重跑得到全 0 差。
- `SKILL.md` 的 `middle` 一节补上 BIW 实测：`A0072601098`（354 面）`autosurf` **卡死**
  （12 min 无输出、CPU 停住），`MiddleGeometry` 出 124 面 + `middle` 4.5 s 出 **2 930 壳、单连通**；
  同批两件 `autosurf` 救回但厚度离散 51%（0.91–1.84 mm），提醒先看 `spread` 再用中位厚度。

BIW 553 引用二次抢救实测：11 件 `skin_failed` → 12 轮几何修复（面数不变、Skin 仍报
`NOT a closed volume`）→ Casting 救回 **10 件**（30 219 壳），只余 `A0072601216`（102 面、4 739 mm²）。
交付 392 个 deck，未解决降到 19 件（1 + 18 非钣金）。

### 改进：`organize_output.py` 分出"有疑问"与连接参考目录

原来的整理脚本只按「状态」列分 6 类，"已出网格"和"出的网格能用"混在一起：
A0072600194 两个实例各裂成 2 块、边长偏离目标 41%/54%，却和 380 个合格件一起躺在 `02_Skin成功`。

- 新增 `07_有疑问_需复核`：`done` 但连通块 >1 或 `校验` 不通过 → 进 07，不进 02；交付数不再掩盖它们
- 新增 `08_焊点` / `09_焊缝` / `10_粘胶`：`--refs` 把 R*_WELD / R*_ADHESIVE 参考件**硬链接**过去（几十 MB 一件，不复制），
  `--beads` 从焊接体扫描结果里挑 >=20 mm 的长条体写 `焊缝候选_清单.csv`
- `06_玻璃_未纳入` 改名 `06_非钣金_未纳入`（里面还有泡沫、门槛嵌入件、吸能盒，不只是玻璃）
- 加上 `00_总表`，README 的件数改为取本次实际值；对账口径按汇总表实际记载的文件数，不再假设每件都是 ansa+nas
- `skin_failed` 明确映射到 `05_最终失败`（原来只在 `SKIN_FAILED` 元组里）

BIW 553 引用实测：540 件 → 00(6) / 01(129) / 02(380) / 03(1) / 05(12) / 06(19) / 07(5) / 08(13) / 09(2) / 10(2) / _工作目录(582)。
13 个 R 参考件的几何扫描（`out/134_weld_beads.py`）：CATPart 只有 FACE 没有 SOLID，按面 bbox 2 mm 网格 + 0.35 mm 容差聚类出
6 288 个焊接体，P50 = 8.0 mm（点焊 nugget），>=20 mm 的 599 条列为焊缝候选——**只是候选**，8 mm 焊点被容差连成链也会变长。

### 新增：`ansa-bushing-connection` 技能（橡胶衬套 → CBUSH/PBUSH）

class5 的 6 个橡胶件（橡胶轴承 / 胶套 / 衬套）此前没有 FE 表示：照螺栓建 CBAR 会当成刚性杆，
照焊缝建壳又与橡胶的作用相反。改为一只 CBUSH + 一张 PBUSH + 每块板一片 RBE2：

- `stage: extract` 从橡胶 CATPart/STEP 提轴线，同轴多段件自动合并（class5：6 件 → 2 只衬套）
- `stage: build` 沿轴线做 1 mm 直方图找两块板的 z 位置，再取孔缘环节点——跨距、环半径、辐条数都不用输
- `PBUSH` 顺序固定 `[轴向, 径向, 径向, 扭转, 摇摆, 摇摆]`；K1 = E·A/L，K4 = G·J/L，K5 = K6 = k_rad·L²/12
- `mode`: `point`（2 mm 元件在跨距中点）与 `spanning`（元件长度 = 真实板距，网格落板中面）

class5 实测：BUSH_1 K = [236.1, 1000, 1000, 27 429.8, 161 333.3, 161 333.3]，
BUSH_2 K = [432.9, 1000, 1000, 49 594.7, 44 246.6, 44 246.6]；1000 N 下单接头 +Z 165.6 N/mm、+Y 9 913.9 N/mm。
橡胶本体不进 deck，孔缘由 RBE2 刚化——要看孔边应力得换 RBE3 或实体橡胶，SKILL.md 里写明了。

### 修正：CBUSH 不是梁，元件长度不改变刚度（推翻初版的 4 倍补偿）

初版照着"真实长度会多出 (L/2)²/K5 杠杆项、面内刚度从 1000 掉到 250、K2 要乘 4"写。
用同一 PBUSH、只改元件长度与网格落点对撞：`point` 与 `spanning` 的位移**逐位相同**（6.0369 mm / 0.1009 mm）。

OptiStruct 的 CBUSH 只把 GA、GB 各 6 个自由度用对角 PBUSH 相连，没有梁式长度耦合，
K2 本身就是板对板径向刚度。`spanning_fix: "scale_radial"` 已删除（传了只告警并回落到物理 K）；
两处文档把旧结论标成 corrected claim，免得后来的人再推一遍。刚性摇摆（`rigid_rocking`）会让整体偏硬 21%，
保留但默认关闭。

### 修复：ANSA 导出把 9 字符的 PBUSH 值挤进相邻列，K5/K6 消失

`OutputNastran` 按 8 列定宽重排 PBUSH，`27429.8` 这种 9 字符值右溢，导出的卡变成
`...  27429.8161333.3161333.3`：K4 与 K5 粘成一个数、K6 丢失。求解器照读不报错，接头静默变软
（同一模型 +Y 刚度 8 525.9 而非 9 913.9，差 14%）。技能改为导出后把所有本计划的 PBUSH
重写成自由字段（`PBUSH,pid,K,k1..k6`），回读精确到 6 位有效数字。

### 新增：`partial` 台账状态 + `MCP_PRECONDITION:` 前置条件标记

之前脚本抛异常时一律记 `failed`，允许原 id 重跑。可"脚本跑到一半改了模型再抛"也被算成 failed，
重跑就把同一处改动做了两遍。现在按实体计数判定：

- 有 delta → 记 `partial`，重跑直接拒绝（`OUTCOME_UNKNOWN`，提示先用 `ansa_diff` 看，再换新 id）
- 无 delta → 仍记 `failed`，可重跑
- 脚本自己声明 `RuntimeError("MCP_PRECONDITION: ...")`（参数不全、前置文件缺失）→ 记 `failed`，
  因为可以确定它没碰模型

顺带：ANSA 回了消息但没给 result code 时不再算 `SCRIPT_ERROR`——那可能已经跑了，改记 `unknown`。

### 修复：IAP 连接不是线程安全的

一个 TCP 流上同时只能有一个请求/应答。两个线程各自写帧会把对方的应答吃掉：
成功的写入被报成脚本错误，或者旧应答被当成新调用的结果。现在每次交换持锁，
并校验应答帧的事务号与请求一致，不一致直接 `OUTCOME_UNKNOWN`（不重试）。
`ansa_status` 遇到"连接被占用"不再插探测帧——占用不等于掉线，新增返回 `busy`。

### 修复：批量抢救清单每进程覆盖（`casting_midsurf.py`）

`casting_batch.py` 一件一个 ANSA 进程，每个进程只看到自己那一行，却用 `"w"` 打开
`抢救清单.csv`：12 件跑完只剩最后 1 行，不报错。改为合并——保留不是本进程处理的行，再追加自己的。

### 修复：技能脚本不再内置参考模型的路径

7 个脚本（`seam_build` / `seam_chunks` / `seam_extract` / `seam_final` / `rbe2_to_bar` /
`shell_rep` / `solid_rep`）原来带一份 `TPARAMS = {"nas_dir": "D:/out/parts", ...}`，
裸 `exec()` 会去跑参考模型的目录还报告成功。现在没有 `PARAMS` 就抛
`MCP_PRECONDITION: ... PARAMS is empty`，缺必填键也点名缺哪个。

### 新增：可执行基线（`tests/baselines/`）

把两次实测钉成回归基线：`midsurface_540.json`（文档推导，7 项）与 `gemo_95.json`
（本机实测，10 项）——零件/壳数、Casting 轮次、五金件分类、交付 deck 里的 PSHELL 厚度、
共享输出的门槛值。`--selftest` 用 18 项证明门槛真的会在漂移时报警。

## 2026-11-26

### 修复：`ansa_api_search` 找不到索引时把人指向一个 404 地址

原文案教用户 `pip install git+https://github.com/<ansa-api-mcp>`——那是个占位符，
照做必然 404；而索引被 `.gitignore` 排除，新克隆的仓库里恰好就是没有，
所以新人最先撞到的错误提示本身就是错的。

改为指向 `python tools/build_api_index.py`（自动探测失败时加 `--ansa-home <安装目录>`），
并点明索引由 `.gitignore` 排除、新克隆必然没有，也可以设 `ANSA_API_INDEX` 指到已有的 JSON。
只改这一处返回文案，索引查找顺序没动。

### 文档：README / USAGE 与实现对齐

一次性修掉对外描述里已经和代码脱节的地方：

- README 工作原理图写 `15 tools`，实际 22（工具表也补上了 `ansa_snapshot` / `ansa_diff` / `ansa_verify`）
- README 说 API 索引取自 24.1.2 安装目录，实际随包的索引是 `ansa_v23.1.1`、5 689 条函数
- README「已知限制」还写着**不做连接建模**，且链到 `docs/交接_连接能力_2026-11-09.md`——
  该文件被 `.gitignore` 排除、仓库里不存在，是死链；改为说明连接只做了螺栓与缝焊
- README 目录表漏了 `split_step.py`、两个 casting 脚本、`rescue_midsurf.py`、`organize_output.py`、
  `inspect_model.py`；测试段漏了 `test_checks.py` 与 `test_gui_tools.py`
- USAGE 自检清单补 `test_gui_tools.py`；写明 `tools/ansa_api_index.json` 不进 git、首次要先生成；
  写明 `switch_ansa.py` 只改 `~/.workbuddy/mcp.json`、且要先有该文件

版本口径统一为日期制，README / USAGE 不再各自写版本号。

## 2026-11-22

### 修复：焊缝四边形导出的 MAT1 悬空（`shell_rep.py`）

class5 全量跑通后用 `ansa_verify` 的 native 组验收，暴露一个会静默出错的问题：
模型里 50 个属性都有材料（MAT1 1–28 齐全），但 `OutputNastran` 只写原有的 22 个 MAT1，
7 个焊缝属性的 MID 悬空。求解器要么报错，要么悄悄用默认材料。

- `patch_materials()` 同时扫 `PSHELL` 与 `PSOLID` 的 MID，缺失的追加 MAT1，
  新卡用默认材料 210000 / 0.3 / 7.85e-9；修补后材料闭环：28 张 MAT1 对 28 个 MID
- 与实体焊缝同一个坑，两种表示都会丢；技能文档里已并列记录

class5 结果：**连接覆盖 133/133**——111 条共节点 quad + 22 条 `RBE3-SHELL-RBE3` 回退，
133 条连接都拿到了 FE 表示。注意这只是覆盖数，材料闭环是上面那件事，两者分开看。
同一轮 `ansa_diff`：SHELL +2 560、RBE2 2 252→86、RBE3 0→300、属性 22→50、repropertied 0（属性还原生效）。

### 新增：模型状态三工具（`ansa_snapshot` / `ansa_diff` / `ansa_verify`）

起因：焊缝四边形模式把 **1 971 个板单元**从原属性改挂到新属性，单元总数一个没变，
纯靠数实体发现不了，是临时手写快照才看见的。这类改动不该靠运气发现。

- `ansa_snapshot(name)`：记录实体数、单元→属性映射、属性表（厚度/材料），
  重型映射存放在 ANSA 内的 `ansavars`，只回传计数。
- `ansa_diff(name)`：逐单元比对，报增/删/改属性，附样本 id 与属性增删。
- `ansa_verify(checks)`：`counts` / `props` / `mats` / `rbe` / `free` / `quality` 六项自研，
  外加 `native` 组直接调 ANSA Checks Manager；实测 63 000 壳上 `free` 0.6 s、`quality` 1.5 s、`native` 2.3 s。

实测：故意改 3 个壳的属性 → `diff` 精确报 3，增删均 0；
`quality` 首版用 XY 投影算面积，把竖直壳全误判成零面积（2 394 个），改 Newell 矢量后归零。

新增 `tests/test_checks.py`（离线 25 项），锁住三个契约：脚本可解析、
**最后一句必须是表达式**（否则 runner 取不到返回值）、质量公式必须是三维面积。

### 新增：`ansa_verify` 接入 ANSA 自带 Checks Manager（`native` 组）

ANSA 把约 130 个检查暴露在 `ansa.base.checks.<general|geometry|mesh|penetration>.<Name>()`，
每个返回一个 `Check`，`execute()` 给出 `[CheckReport]`，报告里带 `status` / `message` /
`err_code` / `entities`。全部可在无界面下调用。

在参考模型（63 338 壳）上一次跑 10 项，2.4 秒：

| 检查 | 结果 |
|---|---|
| 自由节点 / 未定义材料 / 未定义属性 / RBE3 定义 / 非流形节点 | ok |
| 连接检查 | error，154 条：E3881 厚度 84、E3877 间距 43、E3880 夹角 25、E3875 投影失败 2 |
| 重复单元 | warning，1 |
| 网格质量 | error：warping 283、skewness 15、min angle 13、jacobian 8 超标 |
| 干涉 | error，4 |
| 邻近度 Proximities | error，4：两条零件间穿插（E3966/E3967），直接点出 PID 对 |

**定位：参考项，不是门槛。** ANSA 判据偏严——283 个翘曲单元、154 条连接备注，
模型一直正常在用。这一组的价值是“指出该看哪里、拿什么去谈”，不是判模型能不能用。
返回结构里带 `advisory: true` 与说明，避免使用者误当通过条件。
真正在任何口径下都必须成立的是 `free` / `mats` / `rbe` 三项。

另一层意义：此前手写的六项检查对这 154 条全部 pass。自研检查覆盖“结构是否自洽”，
ANSA 的检查覆盖“按它的规范是否有问题”——两者是互补，不是替代。

### 新增：`skills/ansa-seam-weld`（焊缝连接技能）

四种表示：RBE2 刚性、CBAR 弹性、实体 CHEXA+RBE3、`OVERLAP-SHELL` 共节点四边形。

- 连接管理器路线：焊道提中心线 → `CreateCurve` → `SeamLine_Type` → 阶梯挂件 → `SetWeldPosition` → `RealizeConnections`
- 实体模式：`W`（宽度）默认 0 会静默建不出，`Height` 才是厚度（1/2/3 mm 实测精确对应）
- 四边形模式：只有 `OVERLAP-SHELL` 出共节点跨板单元；`RootShells` 默认双排，本技能改为单排
- 容差无效的实证：`SearchDist` 5/10/20 与 `Parameters_Gap` 0.5–5 对 22 条顽固焊缝全部 0 条，默认反而 1 条
- 二级回退：`RBE3-SHELL-RBE3` 覆盖剩余 22 条，全模型 133/133 无遗漏
- 属性还原：`restore_properties=True` 把被改挂的板单元写回原 PID，实测 1 236 改 / 1 236 还原

### 重写：`USAGE.md`

原标题只讲一个技能，正文 0 次提及焊缝。改为覆盖 22 个工具 + 三个技能 + 验收门槛 + 排错表，
新增「先学会验模型」一节；「边界」里删掉过时的「连接建模得另外定义」，改为点名点焊/胶接/包边尚未实现。

## 2026-11-21

### 新增：`skills/ansa-seam-weld` 初版

- `seam_extract` / `seam_build` / `seam_chunks` / `seam_final` / `seam_audit`
- 关键实测：`RealizeConnections` 不校验 FE 名——未知名字静默回落 RBE2，
  而已知但建不出的模式返回 0，两者症状不同，据此可以反推模式是否有效
- 143 根焊道、145 条中心线，最终 133 条连接、2 252 个 RBE2、0 自由节点

## 2026-11-19

### 新增：装配 STEP 拆分为单零件并分类（`scripts/split_step.py`）

整车装配往往是一个 STEP 塞几百个零件，原流程只吃单件。新增纯 Python 拆分器，
不启动 ANSA、不占 license：

- 解析 AP203/AP214，按 `PRODUCT` 或 `MANIFOLD_SOLID_BREP` 拆分
- 装配变换累积后烘焙进坐标，零件落在实际位置
- 按 solid 名称（CATIA X2 UTF-16BE 转义）分类：钣金件 / 紧固件 / 焊缝圆管 / 非金属 / 焊点
- 混合件（钣金 + 焊接圆管）默认按实体自动拆开
- `parallel_batch.py` / `process_folder.py` 放开扩展名限制，支持
  `.stp/.step/.igs/.x_t/.jt`，拆分结果直接进原流程

实测 51 MB 尾门装配：面数与源文件一致（7 800），分类出 143 个焊缝实体（127 个在 CATIA 里就叫 welding）。

三个坑写进 `references/step-splitting.md`：`VECTOR` 参数是 `(name,#direction,magnitude)`，
当坐标改写会崩；`SHAPE_REPRESENTATION_RELATIONSHIP` 入度为 0，漏掉后导入 0 面且无报错；
bbox 污染源是 `AXIS2_PLACEMENT_3D` 原点，且圆柱直径不在任何顶点上。

## 2026-11-17

### 新增：`skills/ansa-bolt-connection`（螺栓连接技能）

从螺栓 CATPart 提取轴线与杆径，为每个螺栓建 2 RBE2 + 1 CBAR（`PBARL ROD`）：

- 孔心取自 ANSA 孔识别再吸附到螺栓轴线，不从孔边节点取
- 从节点按孔半径 + 5 mm 抓整圈，用角度缺口 ≤45° 判完整性
- 多层板合并到同一片 RBE2；单层板（焊接螺栓/盲孔）只建 1 片、不建梁
- 两阶段 `extract` / `build`；导出后自动补 `PBARL` 的 `DIM1`（ANSA 双向丢该字段）

含 `references/api-verified.md`（验证过的 API 签名 + 18 螺栓实测基准）。

## 更早

2026-11-17 之前的版本只有 `ansa-midsurface-mesh`（抽中面 + 划网格 + 批量 + 交付表），
连接建模当时明确不在范围内。
