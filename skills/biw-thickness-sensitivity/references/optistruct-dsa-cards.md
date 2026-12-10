# OptiStruct DSA 卡片模板与列位规则（已实测验证）

单位：mm - N - t - s。所有卡片按 **8 列固定字段**对齐；每行 ≤72 列。
`f8(v)` = 8 字符实数（精度逐级回退到装得下），`f8i(v)` = 8 字符整数，`f8s(s)` = 8 字符字符串（左对齐）。

## 1. 设计变量（PSHELL 厚度）

```
DESVAR         1DV1          2.0      1.6      2.4       ← ID, LABEL, XINIT, XLB, XUB
DVPREL1        1PSHELL         1       4        0        ← ID, TYPE, EID(pid), 固定写 4, C0
+              1     1.0                                ← 续行: DVID, C1
```

- `DVPREL1` 第 4 字段固定写 `4`（不是 `T`），第 5 字段 `0`。
- 高度耦合：`t(pid) = C0 + C1·X_dv`。

## 2. 响应

```
DRESP1         1MASS    MASS
DRESP1         2FL      DISP                    3        1461246   ← ID,LABEL,RTYPE,PTYPE(空),REGION(空),ATTA=分量,ATT1=节点
```

- DISP 的 `ATTA` 是**分量号**（3 = TZ），`ATT1` 是节点号；`PTYPE` 必须留空（写 `GRID` 会报 field 5 错误）。
- FREQ：`DRESP1, ID, LABEL, FREQ, 空, 空, 模态序号`。

## 3. 公式与组合响应（刚度响应）

```
DEQATN         1KTOR(L1,L2,R1,R2)=1.155E+9/((R1+R2)-(L1+L2))
DRESP2        20KTOR           1
+       DRESP1        11      12      13      14
```

四条硬规则：

1. `DEQATN` 的方程从**第 17 列**起：卡名必须 `ljust(8)`（`DEQATN` 后补 2 个空格），ID 占第
   9–16 列。写成 `"DEQATN " + 8 列 ID` 会把方程挤到第 16 列，报
   `ERROR #1601 Syntax error in DEQATN …`（2026-12-10 实测）。整行只能到第 72 列；
   常数先乘好（`C = T·L` → `5.77600E+08`），否则同样 s yntax error。
2. `DRESP2` **只写 4 个字段**：`ID, LABEL, EQID`。多写一个空字段（例如想留 FUNC 位）会报
   `ERROR #1000 ... field # 4. Expected STRING or INTEGER, found BLANK`。
3. `DRESP2` 续行第一个字段必须是关键字 `DRESP1`，其后按 DEQATN 形参**顺序**给响应 ID；
   每行最多 1 个关键字 + 7 个 ID。
4. 位移响应的 LABEL 用 `L1/L2/R1/R2`，与 DEQATN 形参逐字一致，并让"左右"与实际几何对应
   （同一截面的两点，别按节点号顺排，否则分母变成 0）。

## 4. 约束

```
DCONSTR       30      20     1.0     ← DCID, RID, LOWER, UPPER
DCONADD       30      30             ← 约束集 ID, 成员
```

- **下界必须带小数点**：写 `1000` 会被解析成 `TABLEDi 1000`，报 `ERROR 14 Missing TABLEDi #1000`。
- **下界要贴近基线**（基线 × 0.995）：宽界会让约束不 active，灵敏度也随之消失，见 6.1。
- `DCONSTR` 的 DCID 不能与 `DCONADD` 的 ID 重复。

## 5. 边界与载荷

```
SPC1          11  123456 1461250 1461241
FORCE         21 1461246       0    1000       0       0      -1
```

- `SPC1, SID, DOF(字符串), 节点…`；DOF 字段右对齐（`'123456'.rjust(8)`）。
- **`FORCE, SID, GID, CID, F, N1, N2, N3`**：F 是标量幅值，N 是方向余弦，不是三个分量。
  写成三个分量会被读成"F=0 的零力"，求解静默通过但结果全零。

## 6. 只算灵敏度（SOL 200）

```    
SUBCASE 1
   ANALYSIS = STATICS
   SPC = 11
   LOAD = 21
   DESSUB = 30
   SENSITIVITY = ALL
   SENSOUT = FL
   OUTPUT  HGSENS  FL      ALL
```

