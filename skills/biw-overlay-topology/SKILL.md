---
name: biw-overlay-topology
description: 用「叠层壳」设计域做白车身刚度拓扑优化——把候选钣金件复制一层（共用原节点、新单元号、独立 PSHELL，T0=0），在 OptiStruct SOL 200 下按体积分数约束最小化柔度，找出最值得增加加强板的区域。当用户要做"附加材料拓扑优化""叠层拓扑""加强板位置优化""Overlay Shell Topology""Reinforcement Layout Optimization""哪块地板该加强""扭转刚度提升该加在哪"，或给出 BIW deck 要求做拓扑/加强板布局优化时使用。纯求解器侧，不依赖 ANSA。
agent_created: true
---

# 叠层壳拓扑优化（Overlay Shell Topology，OptiStruct）

## 用途

不改变原有钣金件结构与料厚，在其上**叠加一层可移除的候选材料**，由拓扑优化决定
这层材料保留在哪些位置。用来回答「扭转刚度不足时，加强板该放哪」。

| 项 | 说明 |
|---|---|
| 设计域 | 复制出来的壳单元层（与底层**共用节点**） |
| 设计变量 | 每个复制单元的密度 ρ（0–1），最小厚度 T0 = 0 |
| 目标 | 最小化柔度（= 最大化刚度，纯扭下与扭转刚度一一对应） |
| 约束 | 设计域体积分数（相当于加强板质量预算） |
| 产出 | 密度分布 → 加强板轮廓 → 再按真实偏置/焊点复算 |

**这不是一个新算法**：用的就是 OptiStruct 标准壳单元拓扑优化，只是设计域由「新增的一层」构成。

## 何时用

- 白车身/副车架刚度不足，需要定位加强板/加强筋；
- 已有 bulk deck（`.nas/.bdf/.fem`）+ 工况（典型：VTD-DS-071 扭转，见 `biw-stiffness-header`）；
- 和 `biw-thickness-sensitivity`（只改料厚、不改拓扑）配套：先灵敏度定「哪些件值得动」，
  再用本技能定「在件上的哪里加材料」。

不适用：需要改形貌起筋（用 Topography）、需要改外形（用 Shape）、需要取消零件。

## 开始前必须确认

| 项 | 说明 | 缺了怎么办 |
|---|---|---|
| 带工况的 deck | 必须已有 `SUBCASE / SPC / LOAD`；没有就先用 `biw-stiffness-header` 生成 | 先跑兄弟技能 |
| 目标工况 | `target_subcase`；只有一个 SUBCASE 时可省略 | 多工况不指定就直接报错 |
| 候选区域 | `region` 盒（x/y/z + 是否只要水平板）或 `pids` 白名单；两者都配必须写 `selection` | 用 `--dry-run` 打印候选面积与质量，让用户确认 |
| 加强层厚度 | 单层 t（常 0.6–1.0 mm） | 问用户，不要默认 1.5 |
| 质量预算 | `budget.volume_fraction`（0.05–0.20 才现实）；体积分数 ≠ 质量比例 | 全保留质量会被打印出来，按 kg 预算反推 |
| 扭矩 | `moment_Nm` **必填**（VTD-DS-071 = 2000）；缺失直接报错 | 从 deck 的 FORCE 反算后写进 config |
| 单位制 | `units = "mm-tonne"`；`MAT1` 密度按 t/mm³ 校验 | 模型是 kg/mm³ 或 t/m³ 时先换算 |
| 迭代模式 | `mode = quick`（DESMAX 8）或 `final`（80） | 首轮筛选用 quick，正式方案用 final |

## 工作流

### 1. 先算基线（不要跳过）

用同一份 deck 跑一次静力，记下 `Compliance`。纯扭工况：

```
θ = 2C / T        K = T / θ = T² / (2C)
```

K 与 C 成反比，所以优化每轮的 compliance 直接就是刚度指标，不必等位移后处理。

### 2. 选域与预检查（只读，几秒）

```bash
python scripts/build_overlay.py config.json --dry-run
```

