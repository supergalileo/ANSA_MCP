---
name: biw-thickness-sensitivity
description: 用 OptiStruct 原生 DSA（SOL 200 灵敏度输出）做白车身/副车架钣金件料厚灵敏度分析——按 VTD-DS-075 规范构造扭转/弯曲刚度响应，输出 .sens/.slk 灵敏度排序、加厚/减薄方案与报告。当用户要做"料厚灵敏度""钣金件灵敏度优化""BIW sensitivity""DSA 灵敏度""刚度灵敏度系数表""按规范做灵敏度分析"，或给出白车身 .nas/.bdf 模型加减振器座节点、要求灵敏度排序时使用。
agent_created: true
---

# 白车身钣金件料厚灵敏度（OptiStruct DSA）

## 用途

在**不改拓扑、只改料厚**的前提下，找出哪些钣金件对扭转刚度、弯曲刚度影响最大，
给出"加厚最划算（%/kg）"和"减薄最不伤刚度"两张排序，作为减重与厚度方案依据。

本质：用 `DEQATN` + `DRESP2` 把位移响应换算成刚度响应，再由 OptiStruct 的**解析灵敏度**
（`SENSITIVITY` / `OUTPUT,HGSENS`，不是有限差分）一次算出全部件的系数。

## 何时用

- 给一个白车身/副车架 bulk deck（常无工况），要求做灵敏度或减重方案；
- 提到 VTD-DS-075、刚度灵敏度系数表、灵敏度柱状图；
- 要判断"加厚哪件最划算 / 减薄哪件最不伤刚度"。

不适用：取消零件、改形状、拓扑优化（规范明确只对料厚有效）。

## 开始前必须拿到的 4 件事

| 项 | 说明 | 缺失时怎么办 |
|---|---|---|
| 模型路径 | `.nas`/`.bdf`/`.fem`，纯 bulk 或带 case control 都行 | 向用户要 |
| 减振器座节点 | 4 个 RBE2 主节点（fl/fr/rl/rr） | 用 `inspect_model.py` 打印包络与候选点让用户确认，**不要猜** |
| 力臂与载荷 | 扭转 L = 前减振器座 Y 间距（mm），力 F（N） | 默认 F=1000 N，L 由节点坐标算出并写进报告 |
| 求解器 | `optistruct.bat` | 不给就自动发现（`OPTISTRUCT_BAT` 环境变量 > `--solver-bat` > config > 扫盘） |

## 工作流

### 1. 体检（只读，214 MB 的 BIW 约 14 s）

```bash
python scripts/inspect_model.py <model.nas> --json out/inspect.json --nodes <n1,n2,n3,n4>
```

确认规模、质量、包络、厚度范围、**是否已带 SPC/LOAD**（有也不会沿用，见 3.1）、
4 个节点是否存在及坐标（据此判断前后左右）。空模型/指错文件会直接报错退出，不再输出一片绿。

### 2. 写配置

复刻 `assets/config.example.json`。最少改 `model` / `workdir` / `cases`：

```json
"cases": [{ "type": "torsion", "label": "TORSION",
            "fix": {"nodes": [900001, 900002], "dof": "123456"},
            "load": [{"node": 900005, "fz": -500}, {"node": 900007, "fz": 500}],
            "arm_mm": 760.0,
            "measure": {"fl": 900005, "fr": 900007, "rl": 900001, "rr": 900002} }]
```

- **扭矩不再靠 `F·L²` 猜**：脚本按 `Mx = Σ(y·Fz − z·Fy)` 从节点坐标求和，一左一右各
  1 个点、或每侧 2 个点（class5 副车架就是）都对。手写 `F·L*L` 在"每侧两个加载点"的
  工况里会把扭矩算成一半。
- **`fl`/`fr` 必须是一左一右、方向相反的两个点**。配反了 K 是负数，脚本会警告
  （`.sens` 里也会整块为负，`parse_sens` 会自动取正，但那是在猜）。
- `rl`/`rr` 通常就是被约束的后减振器座：它们的位移恒为 0，**不会单独成块**，这不是丢数据。

### 3. 生成 deck 并自检（不求解，约 10 s）

```bash
python scripts/build_dsa_deck.py config.json --check-only      # 已存在则加 --force
```

自检列宽 ≤72、`DEQATN` 方程从第 17 列起、`FORCE` 用"标量+方向余弦"、实数字段带小数点、
节点存在、`fl/fr` 符号是否配反、模型自带工况卡是否被剔除。**通过后再求解**——
单次 15–60 min，格式错误不值得重跑。

