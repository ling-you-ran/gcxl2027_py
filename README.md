# gcxl2027_py

**智能分拣装置 · 视觉与分拣流程代码**（工创赛 · 智能分拣赛项）

Radxa ROCK 4D（RK3576）双 USB 相机 → 颜色 + 形状识别 → 坐标计算 → USB CDC 发给 STM32 电控 → 分到 1~6 号储物盒。
上位机（Windows）通过 SSH 驱动板端整轮流程，并弹一个电脑端计分板显示「颜色 + 形状」。

> 现场可用版。TJC 串口屏已不用，结果显示在**电脑端计分板**（`pc/scoreboard.py`）。
> 分类（分盒）只看**颜色**；形状仍然识别并显示。

---

## 1. 一眼看懂

```
        ┌─ 侧视 /dev/video0 ──────────┐
        │ 判颜色，选最靠左下的一件       │
        │ 物块坐标 = 相机位 + side偏移  │
        └──────────────┬──────────────┘
                       │  相机位 = 物块 − CAM_OFFSET
                       ▼
              发 11（仅移动）+ 相机坐标 ── 等 ok ──►
                       │
        ┌─ 俯视 /dev/video2 ──────────┐
        │  取离画面中心最近的一件        │
        │  判形状；相对位置 = top偏移    │
        └──────────────┬──────────────┘
                       │  抓取 = 相机位 + 相对 + TOP_FIX
                       ▼
              发 <1~6>（储物盒）+ 抓取坐标 ── 等 ok ──►  下一件
                       │
                     结束：发 0（分类完成）→ 11 0 0 回原点
```

每一件开始前，如果机器不在原点，先发 `11 0 0` 回观察位
（夹完一件后机器停在储物盒那边，侧视看到的是盒子而不是托盘）。

---

## 2. 硬件

| 部件 | 说明 |
|---|---|
| 主控 | Radxa ROCK 4D（RK3576），Debian 12，内核 6.1.84 |
| 板端目录 | `/home/radxa/sorting`（登录 `radxa` / `radxa`） |
| 侧视相机 | USB `/dev/video0`，倾斜装，看整个托盘并判颜色 |
| 俯视相机 | USB `/dev/video2`，装在夹爪上，竖直向下，判形状并出相对位置 |
| 电控 | STM32 USB CDC，`/dev/ttyACM0`，115200 8N1，收完回 `ok\n` |
| 屏幕 | TJC 480×272，`/dev/ttyS7` @ 9600（PIN_16=TX / PIN_18=RX）。**现在不用** |
| 网络 | 电脑和板子同一个 WiFi/热点，SSH 22 端口 |

> 两个相机的设备号**插拔/重启后可能互换**。判断：侧视看到整个托盘（多件），俯视是近景。
> 反了就把 `board/cameras.json` 里 `side` / `top` 对调。

### 相机配置 `board/cameras.json`

```json
{
  "side": "/dev/video0",
  "top": "/dev/video2",
  "side_exp": 160,
  "top_exp": 500,
  "wb": 3600
}
```

- `side_exp` 只是自动曝光的**初值**：侧视抓图用闭环自动曝光（`camset.grab_auto(target=95)`），
  现场光照从灰度 32 到 150 都出现过，固定曝光会把颜色阈值打乱。
- `top_exp` 俯视固定 500。
- `wb` 白平衡 3600。

---

## 3. 目录

