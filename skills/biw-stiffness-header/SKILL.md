---
name: biw-stiffness-header
description: 按 VTD-DS-071 规范给白车身生成 Nastran / OptiStruct 工况头文件——扭转刚度（前减振器座 ±2000 N·m，前保险杠中点 + 后弹簧座约束）、弯曲刚度（门槛 H 点左右各 -1500 N，前减 23 + 后弹簧座 123456）、自由/约束模态（SOL 103 + EIGRL）。含 RBE2 主节点自动抓取与俯视图确认。当用户要"白车身扭转刚度工况""弯曲刚度头文件""模态 deck""BIW stiffness header""按 VTD-DS-071 建工况"，或给出 BIW 模型要求搭扭转/弯曲/模态边界时使用。
agent_created: true
---

# 白车身刚度 / 模态工况头文件（VTD-DS-071）

## 用途

给**已有 bulk 模型**（HyperMesh / ANSA 导出的 .nas/.bdf/.fem）套上一套符合 VTD-DS-071 的
工况控制段，输出三份可直接求解的 deck 或三份可拼接的 `.inc` 片段：

| 工况 | 求解 | 约束 | 加载 |
|---|---|---|---|
| 扭转 | SOL 101 | 前保险杠中点 **Z**；后左右弹簧座 **123456** | 前左右减振器座 **±F·Z**，`F = 2.0e6 / b`（N），b = 左右 y 距 |
| 弯曲 | SOL 101 | 前左右减振器座 **23**；后左右弹簧座 **123456** | 门槛 H 点截面左右各 **-1500 N**，加载点建 RBE2 |
| 模态 | SOL 103 | 自由（默认）或沿用扭转约束 | — `EIGRL SID,V1,V2,ND` |

规范原文要点见 `references/vtd-ds-071.md`；规范**没有**模态章节，模态按工程惯例补。

---

## 第 0 步：必须先确认 4 个 RBE2 主节点（不要跳过）

扭转和弯曲都要用"前左 / 前右 / 后左 / 后右"四个座点。**抓错点算出来的刚度值会看着合理却全错**，
所以这一步是硬门禁。

### 0-A 先问用户

一句话问清：

> 前左、前右、后左、后右的减振器座（或弹簧座）RBE2 主节点号是多少？给不出我来抓。

### 0-B 用户给不出 → 自己抓，然后把图摆给他确认

```bash
python scripts/scan_rbe2.py <model.nas> --json out/rbe2.json --svg out/rbe2.svg
chrome --headless=new --screenshot=out/rbe2.png --window-size=1140,560 file:///<abs>/out/rbe2.svg
```

脚本做两件事：

1. 扫全部 `RBE2` 主节点、取坐标，按"前 15–45 % / 后 65–95 % 车长"划出轮罩窗口，每象限取 **z 最高**的主节点
   （减振器塔顶的典型特征），同时输出每象限备选清单；
2. 画俯视图，把 4 个候选圈出来、标节点号与坐标，并给出 `|y|<150` 的前后中点候选（扭转约束点可用）。

**必须把图 + 表格发给用户，让他点头。** 常见反馈与处理：

| 用户说 | 处理 |
|---|---|
| "对" | 把 4 个 id 写进 config 的 `seats`，继续 |
| "这是保险杠点，不是塔顶" | 改 `--use frame` 重抓（取车身 x 极值处的 RBE2），或直接用他给的号 |
| "后塔在 24xx 那一带" | 从备选清单挑，调 `--ymin` 或手工指定，重跑出图复核 |

### 0-C 参数含义

| 参数 | 默认 | 说明 |
|---|---|---|
| `--use tower` | ✔ | 轮罩塔顶（VTD-DS-071 的标准做法） |
| `--use frame` | | 车身前后端安装点（保险杠横梁 / 副车架安装） |
| `--ymin` | 400 | `\|y\|` 小于此值的不进候选（排除纵梁、中通道件） |
| `--topn` | 6 | 每象限列出的备选数 |

---

## 第 1 步：配置

复制 `assets/config.example.json` 成 `config.json`，改四件事：

```json
{
  "model": "<绝对路径>/BIW.nas",
  "seats": {"F_L": 1461148, "F_R": 1461227, "R_L": 1461082, "R_R": 1461081},
  "torsion": {"front_mid": 1461111},
  "bending_load_nodes": {"L": {}, "R": {}}
}
```

- `seats`：第 0 步确认过的 4 个节点
- `torsion.front_mid`：前保险杠中点（`|y|<150` 且 x 最小）；不给则脚本提示"未找到"
- `bending_load_nodes`：留空即自动抓（车长 42 % 处、门槛高度 300 mm、`|y|` 最外）
- `bending_load_x` / `bending_load_z`：自动抓点偏了用这两个覆盖
- `mode_count` / `mode_fmax` / `constrain_mode`：模态阶数与上限、是否约束模态

## 第 2 步：生成

```bash
# 三份可拼接片段（推荐：套到自己维护的 deck 上）
python scripts/build_cases.py config.json --emit header --format optistruct

# 三份完整 deck（模型 bulk 已并入，可直接提交）
python scripts/build_cases.py config.json --emit deck --format optistruct

# 只要其中一个工况
python scripts/build_cases.py config.json --emit deck --cases torsion
```