#### 3.1 输入模型的三条硬约束（都是实测撞出来的）

| 现象 | 原因 / 处理 |
|---|---|
| `ERROR #2452 BEGIN BULK repeated in the input file` | 模型自带 `SOL/CEND/SUBCASE/BEGIN BULK`，旧版整段抄进 bulk。现在只取 `BEGIN BULK` 之后，模型自己的 `SPC/SPC1/SPCADD/FORCE/MOMENT/LOAD/PLOAD*` 一并剔除（编号会和新生成的撞），剔了多少写在 `dropped_case_cards` |
| `ERROR #557`（两种相反措辞） | 含 `DISP` 的 `DRESP2` 当目标 → 必须写进 `SUBCASE 1`（"not referenced **from within** a static SUBCASE"）；`MASS` 当目标 → 必须写在**第一个 SUBCASE 之前**（"not referenced **above the first** SUBCASE"）。位置摆反直接停机，脚本按 `objective` 自动选 |
| `ERROR #553 Nonexistent constraint #30 referenced by DESSUB` | `DESSUB` 只能指向存在的 `DCONADD`。stiffness 目标模式不建约束集，也就不写 `DESSUB` |

#### 3.2 两种目标模式（决定 `.sens` 里有没有刚度块）

`.sens` **只写"目标 + active 约束"对应的响应**，这是最容易白跑一脚的地方：

| `objective` | deck | `.sens` 里有 | 什么时候用 |
|---|---|---|---|
| `stiffness`（单工况默认） | `DESOBJ(MIN)=20` 指向 `NEGKTOR`（最小化负刚度＝最大化刚度） | 只有 `NEGKTOR` 一块 | 只算灵敏度，不想先跑基线 |
| `mass` | `DESOBJ(MIN)=1`（MASS）+ `DCONSTR` 约束刚度 | `MASS` + 只有**约束真的 active** 才有刚度块 | 多工况、或要接着做真优化 |

- 约束写成 `KTOR ≥ 1.0`（宽界）→ 约束不 active → `.sens` 只有 MASS 一块。要刚度块，
  下界必须贴近基线（**单位是响应本身的 N·mm/rad**，不是 N·m/deg！class5 基线 2.592×10⁹
  → 写 `2.580e9`）。实测该写法在 `RETAINED RESPONSES` 里标 `A`、出现两块。
- **多工况必须一工况一下限**：`KTOR` 是 N·m/deg、`KBEND` 是 N/mm，量级差几个数量级，
  共用一个标量必然有一个不起作用。写 `constraints.lower_by_case = {"TORSION": 2.580e9,
  "BENDING": 2.01e4}`；缺哪个工况就报错，不再默认 1.0。
- **多工况 + `objective=stiffness` 直接拒绝**：`DESOBJ` 只能指向一个响应，其余工况的刚度
  不会进 `.sens`，等于静默只优化第一个工况。要么 mass + 分工况下限，要么拆开单跑。
- `NEGKTOR` 的块符号与 dK 相反，按名字前缀（或 `response_sign`）显式翻正；
  **不再按"90% 为负就整体取正"的统计规则翻转**——真实的负灵敏度（加厚反而变柔）会被洗掉。
  看到 `!! dK 为负` 的提示，先确认是 fl/fr 配反还是真实现象，再决定要不要 `response_sign=-1`。
- stiffness 模式下没有 MASS 块：质量灵敏度改用几何量，`parse_sens --inspect` 用
  `mass/t`（`mass = A·t·ρ`，对 PSHELL 精确）。

### 3.3 解析的门禁

`parse_sens.py` 不做"猜"：

| 情况 | 行为 |
|---|---|
| `.sens` 块长度 ≠ 设计变量数 | 直接失败（按行号对 PID 会整体错位） |
| 块数与 `.slk`、config 推断都对不上 | 直接失败（按量级猜名字会让 dK/dM 串位） |
| `.slk` 是上一轮的残留 | `run_optistruct.py` 先删 `.out/.0.sens/.slk`，并校验三者 mtime 不早于本次启动 |

### 4. 求解

```bash
python scripts/run_optistruct.py <workdir>/st.fem --threads 14 --stop-at-sens
```

- `--stop-at-sens`：`.0.sens` 一落地就杀进程。**灵敏度只要迭代 0**，之后是优化器真改料厚，白等。
  杀之前会等 `.slk` 写出响应名；杀之后等文件大小稳定，并校验 `.out/.slk/.0.sens` 都是**本次**
  写的（mtime、非空、`.slk` 里有 `C;K"..."`）。缺一个就返回 1，别拿旧结果去排序。