- `SENSITIVITY`：YES/NONE/ALL/STRESS；`ALL` 才包含应力类响应。
- `SENSOUT`：FIRST/LAST/FL/ALL/N；只需设计点时用 `FL`。
- `OUTPUT,HGSENS,…,ALL` → ASCII `*.#.sens`；`MSSENS` → `*.#.slk`（Excel SYLK）。
- 二者同时给时 `SENSITIVITY` 负责生成 `.slk`，`OUTPUT,HGSENS` 负责 `.sens`，互不冲突。

完整尺寸优化（不只是取灵敏度）的头文件在 **`assets/optim-header.fem`**：A 段是 CEND/子工况，
B 段是 Bulk 里从 `DOPTPRM` 到 `DCONADD` 的全套卡片，字段已按 8 列对齐校验过，直接换 PID/节点即可拼。
与"只算灵敏度"的差别只有三处：

| 位置 | 只算灵敏度 | 真优化 |
|---|---|---|
| `DOPTPRM DESMAX` | `1` | `10`～`30` |
| `DESOBJ(MIN) = n` | 不写也行 | 必须写，n = 目标响应 ID |
| `SENSOUT` | `FL` | `FL`（仍只留首末次，否则每迭代一对 `.sens`/`.slk`） |

## 6.0 目标模式：`NEGKTOR` 才能保证刚度块一定出现（实测）

`DESOBJ(MIN)` 只能"最小化"，想让刚度成为目标就得最小化负刚度：

```
DEQATN         1NEGKTOR(FL,FR,RL,RR)=-5.77600E+08/((FR-FL)-(RR-RL))
DRESP2        20NEGKTOR        1
+       DRESP1         2       3       4       5
SUBCASE 1
   DESOBJ(MIN) = 20
```

三条实测结论（OptiStruct 2020，class5）：

| 写法 | 结果 |
|---|---|
| `DESOBJ(MIN) = 20` 写在 `CEND` 之后（全局） | `ERROR #557`: "DRESP1 2 is not referenced from within a static SUBCASE" |
| 写进 `SUBCASE 1` | 目标 `NEGKTOR` 进 `RETAINED RESPONSES`，`.sens` 一块 25 值 ✓ |
| 反过来：`DESOBJ(MIN) = 1`（MASS）写进子工况 | `ERROR #557`: "DRESP1 1 is not referenced **above the first** SUBCASE" → MASS 必须在子工况之前 |
| `objective=mass` + `DCONSTR 31 20 2.580E+09`（基线×0.995） | `RETAINED` 表：`MASS … MIN`、`KTOR 2.592E+09 > 2.580E+09 0.0 A`，`.sens` 两块（MASS+KTOR）✓ 实测 |
| `objective=mass` + `DCONSTR 31 20 1.0`（宽界） | 只有 MASS 一块；K 为正时约束不 active |
| 目标为 `NEGKTOR` 但 `DESSUB = 30` 指向不存在的约束集 | `ERROR #553 Nonexistent constraint #30 referenced by DESSUB` |

`NEGKTOR` 块里的数值是 **d(−K)/dt**，符号与 dK 相反。名字带 `NEG` 前缀就是为了让下游
（`parse_sens.py`）能自动翻正，不要改成 `KTOR`。

## 6.1 `.sens` 只输出「目标 + active 约束」的响应（实测结论）

这是最容易踩的一脚：**约束定义了、DESSUB 也指对了，`.sens` 里却没有刚度块。**

| 观察 | 结论 |
|---|---|
| 刚度约束写成 `DCONSTR 30 20 -1000.0`（宽界，KTOR 远大于它） | `.out` 显示 `No active constraints`，`.sens` 只有 MASS 一块 |
| 同一 deck 把下限改成基线 KTOR 值（2.877E+9） | 第 3 块出现，前两值 `0.502859E+08 0.542866E+08` |
| 位移约束下限设为基线 × 1.005 | 该响应进入 `RETAINED RESPONSES TABLE`，标 `A`（active），灵敏度随之输出 |

所以：**要拿某个响应的灵敏度，它必须是目标或 active 约束**；宽界 = 白定义。
优化本来就把约束设在目标刚度上，所以这不是额外操作；但"只想看灵敏度"时如果随手写个
`-1000`，会得到一个只有 MASS 的 `.sens` 而误判"刚度灵敏度算不出来"。