`--format` 差别：

| | `optistruct` | `nastran` |
|---|---|---|
| 位移/应力输出 | `DISPLACEMENT = ALL`、`DISPLACEMENT(MODAL)` | `DISPLACEMENT(PLOT)`、`STRESS(PLOT)` |
| PARAM | 只给 `POST,-1`（出发 `.pch`） | `POST,-1` + `SEALL`/`SUPER`/`ECHO`（规范 3.1 原样） |
| 扩展名 | `.fem` | `.bdf` |

## 第 3 步：先 datacheck，再求解

```bash
optistruct.bat torsion.fem -check      # 8.6 M DOF 约 2 min，只查输入
optistruct.bat torsion.fem -nt 14      # 真求解，约 15 min
```

**datacheck 通过 ≠ 力学正确**，只证明卡片语法对。位移出来之后核两件事：

1. 加载点左右两侧位移反号、量级对称；
2. 支反力对 x 轴的力矩 = 施加扭矩（扭转 2.0e6 N·mm；弯曲两侧合计 3000 N）。

刚度数值按规范 §4.1 算（式 3/4/5/7 扭转，式 8–12 弯曲），见 `references/vtd-ds-071.md` §5：
左右分别算再平均、加载点与约束点都要 ±100 mm 多点插值、弯曲必须先去掉约束点刚体位移。

---

## 输出文件

| 文件 | 内容 |
|---|---|
| `out/cases/torsion*.{fem,inc}` | 扭转（SPC1 1=123456 后座 / SPC1 2=Z 前中点 / SPCADD 10，FORCE 2 两个反号力） |
| `out/cases/bending*.{fem,inc}` | 弯曲（SPC 23 前减 + 123456 后座，FORCE 3 两侧 -1500 N，加载点 RBE2 900/901） |
| `out/cases/mode*.{fem,inc}` | 模态（EIGRL + METHOD，SOL 103） |
| `out/cases/cases_summary.json` | 四个座点坐标、F、扭矩、加载点、RBE2 id、`card_collisions`（撞号清单），便于归档复核 |

## 踩过的坑（都在这台机器上实测过）

| 现象 | 原因 | 处理 |
|---|---|---|
| `EIGRL` 报 `ERROR #1000 field #5 Expected INT, found REAL (60)` | 字段顺序写成 `SID, ND, V1, V2` | 正确是 **`SID, V1, V2, ND`**，ND 必须是整数 |
| SOL 103 里 `DISPLACEMENT = ALL` 报错或无输出 | 模态位移要 `MODAL` 限定 | `optistruct` 用 `DISPLACEMENT(MODAL) = ALL`，`nastran` 用 `(PLOT)` |
| 生成的 deck 只有 1 KB，模型没进去 | 模型是**裸 bulk**（无 `BEGIN BULK` / `ENDDATA`） | 已兼容：无 BEGIN BULK 时整文件当 body |
| 模型自带工况段时，新 deck 里出现两份 `BEGIN BULK`，`ERROR #2452` 一单元没算 | 卡名定列占 8 解，`line[:8]` 取 `BEGIN BULK` 得到 `"BEGIN BU"`，和 `"BEGIN"` 比永远不等 → 整份模型被当裸 bulk | 2026-12-12 修：改判 `startswith("BEGIN BULK")`；自带工况段现在被丢弃并提示，`SUBCASE` 不再进新 deck |
| 约束明明写了两处，边界却像被"多加了" | Nastran 对**同号** `SPC1` 是并集不是报错，模型残留的 `SPC1 1` 会和生成的合并 | 跑前看控制台 `!! 模型 bulk 里已有同号工况卡`，摘要 json 的 `card_collisions` 也记着 |
| `SPC1` 行看着像 `1 123456` 黏在一起 | 8 列定列格式的正常表现 | 不影响解析；DOF 已右对齐便于阅读 |
| 模态/刚度算完没有逐点位移 | 少 `PARAM,POST,-1` 或没要位移输出 | 模板已带；`.pch` 才有逐点值 |
| `$HMxx` 卡片警告 | HyperMesh 元数据，OptiStruct 跳过 | 无视 |

## 成本参考（1.4 M 网格 / 8.6 M DOF）

| 动作 | 时间 |
|---|---|
| `scan_rbe2.py` | 约 3 s |
| `build_cases.py` 生成三份 deck | 约 20 s |
| `-check` datacheck | 约 2 min |
| 一次静力求解 | 约 15 min |
| 模态 10 阶 / 60 Hz | 30 min 以上 |

求解写 50–70 GB scratch，跑完清 `*.rs~` / `*.scr_*`，否则 C 盘爆。

## 参考

| 文件 | 内容 |
|---|---|
| `references/vtd-ds-071.md` | 规范要点：三条分支差异、式 (1)–(12)、取值点规则、求解设置 |
| `assets/config.example.json` | 配置模板 |
| `scripts/scan_rbe2.py` | RBE2 抓取 + 俯视图 |
| `scripts/build_cases.py` | 三工况 × 两格式 × 两种输出 |