打印：模型规模、最大单元号、**INCLUDE 展开数 / 大字段行数**、选中单元数、面积、
平均单元尺寸与 `MINDIM` 比值、按材料分几组、**全保留质量与预算质量**。

预检查是硬门禁，命中就报错而不是静默少选：

| 情况 | 处理 |
|---|---|
| `INCLUDE` 找不到 / 循环引用 | 报错（相对路径按引用它的 deck 目录解析） |
| 区域内有 `CQUAD8`/`CTRIA6` 等未支持壳单元 | 报错，先转 `CQUAD4/CTRIA3` 或缩小区域 |
| 选中的单元引用了 `PSHELL` 里没有的 PID（`PCOMP`/`MAT8`） | 报错，拿不到厚度/材料 |
| `MAT1` 密度不在 1e-11..1e-6 t/mm³ | 报错，单位制不对 |
| `MINDIM` 不在平均单元尺寸 3–12 倍 | 警告（不阻断，但制造约束基本失效） |

### 3. 生成 deck

```bash
python scripts/build_overlay.py config.json
```

做的事：

1. `SOL 101 → SOL 200`，注入 `OUTPUT/DENSITY(OPTI,DES,TOPO)`，`DESGLB` 放 case control，
   `DESOBJ` 只写进**目标 SUBCASE** 内部（不靠输出请求行定位）；
2. 按材质把候选单元分组，每组一个 PSHELL（`T = 加强层厚度`，**T0 不写 = 0**）；
3. 每个候选单元复制一条，**节点号原样复用**，单元号从「全部 C 卡最大值」之后顺延；
4. 追加 `DTPL`（每卡 ≤6 PID，`MEMBSIZ` 在续行）、`DRESP1 comp COMP`、
   `DRESP1 volfrac VOLFRAC`、`DCONSTR`、`DOPTPRM DESMAX`；编号先查占用，撞号自动让开；
5. 写盘后**回读自检**：节点是否真共用、编号是否唯一、DTPL 是否 ≤80 列/≤6 PID、
   PSHELL 是否没有 T0、`DESOBJ`/`DESGLB` 是否各一处。任一条不过就非 0 退出。

### 4. datacheck（约 3 min / 8.6 M DOF）

```bash
optistruct.bat out/topo.fem -check -tmpdir <scratch>
```

正常情况下 `.out` 里会显示：

- `Total # of topology design elements` = 期望值
- `Shell Design Elements` 表里每个 overlay PSHELL 都是 `T0=0.00 / T=<厚度>`
- 自由度与基线**完全一致**（证明没有新建节点）
- 唯一该出现的警告是 `#1884`（DESMAX 小于官方建议的 80，带 MINDIM 时）

### 5. 求解

```bash
optistruct.bat out/topo.fem -tmpdir <scratch>
```

8.6 M 自由度、40 万设计单元、8 轮，本机（16 核 / 43 GB）约 30 min/轮；求解器会
自动 in-core，scratch 峰值约 7–50 GB，跑完自清。

### 6. 后处理

```bash
python scripts/postprocess.py --dens out/topo.dens --deck out/topo.fem \
       --summary out/topo_summary.json --out out/topo.out --csv out/density.csv
```

给出：0.3/0.5/0.7 三档阈值的单元数、面积、等效厚度、增重；以及每轮 compliance 折算的
K 曲线与增幅。阈值只是**看布局用的透镜**，不是保留标准。

扭矩来自 `--moment-nm` 或摘要里的 `moment_Nm`，**没有隐式默认值**——项目规范不同，
默认 2000 N·m 会让 K 静默错掉。

### 7. 转成真实加强板（第三阶段）

按密度阈值勾出轮廓 → 画加强板 → **加厚度方向偏置 + 真实焊点/胶接** → 重算 K。
这一步不做，前面的 K 增幅就不能当结论。

## 卡片要点（都是实测踩出来的）