- 实测（OptiStruct 2020，本机）：class5 副车架 66 899 壳 / 41 万自由度 → **18 s**；
  8.6 M 自由度 BIW 静力约 15 min、DSA 约 50 min（提前停省一半）。
- **磁盘**：这类模型产生 50–80 GB scratch（`*.rs~`），跑完必须清。
- 找不到求解器时只扫「盘符 × Altair/<年限>/hwsolvers/scripts」，扫不到就报错，不会静默跑空。

### 5. 解析与出报告

```bash
python scripts/parse_sens.py <workdir>/st.0.sens --model <model.nas> --config config.json \
       --inspect out/inspect.json --out out/sens_rank.csv
python scripts/make_report.py out/sens_rank.csv --meta out/sens_meta.json --outdir out
```

`parse_sens.py` 从同名 `.slk` 取响应名（`.sens` 无表头），块数与名字对不上时按 config 推断
（`MASS`? + 各工况的 `KTOR/KBEND`），再不行才按量级猜；做单位换算与符号归一，算 `dK/dm`，
并从 `.out` 的 `RETAINED RESPONSES` 表里读出基线 K0 写进 `sens_meta.json`。
`make_report.py --meta` 直接吃这份 meta（省掉手抄 K0 抄错单位），出柱状图 + Top20 表 +
"Top5/Top20 各 +10 % 厚" 与 "最低效 N 件各 −10 %" 的量化结论（低效件按效率中位数筛，
不会把高灵敏度件也列进减重名单）。

交付时一并给：`out/sens_summary.md`、`out/sens_top.svg`、`out/sens_rank.csv`、`.sens`、`.slk`，
并写清基线刚度、约束方案、载荷方向、单位，以及"绝对值只对本约束方案有效，排序才是可移植结论"。

## 硬性规则（踩过的坑）

卡片细节见 `references/optistruct-dsa-cards.md`，这里只列最致命的七条：

1. `DEQATN` 的**卡名占满第 1–8 列**，ID 占 9–16，方程从**第 17 列**起；卡名只写 7 列
   （`"DEQATN " + id`）会让方程落在第 16 列，报 `ERROR #1601 syntax error in DEQATN`。
2. `DEQATN` 整行只到第 72 列：常数先乘好写成 `5.77600E+08`，别写 `500*760*760`。
3. `DRESP2` 续行第一个字段必须是 `DRESP1`（不是数字），否则 `ERROR #1022`。
4. `DCONSTR` 下界必须是**带小数点的实数**（`1.0` / `1000.0`）。`f8(1.0)` 写出 `1` 就被当
   TABLEDi 编号（`Missing TABLEDi #1`）；`1000.0` 写成 7 空格+`1.0` 会把 `1` 和 `.0` 拆进两个字段。
5. `FORCE` 是"标量 F + 方向余弦 N1,N2,N3"，不是三个分量。
6. 8 字符字段按精度回退，**科学计数法也只能占 8 列**（`%.3e` 是 9 字符，会串位）。
7. `SENSITIVITY` 管内容（YES/NONE/ALL/STRESS），`SENSOUT` 只管频率，两者都是 I/O Options 条目。

`ERROR #2933 double dependency`：模型里 RBE2/RBE3 有链式依赖，见 `references/troubleshooting.md`。

## 离线自测

```bash
python skills/biw-thickness-sensitivity/tests/test_build_deck.py    # 63 checks，不启动求解器
```

## 参考

| 文件 | 内容 |
|---|---|
| `references/vtd-ds-075.md` | 规范要点、公式、取值点规则、MSC→OptiStruct 映射 |
| `references/optistruct-dsa-cards.md` | 已验证卡片模板 + 列位规则 |
| `references/troubleshooting.md` | 报错 → 原因 → 修法 |
| `assets/config.example.json` | 配置模板（扭转 + 弯曲双工况） |
| `assets/optim-header.fem` | **SOL 200 尺寸优化头文件**：A 段（CEND/子工况）+ B 段（DOPTPRM→DCONADD 全套卡片）。已用 1.3 M 单元的副车架实算跑通（3 块灵敏度：MASS / 位移 / KTOR），换 PID/节点即可拼到已有 deck 上 |
| `examples/*.md` | 两份完整实算报告：① 副车架扭转刚度 + 料厚优化（含 SOL 200 尺寸优化、料厚–刚度曲线） ② Model3 白车身扭转刚度 DSA。写自己的报告时可照抄章节结构与措辞 |