```
gcxl2027_py/
├─ README.md                 ← 本文件
├─ requirements.txt
├─ .gitignore
├─ board/                    ← 板端（Radxa ROCK 4D 上运行）
│   ├─ flow_run.py           主流程（单件状态机）+ 命令行入口
│   ├─ views.py              侧视 / 俯视扫描、排序、归一化
│   ├─ recognize.py          颜色掩膜后处理：过滤、托盘色、拆粘连、合并
│   ├─ color_rules.py        7 种颜色的 HSV 规则（唯一真源）
│   ├─ spec.py               颜色 / 形状枚举、中文名、编号
│   ├─ shape_geom.py         侧视形状（锥/柱锥度）+ 两视融合 fuse()
│   ├─ shape_poly.py         俯视形状（高斯平滑 + 顶点数）
│   ├─ mapper.py             像素 ↔ 机械坐标（side_map / top_map）、排序
│   ├─ camset.py             抓帧、相机设置、自动曝光
│   ├─ binplan.py            分盒分配（bins.json 持久化）
│   ├─ proto.py              指令码常量
│   ├─ cdc_pos.py            15 字节帧打包 / 解析
│   ├─ top_split.py          按距离变换峰顶拆粘连
│   ├─ split_oversize.py     按尺寸上限拆框
│   ├─ tray_frame.py         托盘定位工具
│   ├─ hmi.py screen_art.py glyphs.json art/   TJC 屏驱动（可选，默认不用）
│   ├─ send_mode.py          单独发一帧：python3 send_mode.py 11 0 0
│   ├─ listen.py             发一帧并监听回包
│   ├─ coord.py dual_cam.py  早期工具（保留）
│   ├─ cameras.json          相机 / 曝光 / 白平衡
│   ├─ side_map.json         侧视四点透视标定
│   └─ top_map.json          俯视仿射标定
├─ pc/                       ← 上位机（Windows）
│   ├─ run_flow.py           入口：SFTP 上传板端代码 → SSH 跑 flow_run.py → 读日志
│   ├─ scoreboard.py         电脑端计分板（tkinter 置顶小窗）
│   ├─ net.py                找板子 / 切热点 Linght
│   ├─ send_cmd.py           手动指令终端（常驻串口）
│   ├─ board.txt.example     板子 IP 示例（board.txt 由程序自动生成，不入库）
│   ├─ 全流程.bat 单次.bat 发送指令.bat 切热点.bat   双击即可
├─ calib/
│   ├─ calib_side_120.py     重建 side_map.json（四角 120 mm 透视）
│   └─ verify_calib.py       看四角映射 + 实时抓一帧统计
└─ docs/
    ├─ RULES.md              赛题约束 + 现场约定（定稿）
    ├─ CALIBRATION.md        标定详解
    └─ TROUBLESHOOTING.md    排障记录（踩过的坑）
```

---

## 4. 安装

### 板端（Radxa ROCK 4D · Debian 12）

```bash
sudo apt install -y python3-opencv python3-numpy python3-serial
# 用户需要在 dialout / video 组
sudo usermod -aG dialout,video radxa
```

### 上位机（Windows）

```bash
python -m pip install -r requirements.txt     # 只有 paramiko
```

`tkinter` 是 Windows 自带 Python 的标准库，不用装。Python 3.10+ 均可（3.11 / 3.13 试过）。

---

## 5. 运行

```bash
cd pc

python run_flow.py loop --send --home     # 全流程：一直处理到没有物料
python run_flow.py once --send --home     # 单件：处理一件就停
```

或者双击 `pc/全流程.bat` / `pc/单次.bat`（内容一样）。

执行顺序：

1. 读 `pc/board.txt` 里的 IP（没有/不通就扫本机 /24 网段，认 `hostname` 以 `rock-4d` 开头的机器）
2. 经 SFTP 把 `board/` 的运行文件传到板子 `/home/radxa/sorting`
3. 先发 `11 0 0` 回原点
4. SSH 运行 `python3 flow_run.py --loop --send --pos-x 0 --pos-y 0`
5. 逐行读板端 stdout → 解析 → 更新电脑端计分板
6. 结束回到原点

### 参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--send` | off | 真发串口给电控。**不加就只是干跑**（只打印帧） |
| `--home` | on | 先回原点 11 0 0（默认就开） |
| `--no-home` | — | 不先回原点（纯干跑时加） |
| `--no-show` | — | 不弹电脑端计分板 |
| `--hmi` | off | 让板端刷 TJC 串口屏（默认不刷） |
| `--preview-bin` | — | 跑到发盒号之前停下，只打印帧 |
| `--hotspot` | — | 先强制切到热点 Linght 再找板子 |
| `--pos-x N` / `--pos-y N` | 0 0 | 机位初值（发给板端 `flow_run.py`） |
| `--ok-timeout N` | 20 | 等电控回 ok 的秒数 |

> ⚠️ 不加 `--send` 是干跑，但 `--home` 默认开着时**仍会真发回原点**。
> 纯干跑用：`python run_flow.py once --no-home`。

### 电脑端计分板

`pc/scoreboard.py` 的 tkinter 置顶小窗，逐行解析板端日志：

```
        第 1 件
  颜色          形状
   绿          六棱柱
      → 储物盒 5
   此类第 1 件   共 3 件
```

解析的日志模式：

- `==== 第 N 件 ====` → 序号 N
- `归到 储物盒5（绿 / 六棱柱）` → 颜色、形状、盒号

### 手动发指令（`pc/send_cmd.py`）

