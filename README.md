# Coating Path Generator / 涂胶路线生成器

> 硅脂涂敷路径生成器 GUI（Tkinter 版 v2.0）— 为汇川 IR 系列机械臂生成涂胶子程序

一个 Windows 桌面工具：加载工件照片、描边定义涂敷区域、设置螺钉孔避让参数，一键生成汇川 IR 机器人可用的 `.pro` 子程序。

- **无需重型 GUI 依赖**：纯 Python 标准库 Tkinter（仅需 matplotlib / numpy / Pillow）
- **单文件 EXE**：PyInstaller 打包，约 97MB，无终端窗口，开箱即用

![界面标注截图](docs/screenshot-annotated.png)

> 界面标注：① 区域定义　② 涂敷参数　③ 填充策略　④ Z 轴高度　⑤ 画布（图像+区域+路径+标定）　⑥ 统计信息栏　⑦ 工具栏　⑧ 程序预览

---

## 功能特性

- **任意区域定义**：图像描边 / 顶点坐标表格 / 参数化模板 / CSV 导入
- **三种填充策略**：蛇形（Zigzag）、回型（Spiral）、混合（Hybrid）
- **螺钉孔避让**：圆形孔参数化避让，支持 SKIP（断点跳过）/ DETOUR（边缘绕行）
- **两步标定**：图像像素坐标 → 真实 mm 坐标自动转换，标定数据持久化（`{图片名}.calib.json`）
- **实时预览**：路径叠加在图片上显示（涂敷线 + 空移虚线），含覆盖率统计
- **撤销/重做**：快照式撤销栈（最多 50 步）
- **一键输出**：生成汇川 IR 机器人 `.pro` 子程序（VRC V4R24 / 语言版本 S4.24）

---

## 快速开始

### 方式一：直接下载 EXE（推荐）

前往 [Releases](../../releases) 下载 `CoatingPathGenerator_Tk.exe`，双击运行即可。

### 方式二：从源码运行

```bash
pip install -r requirements.txt
python main_gui_tkinter.py
```

环境要求：Python 3.10+（已验证 3.14），Windows 系统。

---

## 使用流程

```
加载图片 → 标定（原点 + X+ 方向）→ 描边/孔洞标点
→ 配置参数 → 实时预览（路径叠加在图片上）→ 生成程序
```

### 界面布局

```
┌─────────────────┬───────────────────────────────┐
│ 左：配置面板     │ 右：Canvas（图片 + 路径叠加）  │
│ ─────────────── │ ───────────────────────────── │
│ 区域定义         │ [图像 + 涂敷橙线 + 空移虚线]    │
│ 涂敷参数         │                               │
│ 填充策略         │ 统计信息栏                     │
│ Z轴高度          │ [撤销] [描边/孔洞/标定/平移]    │
│ 螺钉孔           │ [刷新预览] [生成程序]           │
│  ├ 安全边距      │ ▶ 展开程序预览                  │
│  └ 避让策略      │                               │
│ 工艺参数         │                               │
└─────────────────┴───────────────────────────────┘
```

### 填充模式

| 模式 | 算法 | 特点 |
|------|------|------|
| 蛇形填充 (Zigzag) | 等距平行线 + 蛇形排序 | 一笔画完，段间不抬升，仅 1 次抬升 |
| 回型填充 (Spiral) | 逐层向内偏移 | 每层间抬升，遇面积翻转终止 |
| 混合填充 (Hybrid) | 外圈 2 层回型 + 内圈蛇形 | 外部轮廓清晰 + 内部高效填充 |

### 孔避让策略

| 策略 | 行为 | 适用场景 |
|------|------|----------|
| SKIP（断点跳过） | 遇孔抬升 → 空移 → 下降 | 默认，通用 |
| DETOUR（边缘绕行） | 蛇形转角遇孔时三角绕行，不抬升 | 蛇形填充 + 需一笔画完 |
| OFFSET（路径偏移） | 暂同 SKIP | 预留 |

### 两步标定（X/Y 轴互相垂直）

1. 切换到「标定」模式，点击图片上的原点 → 显示蓝色十字 `O(0,0)`
2. 点击 X+ 方向点 → 弹窗输入该点 X 距离 (mm) → 自动计算 Y 轴（X 逆时针 90°）
3. 标定后所有描边/孔洞坐标**自动转为 mm**，写入表格

标定数据保存为 `{图片名}.calib.json`，下次加载同一图片自动恢复。

---

## 输出程序