**2026-12-10 复现 + 一个反向陷阱**（class5，`DCONSTR 31 20 1.0`，KTOR≈2.6E+09）：

| 配置 | `RETAINED RESPONSES` | `.sens` |
|---|---|---|
| `fl`/`fr` 配反 → K = **−2.592E+09**（被 `≥1.0` 违反，标 `V`，999.9 %） | MASS + KTOR | 两块，K 在第二块 |
| `fl`/`fr` 配正 → K = **+2.592E+09**（约束满足，不进表） | 只有 MASS | **只有一块 MASS** |

也就是说"能出刚度块"本身不能当成配置正确的证据——负刚度的错误配置反而更容易出块。
判据永远是 `RETAINED RESPONSES` 表里那个值是正数、且与手算 K 同量级。

### 刚度公式的常数：由载荷坐标求和，别再用 `F·L²`

KTOR = C / ((FR−FL) − (RR−RL))，其中 **C = T · L_station**，T 是载荷对 x 轴的力矩：

```
T  = Σ ( y_i · Fz_i  −  z_i · Fy_i )        # 单位 N·mm，对每个加载点求和
C  = T · arm_mm                              # N·mm²
```

θ = DD / L_station（DD = 左右测点 z 差），所以 K = T/θ = T·L/DD。

为什么不用 `F·L²`：它只在"每侧 1 个加载点"时等于上式。class5 副车架每侧 2 个点
（±500 N × 2，y = ±375/±385），按 `load[0]` 取力会把 T 算成 380 N·m 的一半；
按坐标求和得 T = 760 000 N·mm、C = 5.776×10⁸，与实测 K = 2.592×10⁹ N·mm/rad
（45 239 N·m/deg，单点测法；报告里两点平均是 50 972）一致。
Model3 白车身：T = 963 828 N·mm、C = 9.289×10⁸，K = 5.79×10⁸ N·mm/rad = 10 110 N·m/deg。

历史备注：本文旧版写 `C = 4·F·L²`（F 单侧力、L 半轮距），那是"L 取半轮距"口径下的写法；
本技能的 `arm_mm` 是**测点间距**，两者差 2 倍，混用会让绝对值差一倍（排序不受影响，
所以更容易漏）。

`DEQATN` 单行**只能到第 72 列**：把 `4*500*760^2` 先乘成 `1.155E+9` 再写，
否则报 `Syntax error in DEQATN # 1`。方程从第 17 列起（`"DEQATN" + 8 列 ID`）。

## 7. 数值格式陷阱

| 陷阱 | 现象 | 处理 |
|---|---|---|
| `%.6g` 写出 9–10 字符 | 整行字段串位，报 `embedded blank` / `field N outside range` | 用 `f8()` 按精度回退，必要时转科学计数 |
| Nastran 无 E 指数 `7.85-9` | `float()` 抛异常 | 正则 `^([-+0-9.]+)([-+0-9]+)$` 补 `E` |
| `MAT1` 的 G 字段为空 | 误把 NU 当 RHO，质量差 10⁹ 倍 | RHO 固定取第 40–48 列 |
| `RBE2` 首行塞 6 个从节点 | 73 列 → `Field 6 contains embedded blank(s)` | 首行 `name+EID+GN+CM+5 slaves`，续行 `"+" + 7 空格 + 8 字段` |
| `MR` 行宽 72 硬上限 | 超出部分被丢弃 | 生成后逐行校验长度 |

## 8. `.sens` 结构（解析依据）

- 纯数字，无表头；**每块 = 设计变量个数**，块间空行分隔。
- 块序 = 响应定义顺序（DRESP1 在前的在前，DRESP2 通常附在其依赖之后）。
- 行序 = `DESVAR` 顺序（1…N）。
- 响应名只能从同名 `.slk` 里取（`"NAME - TYPE"`），或按量级推断：
  质量量级 `1e-3…1e-2`、位移 `1e-3…1e-1`、刚度 `1e6…1e9`。
- 落在 **SPC 自由度**上的位移响应不会单独成块（其灵敏度恒为 0），例如固定点的 rl/rr。