```bash
python send_cmd.py             # 常驻窗口
```

输入格式：`指令 x y`，例如：

```
11 147.2 88     仅移动
1  147.2 88     储物盒1
-1 0 0          错误
0  0 0          分类完成
```

直接回车 = 重发上一条；`l` 监听回包 3 秒；`s` 查看状态；`?` 帮助；`q` 退出。

### 网络助手（`pc/net.py`）

```bash
python net.py status    # 看当前无线网络、本机 IP、板子通不通
python net.py find      # 找板子（已知地址 → 扫本机 /24 → 找不到切热点）
python net.py join      # 切热点 Linght
```

- `net.py` 里的热点默认值：SSID `Linght`，密码 `576981268`（要改就改文件顶部）。
- 切 WiFi 需要**管理员权限**；`pc/切热点.bat` 会自动请求提权。
- Windows 还要打开「设置 → 隐私 → 位置」，否则 `netsh wlan` 查不到无线信息。
- 板子上另装了 `net-fallback.service`（在板端 `/etc/systemd/system/`），
  网关连续 3 次 ping 不通会自动 `nmcli connection up Linght` —— 不在本仓库里。

### 停止

```bash
ssh radxa@<板子IP> "pkill -f flow_run"
```

如果日志里 `抓帧失败` 但相机没问题，多半是上一次被打断后残留进程占着相机：
`pkill -f flow_run` 后相机就释放了。

---

## 6. 单件时序（`flow_run.py` 的 `Runner.step`）

```
[0] 不在原点 → 发 11 0 0 回观察位 → 等 ok
[1] 侧视抓图 → 颜色掩膜 → 过滤 → 按「先左后右、先下后上」排序
     ├ 先跳过最左边一列（x 小于全场最小值 +15mm 的）
     ├ 再跳过夹失败过的位子（25mm 内）
     └ 取剩下第一个
[2] 发 11 + 相机坐标 → 等 ok
    相机位 = 物块 − CAM_OFFSET + CAM_FIX（< 0 钳到 0）
[3] 俯视抓图 → 取离画面中心最近的一件 → 相对位置 = top 偏移 + TOP_FIX
[4] 抓取坐标：
     |俯视 − 侧视| > FUSE_MAX_MM(12) → 用侧视坐标
     否则 → 用俯视
     然后 y += Y_OFFSET（当前 0）
     y < GRAB_Y_MIN(49) → 钳到 49
[5] 分盒（只看颜色，从 6 号往下）→ 发 <1~6> + 抓取坐标 → 等 ok
[6] 显示（电脑端计分板；`--hmi` 才刷 TJC）
[7] 等 ok → 下一件
```

每轮之后会用**同类数量是否减少**来发现「夹空了」：

```
注意：GREEN 数量没减少（3 -> 3），上一件没夹走
记下夹失败的位子 (x, y)，下一轮跳过
```

### 退出

- 循环到 `MAX_ROUNDS=20` 轮、或侧视看不到物料 → 发 `0`（分类完成）→ 发 `11 0 0` 回原点。
- 中间出错（等 ok 超时 / 抓帧失败）→ 本次停止，也会回原点。

---

## 7. 通信协议（STM32 · USB CDC）

```
帧  AA 55 | mode int32 LE | x float32 LE | y float32 LE | xor
    2 字节  |   4 字节      |   4 字节      |   4 字节      | 1 字节
xor = 中间 12 个字节逐字节异或
整帧 15 字节
```

| mode | 含义 |
|---|---|
| 1 ~ 6 | 储物盒 1~6 |
| 11 | 仅移动（只走过去，不分拣） |
| 0 | 分类完成 |
| -1 | 错误（没有空盒 / 识别不出） |

回包：STM32 回 ASCII `ok\n`（`6f 6b 0a`）。**必须等 ok 才能拍下一张**。

帧的打包实现在 `board/cdc_pos.py`：`build_frame(mode, x, y)`；`parse_frame(buf)` 可用来校对。

---

## 8. 识别

### 8.1 颜色 —— 现场只有 7 种

`board/color_rules.py` 的 `ACTIVE` 列表就是参与的 7 类（其余规则保留定义但不启用）：

```
WHITE 白   YELLOW 黄   GREEN 绿   DARKBLUE 深蓝   RED 红   GRAY 灰   BLACK 黑
```

HSV 阈值（OpenCV 的 H 0~179）：