| 现象 | 原因 | 正确写法 |
|---|---|---|
| `ERROR #1993 free format cannot contain more than 9 fields` | 自由格式上限 9 字段 | 优化卡片用 8 列定列 |
| `#1485 field 2 unrecognized label` / `#1490 unexpected continuation card` | DTPL **不接受 PID 续行** | PID 每卡 ≤6 个，多出来的另开一张 DTPL |
| `#1000 field #9 Expected <name>ID, found STRING "MEMBSIZ"` | `MEMBSIZ` 挤在 PID 位 | `MEMBSIZ` 单独一条 `+` 续行 |
| `ERROR 13 Element repeated` | 新单元号只避开壳单元，撞上 CHEXA | 从全部 C 卡取最大号 |
| 设计层不消失、始终有最小厚度 | PSHELL 写了 T0 或 DTPL 写了 `T,<值>` | PSHELL 只写 PID/MID/T，DTPL 不写 T |
| 算完没有逐点密度 | 只开了 `.pch`（OptiStruct 2020 不生成） | `DENSITY, OPTI, DES, TOPO, YES` → `.dens` |
| `-scratch` 报 unknown option | Altair 2020 的参数名是 `-tmpdir` | `optistruct.bat model.fem -tmpdir <dir>` |
| 优化跑完没有目标函数、或去了错的工况 | `DESOBJ` 按「有 DISPLACEMENT/STRESS 的行」插，且不看工况号 | 只写进 `target_subcase` 内部 |
| 设计域明显偏小、自由度却没变 | 网格在 `INCLUDE` 里没展开，或大字段只按 8 列读了 | 预检查（INCLUDE 递归 / 16 列解析） |
| 增重差几个数量级 | `MAT1` 的 RHO 单位不是 t/mm³（G 留空时它在第 5 个字段） | 配置 `units=mm-tonne` 并校验量级 |
| 8 轮就算完，结果像半成品 | `DESMAX` 太小，制造约束尚未收敛 | `mode=final`（80 轮）并看最后几轮是否还在变 |

## 模型局限（必须向用户说明）

1. **共面叠层有两个方向相反的理想化**，不能一句话说「偏乐观」：
   - 面内：整个重合面共节点连续传力，真实点焊加强板只在焊点传剪力 → **高估**；
   - 面外：没有厚度方向偏置，缺少平行轴项（两层合计 `2D`，完全结合的 2t 整板是
     `8D = E(2t)³/12(1-ν²)`）→ **低估**。
   净误差方向取决于焊点布置、搭接与胶接形式，**不确定**。所以本方法只用于
   **加强位置筛选**，增益必须第三阶段复算。
2. **共节点 ≠ 点焊**：模型里两层在整个重合面连续连接，真实加强板只在焊点处连。
3. 后约束点取后减振器座还是后弹簧座要按规范/项目约定，写进 config 并在报告里注明。
4. 质量约束目前只有**体积分数**；钢/铝混排时体积分数不等于质量比例，多材料质量预算
   需要 `DRESP1 MASS`，该卡片尚未在 2020 上验证，技能里直接拒绝而不是静默近似。

## 成本参考（本机实测，Model3 BIW）

| 动作 | 规模 | 时间 |
|---|---|---|
| 选域 dry-run | 1.43 M 节点 / 205 MB deck | ~40 s |
| 生成 deck（40.7 万设计单元） | +240 MB | ~60 s |
| datacheck | 8.58 M DOF | 3 min |
| 优化 1 轮 | 同上 + 灵敏度 | 约 30 min |
| 优化 8 轮 | — | 约 4.5 h |

体积分数 0.10 时预算约 7.9 kg（13.8 m² 候选面 × 0.8 mm × 0.1）。

## 参考

| 文件 | 内容 |
|---|---|
| `references/overlay-topology.md` | 方法原理、刚度矩阵、卡片全字段、与 Free-size/Topography 的区别 |
| `assets/config.example.json` | 配置模板（region / pids 两种选域） |
| `scripts/build_overlay.py` | 选域 + 复制单元 + 追加优化卡片 + 自检 |
| `scripts/postprocess.py` | `.dens` + `.out` → 阈值统计、增重、K 曲线 |