生成汇川 IR 机器人子程序 `.pro`（默认文件名 `Sub80_Coating.pro`，UTF-8 无 BOM + CRLF，与示教器导出的程序文件一致），同时提供 **1 个由示教器调用的交接子程序**：起步置位 `ro_Busy`，结束置位 `ro_SubDoneNumber`。

### 生成示例

```
ProgramInfo
    Version = "S4.24"
    VRC = "V4R24"
    Time = "2026/12/17 18:53:16"
    RobotName = "IR-R11-90S5-A1D_01740707"
EndProgramInfo
#========================================
# 硅脂涂敷程序 - 自动生成 (CoatingPathGenerator Tkinter v2.0)
# By 王瑞祥
# 路径模式: snake | 避让策略: skip | 填充角度: 0°
# 条宽: 3 mm | 间距: 5 mm | 涂敷速度: 3 mm/s
# 涂敷高度: -1.5 mm | 接近高度: 2 mm | 安全高度: 10 mm
# 涂敷点位: 33 个 (LP[100] ~ LP[132])
# 子程序号: 80 (与 PLC RobotFB 下发的 SubNum 对应)
# 使用方法: 另存为 Sub80_Coating.pro, 拷入机器人工程, 在 main.pro 中:
#   Include "Sub80_Coating.pro";
#   If ri_SubNumber == 80
#       If ri_SubStart==ON
#           Sub80_Coating.func1( );
# 注意:
#   1. 胶阀信号 GlueValve_WP 为占位名, 请替换为现场实际输出信号
#   2. 点位姿态 (Rx,Ry,Rz) = 180,0,0 为占位值, 需按实际工具姿态修正
#   3. 首次运行请低速空跑确认安全后再实际涂胶
#========================================
LP[100] = 0.000000, 0.000000, 10.000000, 180.000000, 0.000000, 0.000000; -1, -1, -1, 0;0.000000, 0.000000, 0.000000, 0.000000, 0.000000, 0.000000;Name = LP_Coat_001;
LP[101] = 5.500000, 3.000000, 10.000000, 180.000000, 0.000000, 0.000000; -1, -1, -1, 0;0.000000, 0.000000, 0.000000, 0.000000, 0.000000, 0.000000;Name = LP_Coat_002;
... (全部涂敷点位)
Func func1()
    #发送Busy信号
    Set ro_Busy,ON;
    #关闭胶阀
    Set GlueValve_WP,OFF;

    Movl LP_Coat_001,V[100],Z[0],Tool[0],Wobj[0];#移动到安全高度
    Movl LP_Coat_002,V[100],Z[0],Tool[0],Wobj[0];#空移到段起点上方
    Movl LP_Coat_003,V[50],Fine,Tool[0],Wobj[0];#接近段起点-慢速接近
    Movl LP_Coat_004,V[50],Fine,Tool[0],Wobj[0];#接近段起点-到达涂敷高度
    #打开胶阀
    Set GlueValve_WP,ON;
    Delay T[0.5];#预压延时
    Movl LP_Coat_005,V[3],Fine,Tool[0],Wobj[0];#涂敷段起点
    Movl LP_Coat_006,V[3],Fine,Tool[0],Wobj[0];#涂敷段终点
    Movl LP_Coat_007,V[3],Fine,Tool[0],Wobj[0];#蛇形转角
    ...
    #关闭胶阀
    Set GlueValve_WP,OFF;
    Delay T[0.3];#收胶延时
    Movl LP_Coat_031,V[50],Fine,Tool[0],Wobj[0];#涂敷完成，抬升-慢速抬升
    Movl LP_Coat_032,V[50],Fine,Tool[0],Wobj[0];#涂敷完成，抬升-回到安全高度
    Movl LP_Coat_033,V[100],Z[0],Tool[0],Wobj[0];#回到安全位置

    #程序结束 - 确保胶阀关闭
    Set GlueValve_WP,OFF;
    #如需回原点, 取消下行注释
    #Movj P_Home,V[100],Z[0],Tool[0],Wobj[0];
    #复位Busy信号
    Set ro_Busy,OFF;
    #置位机器人完成程序号
    ro_SubDoneNumber=80;
EndFunc;
```

### 指令对照