| 颜色 | H | S | V |
|---|---|---|---|
| RED | 0~8 或 172~179 | ≥120 | ≥60 |
| YELLOW | 12~42 | 60~255 | ≥150 |
| GREEN | 35~92 | ≥90 | ≥45 |
| DARKBLUE | 90~148 | ≥110 | ≥20 |
| WHITE | — | ≤45 | ≥225 |
| GRAY | — | 45~95 | 105~199 |
| BLACK | — | ≤95 | ≤55 |

几条现场踩出来的硬规则（改阈值前先读）：

- **托盘色每个帧现学**（`recognize.tray_color`），和托盘色差 < `TRAY_DH=12` / `TRAY_DS=40` 的块直接丢。
  影子是托盘的暗版本（色相不变），会被这条吃掉。
- `WHITE` **不受**托盘色判据：白纸托盘和白色物料本来就像；托盘本身面积巨大被 max_area 挡掉。
- 同色粘连用距离变换峰顶拆；两块**只有缝隙 ≤3 像素（紧贴）才合并**，否则相邻两件会合成一个质心。
- 填充度下限：彩色 0.40 / 灰 0.65 / 白 0.75 / 黑 0.72。
- 贴边剔除只剔左、右、下三边，**顶边放行**（托盘上沿常超出画面）。
- 单件面积上限 40000 px。

### 8.2 形状 —— 两路结合

| | 侧视 | 俯视 |
|---|---|---|
| 作用 | 判锥 / 柱（锥度） | 数边（3/4/5/6 边形） |
| 方法 | `shape_geom.classify(side_mask=…)` | `shape_poly.classify_top(mask)` |
| 说明 | 侧视斜看，只判「是不是锥」 | 俯视正对，数底边最准 |

```
顶视给边数（HEX_PRISM=六棱柱, CUBE=正方体, TRI_PRISM=三棱柱, …）
侧视给锥/柱
交集 → shape_geom.fuse()
```

俯视形状做法：`GaussianBlur(mask,(25,25),0)` 大核平滑（植绒边缘毛刺是噪声来源，这一步是关键）
→ 轮廓顶点数 → 「顶点数 − 1 = 棱柱边数」。

**前提：物块要在俯视画面中心附近**（`CAM_OFFSET` 就是为此设的）。位置偏了看到的是侧面，
形状会跳。若不稳：看 `CAM_OFFSET`、看 `TOP_FIX`、看物料是不是在画面正中。

### 8.3 两个方位词

- 侧视排序：**先左后右，先下后上** → `mapper.order_side`，`(round(u,3), round(v,3))`
- 俯视排序：**先下后上，先右后左** → `mapper.order_top`，`(round(v,3), -round(u,3))`
- 但俯视实际取的是「离画面中心最近」那件（相机已经对准目标），排序只兜底。

---

## 9. 坐标

```
物块坐标（侧视） = 相机当前位置 + side_map.offset(像素) + SIDE_FIX

相机坐标 = 物块坐标 − CAM_OFFSET + CAM_FIX     （< 0 钳到 0）

相对位置（俯视） = top_map.offset(像素) + TOP_FIX
抓取坐标 = 相机坐标 + 相对位置
        → y += Y_OFFSET → y < GRAB_Y_MIN 则钳到 GRAB_Y_MIN
```

`side_map.json` 是四点透视（物块中心间距 **120 mm** 的方格）：

| | 像素 (x, y) | 机械坐标 (mm) |
|---|---|---|
| 左下 | (123, 281) | (77.0, 42.8) |
| 左上 | (161, 42) | (77.0, 162.8) |
| 右上 | (451, 40) | (197.0, 162.8) |
| 右下 | (494, 263) | (197.0, 42.8) |

```
H = [[ 0.389164   0.157345    9.5350 ]
     [ -0.032452  -0.465915  191.3965 ]
     [ -0.000171   0.001213    1.0000 ]]
```

`top_map.json` 是四个样本解出的仿射 `M`（`x,y` 各一行）。
**俯视在 x 方向退化过、精度不如侧视**；所以有互校：两路差 > `FUSE_MAX_MM=12` 就用侧视。
（历史上俯视相对位置 y 偏大 13~15 mm，曾用 `TOP_FIX` 的 x +5 临时拉过。）

### 参数（`board/flow_run.py` 顶部）

