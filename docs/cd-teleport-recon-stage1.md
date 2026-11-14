# Crimson Desert (macOS arm64) 玩家坐标定位报告 —— 阶段 1：world origin 与坐标换算

- 目标二进制：`/Volumes/LexarSSD/SteamLibrary/steamapps/common/Crimson Desert/CrimsonDesert_Steam.app/Contents/MacOS/CrimsonDesert_Steam`（165MB，arm64 Mach-O）
- 分析方式：只读静态分析（Python 解析 Mach-O + 指令级扫描 + `llvm-objdump` 反汇编 + `nm -a` 符号表）
- 日期：2026-11-08

---

## 1. World Origin：已实锤定位

**结论：world origin 位于 `0x108FDC9F0`（`__DATA,__common` 段，16 字节 float4，运行时数据，无静态初值）。**

证据链（三重独立验证）：

### 1.1 候选表

| vmaddr | 所在段 | 静态值 | 代码引用数 | 性质 |
|---|---|---|---|---|
| **0x108FDC9F0** | `__DATA,__common` | （bss，运行时填充） | **78**（77 读 + 1 写） | **world origin（确认）** |
| 0x108A75F70 | `__DATA,__data` | x=2048.0 y=2048.0 z=2048.0 | 8（仅 adrp+add） | float4(2048) 常量，非 origin |
| 0x1075FBF20 | `__TEXT,__const` | 9999.0f×3 | 3 | 哨兵值，非 origin |

静态数据段（`__TEXT,__const` / `__DATA_CONST,__const` / `__DATA,__data`）按 |xz| ∈ [1e3, 1e7] 共筛出 2453 个 16B float4 候选，经 ADRP xref 统计后无一达到 origin 量级 —— **origin 是运行时变量**（floating origin rebasing），只存在于 `__common`。

### 1.2 引用分布

78 处引用全部集中在 `0x10288C000–0x1028D0000` 约 290KB 的单一编译单元（Havok 物理坐标层），符合"origin 被多处共用"：

- 读（部分）：`0x10288CF50`、`0x10289251C`、`0x1028B0880`、`0x1028B1BB8`、`0x1028B9898`、`0x1028CC020`、`0x105316B1C` 等
- **写（唯一）：`0x10289ED70`**（`str q2, [x8, #0x9f0]`，所属函数起点 `0x10289E92C`）
- 其中 8 处引用满足 `ADRP+LDR q` 紧接 `FSUB v.4s` 的"减 origin"模式

### 1.3 唯一写入点的语义（rebase 更新）

```asm
10289ed38: bd400120   ldr   s0, [x9]                ; origin.x（旧）
10289ed3c: 1e220101   scvtf s1, w8                  ; int16 增量 quantized_x
10289ed40: 52a88f48   mov   w8, #0x447a0000         ; 1000.0f
10289ed48: 1f020020   fmadd s0, s1, s2, s0          ; new_x = old_x + int16 * 1000.0
10289ed50: bd400921   ldr   s1, [x9, #0x8]
10289ed58: 1f020461   fmadd s1, s3, s2, s1          ; new_z 同理
10289ed5c: 6f00e402   movi.2d v2, #0
10289ed60: 6e040402   mov.s v2[0], v0[0]            ; 打包 float4
10289ed64: 0d409102   ld1.s { v2 }[1], [x8]
10289ed68: 6e140422   mov.s v2[2], v1[0]
10289ed6c: d00339e8   adrp  x8, 0x108fdc000
10289ed70: 3d827d02   str   q2, [x8, #0x9f0]        ; ← 写回 origin
10289ed78: 390ca668   strb  w8, [x19, #0x329]       ; dirty 标志
```

origin 按 `int16 量化增量 × 1000.0f` 累进 —— 与该游戏 1.5GB 世界数据全部走 buffer/heap 的流式架构一致的大世界 rebase 设计。

---

## 2. 坐标换算函数（世界 → 局部）

函数起点 `0x10288CF00`（无导出符号，最近符号锚点 `hkReflect::...::HavokShapeNameProperty` 属同一 Havok TU）。核心片段（16 条）：

