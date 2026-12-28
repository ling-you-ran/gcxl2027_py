# 排障记录

## 1. 相机

### 相机角色换了（side/top 反了）

USB 插拔或重启后 `/dev/video0` 和 `/dev/video2` 可能互换。

- 看画面：**侧视**是整个托盘（多件）；**俯视**是近景（单件）。
- 改 `board/cameras.json` 的 `side` / `top` 对调。
- 之前见过日志：`侧视 /dev/video0  俯视 /dev/video2`（对） vs
  `侧视 /dev/video2  俯视 /dev/video0`（反了 → 侧视看到的是近景，识别 0 件）。

### 抓帧失败（相机被占）

```
抓帧失败
```

`fuser -v /dev/video0 /dev/video2` 看是不是有残留的 `python3 flow_run.py`。
上次中断（Ctrl-C / kill）之后进程可能还在。处理：

```bash
pkill -f flow_run
```

如果还不行：`ls /dev/video*` 看设备在不在；`lsusb | grep -i camera` 看两个相机是否都识别到。
之前有一回 USB 相机掉线，只剩一个设备，重插恢复。

### 侧视识别 0 件

- 灯光过曝 → 侧视已改**闭环自动曝光**（`grab_auto`）；若仍 0 件，用 `verify_calib.py` 抓一张看颜色。
- 相机不在观察位 → 每件开始前会发 `11 0 0` 回观察位；干跑没有真正回位的话，画面就可能是别的。
- 颜色阈值（`color_rules.py`）和现场物料不搭 → 调 `ACTIVE` / `RULES`。
- 托盘色判据（`TRAY_DH=12, TRAY_DS=40`）太宽 → 把物料一起丢；`WHITE` 已豁免。

### 侧视看到「深蓝」误报（空盘时）

空托盘时画面左上角暗边框被判成「深蓝」映射到 (46.9, 171.7) —— 托盘外。
已加 `mapper.in_tray()` 在 `views.scan_side` 里过滤（外扩 15 mm）。

---

## 2. 抓取 / 坐标

### 「同类数量没减少」→ 夹空

日志：

```
注意：DARKBLUE 数量没减少（3 -> 3），上一件没夹走
记下夹失败的位子 (85.3, 143.5)，下一轮跳过
跳过 1 个夹失败的位子，先抓别的
```

这是自动机制：把上一件发过的坐标 (x,y) 记进 `bad_spots`，
下一轮选件跳过 25 mm 内的。日志的 `done` 也会 -1。

### 最左边一列不抓

用户要求「最左边一列不要」「先抓别的」：
选件时 `x < xmin + 15 mm` 的整列跳过。若跳完没有候选，仍退回去抓。

### 俯视 / 侧视相差 > 12 mm

```
俯视与侧视差 13.5mm 超过 12，改用侧视 (85.33, 143.51)
```

规则：差 > `FUSE_MAX_MM=12` 用侧视；否则采信俯视。
历史上俯视相对位置 y 偏大 13~15 mm → 一直回退侧视。`TOP_FIX=(5.0,0.0)` 是给俯视 x 补的。

### 相机 y / x 被钳到 0

`flow_run.step` 里 相机坐标 < 0 → 钳 0（机器不能走负，会撞限位）。
如果物块在 y < CAM_OFFSET.y（当前 38.2）的地方，`相机 y = 物块 y − 38.2` 会算出负 → 被钳。
这是当时的一个坑。

---

## 3. 屏幕（TJC，已不用）

结论：**屏幕不管了，结果挂电脑上**（`pc/scoreboard.py`）。
下面这些是当年查到的，留个记录：

- 屏幕在 `/dev/ttyS7` @ 9600（PIN_16=TX, PIN_18=RX），不是 ttyS0。
  `ttyS0`=UART0 是 `uart0m0` 的 GPIO0_D4/D5；当时看错了。
- 屏幕每收到一个 `FF FF FF` 之后会**吞掉下一条指令的第一个字节** →
  `hmi.cmd()` 每条前面补一个 `x`。
- `baud=` 改不动它的波特率（试过 `baud=6` 枚举 / 数值 / save / rest），一直 9600。
- 9600 下整屏重绘要 6~8 秒（6~8 KB），刷屏会写超时（已把 `write_timeout` 放大到 40s）。
- UART 调试的捷径：`sudo cat /proc/tty/driver/serial` 看每路 `tx/rx` 计数；
  短接 TX/RX 回环看 rx 是否涨；用 `stty -F /dev/ttySx 115200 raw`；
  `lsusb` 看相机；`dmesg | grep tty`。

---

## 4. 网络 / 连接

- 板子和电脑必须同一 WiFi。之前换过网络 → `192.168.1.x` → 热点 `Linght` → `10.57.165.x`。
  `pc/board.txt` 存当前 IP；`net.py find` 会扫本机 /24 找 hostname 以 rock-4d 开头的。
- 热点 `Linght` 密码 `576981268`（在 `pc/net.py` 顶部可改）。
- 板子装了 `net-fallback.service`（systemd）：网关 ping 不通三次 → `nmcli connection up Linght`。
- 切 WiFi 需要 Windows 管理员 + 定位权限（`netsh wlan`）。

---

## 5. 状态文件

| 想做什么 | 怎么做 |
|---|---|
| 重置分盒 | 删 `board` 目录下的 `bins.json`（板端） |
| 看每件抓的图 | `shots/`，文件名 `HHMMSS_0_side.jpg` / `_top.jpg` |
| 看俯视样本 | `top_samples.json` |
| 重跑单件 | `python run_flow.py once --send --home` |
| 干跑看帧 | `python run_flow.py once --no-home`（不加 --send） |

---

## 6. 不要做的事

- **不要用常数补偿代替标定**：用户批评过「换个物块就改一次」。
  常数只在小范围有效；差说明映射（标定）本身不对。
- 不要把 `--send` 加到干跑命令里。
- 不要把 `TOP_VOTE_FRAMES` 开大：多帧投票太慢，被否了。
- 不要在爬 `top_samples` 的时候没关流程；写 state 会互相覆盖。