```python
CAM_OFFSET      = (40.17, 38.20)   # 相机 = 物块 − 这个（相机停在物块正上方）
SIDE_FIX        = (0.0, 0.0)       # 侧视物块坐标修正
CAM_FIX         = (0.0, 0.0)       # 相机位修正
TOP_FIX         = (5.0, 0.0)       # 俯视相对位置修正
GRAB_FROM_SIDE  = False            # True: 抓取坐标直接用侧视
GRAB_Y_MIN      = 49.0             # 抓取 y 下限
FUSE_MAX_MM     = 12.0             # 两路相差超过 → 用侧视
TOP_VOTE_FRAMES = 1                # 俯视多帧投票（1=单帧）
Y_OFFSET        = 0.0              # 限位器平移，只加在抓取坐标
OK_TIMEOUT      = 20.0             # 等 ok 的秒数
MAX_ROUNDS      = 20               # 全流程最多轮数
SANE_LO, SANE_HI = -30.0, 300.0    # 俯视算出坐标的合理范围（超出就不要）
```

---

## 10. 分盒

`board/flow_run.py` 的 `_bin_key(obj)`：

```python
def _bin_key(obj):
    # 分类只看颜色（快上场，简化：形状不参与分类）
    return spec.norm_color(obj.get("color", "UNKNOWN"))
```

- `binplan.BinAllocator(max_bins=6, key_fn=_bin_key, from_high=True)`
- 第一类 → 盒 **6**，第二类 → 盒 5，依次往下（`from_high=True`）
- 同一类永远同一个盒；分配表写 `bins.json`（板端目录下），**跨次运行保持**
- 盒用完 → 发 `-1`（错误）
- 想按「颜色+形状」分类：把 `_bin_key` 改成 `"%s/%s" % (color, shape)` 即可
  （`binplan.color_shape_class` 就是这个）

运行前想重置分盒：删板上的 `bins.json` 即可（`rm /home/radxa/sorting/bins.json`）。

---

## 11. 运行时产生的文件（都在板端 `/home/radxa/sorting/`）

| 文件 | 内容 |
|---|---|
| `bins.json` | 分盒表。删掉 = 重置从盒6开始 |
| `state.json` | 当前件 / 汇总，电脑端 `pc_view.py` 曾用它 |
| `top_samples.json` | 每次俯视的 (相机位, 像素) 样本，留着重解标定 |
| `shots/*.jpg` | 每次抓图（`HHMMSS_0_side.jpg` / `_top.jpg`），事后核对 |

`.gitignore` 已把这些运行产物排除在外。

---

## 12. 标定

见 `docs/CALIBRATION.md`。快速说：

```bash
python calib/calib_side_120.py     # 用四角 120 mm 重建 board/side_map.json
python calib/verify_calib.py      # 打印四角误差 + 实时抓一帧
```

- 侧视：4 点单应（四角像素 → 120×120 mm 方格），四角误差 0。
- 俯视：4 点仿射（见 top_map.json），精度一般，主要用来数形状。
- 重新标定：改 `calib_side_120.py` 里的四角像素 / 机械坐标即可。
- 相机角色：改 `board/cameras.json`。
- 曝光：侧视自动；俯视 `top_exp`。

---

## 13. 排障

见 `docs/TROUBLESHOOTING.md`。最常见的三条：

1. **找不到板子** → 电脑和板子是不是同一个 WiFi；`pc/board.txt` 的 IP 对不对；试 `--hotspot`。
2. **侧视 0 件** → 光照/曝光（侧视已自动曝光）；相机角色是不是反了（看 `cameras.json`）。
3. **抓帧失败** → 残留进程占着相机：`ssh radxa@IP "pkill -f flow_run"`。

---

## 14. 已知限制

- 分类只看颜色（现场最后决定）；形状虽然识别并显示，但不参与分盒。
- 俯视标定精度不如侧视；两路差超过 12 mm 就退回侧视。
- 最左边一列不抓、夹空的位子会跳过（现场策略）。
- TJC 屏幕驱动保留但默认不用（整屏刷新 6~8 秒，9600 波特率）。
- `cameras.json` 的设备号可能因插拔互换，每次换线要确认。
- `pc/net.py` 里有热点 SSID/密码、`pc/run_flow.py` 里有板子默认账号密码，
  **传到公开 GitHub 之前请按需要改掉**。

---

## 15. 参考

- `docs/RULES.md` —— 赛题约束 + 现场约定（定稿版）
- `docs/CALIBRATION.md` —— 标定细节、脚本用法
- `docs/TROUBLESHOOTING.md` —— 调试记录、踩过的坑
- 原 `spec.md`（PPT 规格，不在本仓库）