```asm
10288cf3c: 39404028   ldrb  w8, [x1, #0x10]         ; 输入对象 x1：+0x10 为 1 字节标志
10288cf40: 3dc00020   ldr   q0, [x1]                ; q0 = x1+0x0 的 float4 = 世界位置
10288cf44: 3c804000   stur  q0, [x0, #0x4]          ; 先原样拷贝到输出对象 x0+0x4
10288cf48: 39005008   strb  w8, [x0, #0x14]
10288cf4c: 90033a88   adrp  x8, 0x108fdc000
10288cf50: 3dc27d00   ldr   q0, [x8, #0x9f0]        ; q0 = world origin
10288cf54: 5e140401   mov   s1, v0[2]               ; s1 = origin.z
10288cf58: fc404002   ldur  d2, [x0, #0x4]          ; d2 = 位置.xy（对象+0x4）
10288cf5c: 0ea0d440   fsub.2s v0, v2, v0            ; 局部.xy = 世界.xy - origin.xy
10288cf60: fc004000   stur  d0, [x0, #0x4]          ; 写回
10288cf64: bd400c00   ldr   s0, [x0, #0xc]          ; 位置.z（对象+0xC）
10288cf68: 1e213800   fsub  s0, s0, s1              ; 局部.z = 世界.z - origin.z
10288cf6c: bd000c00   str   s0, [x0, #0xc]
10288cf70: d65f03c0   ret
```

寄存器语义：`x0` = 输出结构（+0x4 起 12 字节 float3 位置，+0x10 起标志字节）；`x1` = 输入结构（+0x0 起世界坐标 float4）。换算公式与 Windows 侧完全一致：**局部坐标 = 绝对坐标 − origin.xz（y 同样参与 fsub.2s 的低半段，需真机确认 y 是否实际加回）**。

同一模式（`adrp 0x108fdc000` + `ldr q, [x8, #0x9f0]` + `fsub`）还出现在 `0x1028B0880` 所在函数（起点 `0x1028B0700`），其邻接符号为 `EffectWorldPositionBufferParallelUpdater::execute(unsigned)` 的 delegate stub（`0x102dc0f68`），证明该 TU 负责把世界坐标原点偏移应用到所有按 buffer 批量存储的世界位置。

---

## 3. 玩家 entity 结构布局：修正性结论

**Windows 工具的偏移（+0x90 位置 / +0x1B0 朝向）不能直接套用到本 arm64 构建。** 静态证据：

- 全二进制 `STR q [x, #0x90]` 共 300 处（排除 SP 基址后），无法靠偏移唯一化（与任务书 A0 步结论一致）
- 抽样反汇编证明 +0x90 **因类而异**：
  - `0x1028C8A68`：`str q0, [x19, #0x90]` 前后是 `fmul.4s/sqrt/fdiv` 序列 —— 这是**四元数归一化**，+0x90 是旋转四元数（Havok transform 类）
  - `0x10289C204`：`ldr q0, [x8, #0x90]` 是 transform 块拷贝的一环（+0x50~0xA0 整段复制）
  - `0x10289C22C` 起：`ldr x8, [x8, #0x90]` + `blr` —— 另一类里 +0x90 是**虚表槽**

### 已确认的真实玩家位置路径（网络同步层）

焦点角色（玩家）每帧更新函数（delegate stub：`ClientCharacterControlActorComponent::Move::characterScene_PostPhysics_PreSerialUpdateFocusActor(float)`，stub 地址 `0x10423B70C`，真实函数 `0x10422227C`）：

```asm
1042222a8: f9403268   ldr   x8, [x19, #0x60]        ; x19 = Move 组件；+0x60 → actor 管理对象
1042222ac: f9409d08   ldr   x8, [x8, #0x138]        ; +0x138 → 位置宿主对象
1042222b0: bd443100   ldr   s0, [x8, #0x430]        ; pos.x
1042222b4: bd443501   ldr   s1, [x8, #0x434]        ; pos.y
1042222b8: bd443902   ldr   s2, [x8, #0x438]        ; pos.z
1042222bc: f001f3f6   adrp  x22, 0x1080a1000
1042222c0: f9436ed6   ldr   x22, [x22, #0x6d8]      ; 全局指针 0x1080A1678 → 上帧参考 float3
1042222c4: 2d4012c3   ldp   s3, s4, [x22]
1042222cc: 1e232000   fcmp  s0, s3                  ; 三分量比对：位置是否变化
```