| 指令 | 含义 |
|------|------|
| `ProgramInfo ... EndProgramInfo` | 程序头：语言版本 `S4.24` / 控制器版本 `V4R24` / 生成时间 / 机器人型号序列号 |
| `LP[n] = x,y,z,Rx,Ry,Rz; 配置; 附加; Name = ...;` | 局部点位定义（mm / 度），文件内可直接用于 Movl/Movj |
| `Movl 点位,V[速度],Z[过渡]/Fine,Tool[0],Wobj[0];` | 直线运动；`Fine` = 精确到位，`Z[n]`/`Z[CP]` = 过渡区 |
| `Movj 点位,V[速度],Z[过渡],Tool[0],Wobj[0];` | 关节运动（示例中 `P_Home` 用 Movj；本项目涂敷路径统一用 Movl） |
| `Set 信号,ON/OFF;` | 置位输出信号（胶阀、Busy 等） |
| `Delay T[秒];` | 延时（预压出胶 / 收胶） |
| `ro_Busy` / `ro_SubDoneNumber` | 与 PLC `RobotFB` 的交接握手：`Set ro_Busy,ON` 起步，结束 `ro_SubDoneNumber=N` + `ro_Busy OFF` |
| `ri_SubNumber` / `ri_SubStart` | PLC 下发的子程序号 / 启动信号，由 `main.pro` 循环分发 |

### 上机前必改

1. **胶阀信号名**：`GlueValve_WP` 为占位名，替换为现场实际输出信号（参照现场命名，如 `CyVacuum_WP` 风格）
2. **点位姿态**：`Rx,Ry,Rz = 180,0,0` 为占位值，示教时按实际工具姿态修正
3. **速度**：`V[3]` 等数字即速度值（mm/s）；`V[100]`/`V[50]` 为快移/慢移占位，按现场速度表确认
4. **子程序号**：默认 80，需与 PLC `RobotFB` 下发的 `SubNum` 一致（改 `InovanceProgramGenerator.SUBPROGRAM_NUM`）
5. **机器人名**：`RobotName` 字段按示教器显示修改
6. **LP 起始编号**：默认从 `LP[100]` 起（避开工程已有 0~99），冲突时改 `LP_START`
7. **首次运行**：低速空跑确认无干涉后再实际涂胶；回原点行已注释，按需取消

### 注意事项

- 标定应在描边之前完成，否则已有顶点坐标含义不一致
- Canvas 中键（滚轮按下）拖拽可平移；滚轮缩放
- 回型填充会在面积翻转时自动终止
- DETOUR 策略仅对蛇形转角生效，螺旋/混合的回型段不受影响

---

## 打包为 EXE

双击 `build.bat`，或手动执行：

```bash
pip install matplotlib numpy pillow pyinstaller
python -m PyInstaller --onefile --noconsole --name CoatingPathGenerator_Tk \
    --hidden-import matplotlib.backends.backend_tkagg \
    --hidden-import PIL._tkinter_finder \
    --hidden-import tkinter \
    --hidden-import tkinter.ttk \
    --hidden-import tkinter.filedialog \
    --hidden-import tkinter.messagebox \
    --hidden-import tkinter.simpledialog \
    main_gui_tkinter.py
```

产物位于 `dist/CoatingPathGenerator_Tk.exe`。

---

## 项目结构

```
├── main_gui_tkinter.py     # 主程序 — Tkinter 版 v2.0（2207 行）
├── legacy/
│   └── main_gui_v2.py      # 旧版 PyQt5 实现（1433 行，已停止维护）
├── requirements.txt        # pip 依赖
├── build.bat               # Windows 打包脚本
├── LICENSE                 # MIT
└── .gitignore
```

---

## 算法说明

### 多边形填充

1. 将多边形向内偏移（边界边距 + 半条带宽）
2. 生成等距平行线（给定角度方向）
3. 线与多边形求交，得到有效涂敷段
4. 蛇形排序：相邻行反向连接
5. 孔避让：检测冲突并拆分/绕行

### 回型填充

1. 沿当前多边形轮廓涂敷一圈
2. 向内偏移（间距距离）
3. 重复直到区域填满或面积翻转
4. 处理孔避让

### 坐标系

- 原点：标定用户定义点（或图像左上角）
- X 轴：向右为正
- Y 轴：向下为正
- Z 轴：向下为负（下压）

---

## 关于旧版 PyQt5 实现

`legacy/main_gui_v2.py` 为最初的 PyQt5 版本，功能等价但依赖较重且打包体积大。
v2.0 起主程序已完整移植到 Tkinter，旧版仅作参考保留。

> 注：旧版输出的是伪代码风格文本（已废弃）；当前版本输出汇川 IR 机器人 `.pro` 子程序，见上文「输出程序」。

---

## License

[MIT](LICENSE) © 2026 王瑞祥 (RayWang1996)
