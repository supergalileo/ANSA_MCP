# 报错与异常处理

## 求解前（输入阶段）

| 报错 | 原因 | 修法 |
|---|---|---|
| `ERROR #1601 Syntax error in DEQATN … before the first equal sign` | 卡名只占 7 列（`"DEQATN "`），方程落到第 16 列 | 卡名 `ljust(8)` + 8 列 ID + 方程，即 `f8s("DEQATN") + f8i(id) + "KTOR(...)=..."` |
| `ERROR #2452 BEGIN BULK repeated in the input file` | 输入模型自带 `SOL/CEND/SUBCASE/BEGIN BULK`，整段被抄进了新 deck 的 bulk 段 | 只取 `BEGIN BULK` 之后的 bulk 段；模型自带 `SPC1/FORCE` 也要剔除（编号撞车） |
| `ERROR #557 … not referenced from within a static SUBCASE` | 全局 `DESOBJ(MIN)` 指向了含 `DISP` 响应的 `DRESP2` | 把 `DESOBJ(MIN)` 写进 `SUBCASE 1` |
| `ERROR #557 … not referenced above the first SUBCASE` | 反过来：`MASS` 目标被写进了子工况 | `MASS` 的 `DESOBJ` 写在第一个 `SUBCASE` **之前** |
| 跑完没有 `.0.sens` 也没有 `.0.slk`，`.out` 无报错 | 子工况里缺 `SENSITIVITY`/`SENSOUT`/`OUTPUT,HGSENS`（生成器把它们挂在了模式分支里） | 三条 I/O 请求与 `objective` 无关，必须无条件写进 `SUBCASE 1` |
| `ERROR #553 Nonexistent constraint #30 referenced by DESSUB` | `DESSUB` 指向没建的 `DCONADD`（stiffness 目标模式不建约束集） | 只在 mass 目标模式写 `DESSUB` |
| `ERROR #1022 Field 2 contains a value outside of allowable range`（DRESP2 续行） | 续行首字段应是关键字 `DRESP1` | `"+" + 7空格 + "DRESP1".ljust(8) + ids` |
| `ERROR 14 Missing TABLEDi #1000 referenced by DCONSTR` | 下界写成整数 `1000` | 写 `1000.0`（带小数点） |
| `ERROR #1484 Field N contains embedded blank(s)` | 8 字符字段串位（通常某个实数超 8 字符） | 用 `f8()` 回退精度；检查行宽 ≤72 |
| `ERROR #2933 double dependency … PARAM,AUTOMSET is ineffective` | 模型内 RBE2/RBE3 存在链式/环形依赖（一个节点同时是 slave 和 master） | 见下节 |
| `PROGRAM STOPPED: ERRORS DURING ELEMENT QUALITY CHECK` | 交付网格有超可接受范围的退化单元 | 加 `PARAM,CHECKEL,NO`，并在报告里列出超差单元 |
| 位移全为 0、`Sum-App.` 却非零 | `FORCE` 写成了三个分量，被当成 F=0 | 改为"标量 F + 方向余弦 N1,N2,N3" |

## 连接拓扑：double dependency

现象：报错指向某个 grid id，说该处 double dependency 的自由度比独立自由度多。

诊断（10 行脚本思路）：建立 `master → slave` 边，统计
- 既是 slave 又是 master 的节点（链）；
- 被两张卡同时引用的 slave（双重引用）；
- 落在环里的节点。

修法优先级：

1. **首选**：回前处理把该连接的从属关系理顺（共位节点用共位 tie、或改 RBE3/ACM）。
2. 若不能改模型：把每个**连通域**归并成 1 个刚性蜘蛛（`RBE2` 主节点取度数最大者，其余为从节点）。
   对 6 自由度刚性约束，链式合成与单蜘蛛在运动学上等价；注意只对"同一条焊缝/同一簇节点"归并，
   不要把跨件的节点并进同一个蜘蛛（会把结构变刚）。
3. 归并后要记录：原卡数 → 归并后卡数、最大域跨度；并在报告里说明这是**模型修复**而非假设。

## 求解中

| 现象 | 说明 | 处理 |
|---|---|---|
| 长时间停在 `BEGINNING ANALYSIS SOLUTION` | 大模型分解/回代，正常 | 8.6 M 自由度静力约 15 min，别急 |
| scratch 目录涨到几十 GB（`*.rs~`） | 内存不足转外存 | 关掉其他占内存程序；跑完删 `*.rs~`、`*.res`、`*_s1.h3d` |
| `WARNING: A constrained DOF is used as a response` | 把 SPC 点当位移响应了 | 正常（该响应恒 0、灵敏度为 0），但会从 `.sens` 里消失 |
| 优化迭代 1 把料厚全推到下限/上限 | 只有目标没有有效约束 | 直接 `--stop-at-sens`（灵敏度只取迭代 0），或 mass 目标模式下把约束设在基线刚度上 |

## 结果阶段

| 现象 | 原因 | 处理 |
|---|---|---|
| `.sens` 块数与响应数不符 | `.sens` 只写"目标 + active 约束"；落在 SPC 自由度上的位移响应也不成块 | 用 `.slk` 核对；块名按 config 推断（`MASS`? + `KTOR/KBEND`），不要按条数硬对齐 |
| `.sens` 只有 MASS 一块 | 刚度约束是宽界（`≥1.0`），不 active → 不 retain | 给 `constraints.lower_by_case.<LABEL> = 基线×0.995`（单工况可写标量 `lower`），或用 `objective=stiffness`（`NEGKTOR` 当目标） |
| dK 一整块为负 | `fl`/`fr` 与载荷方向配反（K 本身是负数） | 对调 `measure.fl/fr`；`parse_sens` 会自动取正但那是兜底，报告里要说明 |
| 块里数值比有限差分大/小整倍 | `C = T·L` 里 T 算错：多加载点时只取了 `load[0]`，或 `arm_mm` 用了半轮距 | 用 `build_dsa_deck.py` 的 `torque_Nmm` / `ktor_constant_C` 两个字段核对 |
| 块大小 ≠ 设计变量数 | deck 与 model 的 PSHELL 集合不一致（有 `t<=0` 或无单元属性） | 用同一份 model + 同一份 config 生成与解析 |
| dK 全为负 | 载荷方向与公式的方向约定相反 | `parse_sens.py` 会自动归一（正 = 加厚变刚），并在输出里提示 |
| 刚度数量级离谱（10⁸ N·m/deg） | 单位没换算：`.sens` 的 KTOR 是 N·mm/rad | N·m/deg = 值 × 1.7453e-5 |
| `Epsilon` 大于 1e-6 | 约束不足/病态 | 检查约束是否静定适定、是否有孤立件 |

## 成本基线（8.6 M 自由度 BIW，14 线程）

| 阶段 | 用时 |
|---|---|
| 体检（只读解析 214 MB deck） | 14 s（实测） |
| 生成 deck + 自检 | 10 s（204 MB 输出） |
| class5 副车架 SOL 200 + DSA（41 万自由度，到 `.0.sens`） | **18 s**（8 线程，实测） |
| SOL 101 静力 | 14.5 min |
| SOL 200 + DSA（到 `.0.sens`） | ≈50 min |
| 解析 + 报告 | 5 s |