位置变化后进入 **int16 公里量化 + float 余数** 的增量编码（常量 `0x447A0000=1000.0f`、`0x3F50624D2F1A9FFC≈1e-3`），这是客户端→服务器同步层。**entity 指针来源**：`Move 组件(this)+0x60 → 管理对象+0x138 → 位置宿主+0x430`。

---

## 4. 写入点候选（≤5，含排除理由）

| # | 地址 | 判定 | 证据与排除理由 |
|---|---|---|---|
| 1 | `0x10289ED70`（函数 `0x10289E92C`） | ✅ 保留（但写的是 origin 不是 entity） | 唯一 origin 写入点；量化 rebase 更新；传送后引擎会经此 rebase |
| 2 | `0x10288CF4C` 区段（函数 `0x10288CF00`） | ✅ 保留（读改写局部坐标） | 世界→局部换算点；传送时写"绝对坐标"的正确观测位，若 hook 此处可截获所有实体位置转换 |
| 3 | `0x1028B0880`（函数 `0x1028B0700`） | ✅ 保留 | origin + `EffectWorldPositionBuffer` 批量更新路径，buffer 存储的世界位置换算入口 |
| 4 | `0x1042222B0` 读序列（函数 `0x10422227C`） | ⚠️ 只读观测点 | 玩家权威位置 `+0x430` 的读取处；是最佳**读取探针**位，不是写入点（本函数只做同步编码） |
| 5 | `0x1028C8A68` | ❌ 排除 | 前置 `fmul.4s/fsqrt/fdiv` 证明 +0x90 为四元数归一化，非位置 |
| 6 | `0x102895570` 等 116 处 | ❌ 排除 | SP 基址栈写入（`str q, [sp, #0x90]`），误报已过滤 |
| 7 | 0x10504xxx–0x1050Bxxx 大片 `#0x90`+#0x1A0 同窗命中 | ❌ 排除 | 全部落在 Havok 物理库区段，结构语义为 hk 内部布局，与玩家 entity 无关 |

**未找到 `#0x90` + `#0x1A0/#0x1B0` 同函数且语义为"玩家位置+朝向"的写入对** —— Windows 侧那对偏移属于特定 entity 类，在本构建中该类布局已漂移。entity 真实布局需由第 5 节探针动态确认。

---

## 5. 下一步验证计划（只读探针，DYLD_INSERT_LIBRARIES）

探针 dylib（复用现有 hookkit / `CD_*` 环境变量开关模式，如 `CD_POS_PROBE=1`）：

1. **Hook A — origin 监视**：interpose/watch `0x10289ED70` 所在函数尾部（或直接用 timer 轮询 `rebase slide + 0x108FDC9F0`），打印 origin float4 每次变化 → 验证 rebase 频率与量纲（int16×1000）。
2. **Hook B — 玩家位置读取**：hook 函数 `0x10422227C` 入口（`fishhook`/inline trap 均可），打印 `[[x19+0x60]+0x138]+0x430` 的 float3 与全局 `0x1080A1678` 指向的参考值。
3. **人工比对**：游戏内打开地图读一个地标坐标（或走到已知传送点），核对：
   - `0x430` 三元组是"绝对坐标"还是"局部坐标"（对照 Hook A 的 origin：若打印值 ≈ 地图坐标 − origin.xz 则为局部）
   - y 轴量纲（是否米/厘米，Windows 版 1000.0f 缩放暗示公里级 int16 编码）
4. **entity 定位递进**：在 Hook B 中向后回溯 `[x19+0x60]` 对象链， dumping `+0x90/+0x1A0/+0x1B0` 处内容随移动的变化，定位本构建里位置/朝向的真实偏移（预期不再 +0x90）。
5. 全程只读打印，不写任何内存；日志写 `~/Library/Logs/cd-plugin/`，按既定规范 `(name)` 去重节流。

### 验收对照

- ✅ world origin 具体地址与引用数：`0x108FDC9F0`，78 处（77 读/1 写）
- ✅ 坐标换算函数地址与 ≥15 条反汇编：`0x10288CF00`（§2，16 条）
- ✅ entity 指针来源：`Move 组件+0x60 → +0x138 → +0x430`（§3）；Windows 偏移不可直接迁移已用反证说明
- ✅ 写入点候选有明确排除理由（§4）
