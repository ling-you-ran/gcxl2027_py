# gcxl2027_py

智能分拣的视觉部分。RK3576 板子接两个 USB 相机，侧视判颜色、俯视判形状，把坐标发 STM32 电控，分到 1~6 号盒。
结果在电脑上弹个小窗显示（颜色 + 形状）；板子的 HDMI 屏幕上也会全屏显示同一份结果
（`board/score_display.py`，见下）。分类键 = 颜色 + 形状。

## 目录

```
gcxl2027_py/
├─ board/     板端代码（RK3576 上跑）
├─ pc/        上位机（Windows，SSH 连板子）
├─ calib/     标定脚本
├─ docs/      规则 / 标定 / 排障
├─ README.md
└─ requirements.txt
```

## 怎么跑

板端代码目录：`/home/radxa/project/gcxl2027_py`（板子的 `~/project/gcxl2027_py`；PC 端经 SFTP 上传到这里）。
板子：`pip install opencv-python numpy pyserial`
电脑：`pip install -r requirements.txt`（就一个 paramiko），Python 3.10+。

```bash
cd pc
python run_flow.py loop --send --home   # 整轮
python run_flow.py once --send --home   # 单件
```

也可以双击 `pc/全流程.bat` / `pc/单次.bat`。跑的时候会弹计分板，显示当前这件的颜色、形状、盒号。

每件的流程：侧视拍照选颜色 → 发 `11` + 相机坐标 → 等 ok → 俯视算形状和相对位置 → 发盒号 + 抓取坐标 → 等 ok → 下一件。
没有了就发 `0`，再发 `11 0 0` 回原点。每件开始前会自己回观察位。

- 板子 IP 在 `pc/board.txt`，没有就自动扫网段找
- 找不到网络：`run_flow.py ... --hotspot`，或 `pc/切热点.bat`
- 不加 `--send` = 干跑（只打印帧，不动机器）
- `--no-show` 不弹计分板，`--hmi` 刷串口屏（默认不刷），`--preview-bin` 到发盒号前停
- 想停：`ssh radxa@<板子IP> "pkill -f flow_run"`
- 抓的图存在板子 `/home/radxa/project/gcxl2027_py/shots/`

手动发指令：`python pc/send_cmd.py`，比如 `11 147.2 88`；回原点就是 `11 0 0`。

拍照看画面（只拍照，不动机器）：`python pc/side_shot.py`（侧视）→ `shots_side/`；
`python pc/top_shot.py`（俯视）→ `shots_top/`；
`python pc/both_shot.py`（侧视+俯视拼成一张，左 SIDE 右 TOP）→ `shots_both/`。
默认 1280x720，`--640` 回 640x480；`top_shot.py --fixed` 用固定曝光（和流程一致）。

## 板端 HDMI 屏幕

板子接 HDMI 屏幕（1920×1080）。已设好 GDM 自动登录 radxa（Plasma X11 桌面），
登录后 `~/.config/autostart/score-display.desktop` 自动拉起
`board/score_display.py`（GTK3，全屏），轮询 `state.json` 显示：

```
智能分拣 · 识别结果
第 N 件
颜色       形状
 绿        六棱柱
→ 储物盒 5
此类第 1 件 · 已完成 5 件 · 抓取 (120.5, 88.2)
分盒：黄→2  绿→5  白→4  深蓝→3 ...
```

- 数据来源：`flow_run.py` 每成功一件写的 `state.json`（同一目录）——和电脑端计分板是同一份数据
- 屏幕下方只显示**一张**图，优先显示**选中物块的识别框裁图**（crop）
  （`state.json` 的 `images.crop = "shots/crop_…jpg"`：flow_run 选中 obj 后按 `obj["box"]` 加 16px 边距
  从侧视帧裁出来；没有 crop 才退回 `side`，再没有才用 `top`。`_save_shot` 记的 side/top 原图也仍在 images 里）
  `_last_shots` 在每件开始时清空，`_dump_state` 把 images 写进 state.json
- 手动起：`DISPLAY=:0 XAUTHORITY=/run/user/1000/gdm/Xauthority python3 /home/radxa/project/gcxl2027_py/score_display.py`
- 停：`pkill -f score_display.py`；`--windowed` 不全屏；`--state FILE` 换状态文件
- 板子系统改过的两处：`/etc/gdm3/daemon.conf` 里加了 `AutomaticLoginEnable=true`、
  `AutomaticLogin=radxa`、`WaylandEnable=false`（原文件备份成了 `daemon.conf.bak.*`）
- 自启文件在板子 `~/.config/autostart/score-display.desktop`（仓库里的 `board/score_display.desktop` 同一份；
  Exec 先 `xset s off; xset -dpms` 再起 python）
- 板子另外关了 KDE 的自动锁屏/熄屏：`~/.config/kscreenlockerrc` 的 `[Daemon] Autolock=false LockOnResume=false`；
  `~/.config/powermanagementprofilesrc` 里 `[AC]` 各段的 `idleTime=0`（DPMSControl/DimDisplay/SuspendSession）

## 程序说明

board/：
- flow_run.py — 板端主流程，Runner.step 是一件从侧视到抓取的所有动作。
- views.py — 两路相机的扫描、排序、融合。
- recognize.py — 颜色掩膜、过滤、拆粘连。
- mapper.py — 像素 ↔ 机械坐标、排序。
- camset.py — 抓图、相机参数、自动曝光。
- binplan.py — 把颜色分到 1~6 号盒，bins.json 记住。
- cdc_pos.py — 15 字节帧的打包和解析。
- proto.py — 电控指令码的定义和描述。
- color_rules.py — HSV 颜色规则和掩膜生成。
- spec.py — 颜色、形状的名字和编号。
- shape_geom.py — 侧视判锥/柱，两路形状融合。
- shape_poly.py — 俯视判形状（顶点数）。
- top_split.py — 俯视同类粘连按距离变换拆开。
- split_oversize.py — 面积过大的块按最暗线切开。
- tray_frame.py — 找白色角点、建托盘毫米坐标。
- hmi.py — TJC 串口屏驱动（现在不用）。
- screen_art.py — 把图变成串口屏能画的矩形序列。
- send_mode.py — 单独发一帧给电控，如 python3 send_mode.py 11 0 0。
- listen.py — 发一帧并监听电控回包。
- coord.py — 早期的托盘坐标转换（老代码）。
- dual_cam.py — 早期的双相机采集封装（老代码）。
- score_display.py — 板端 HDMI 全屏计分板（GTK3，读 state.json，颜色+形状+盒号）。
- score_display.desktop — 这份自启文件的副本（装到 ~/.config/autostart/ 用）。

pc/：
- run_flow.py — 上位机入口：传代码、SSH 跑、读日志、更新计分板。
- scoreboard.py — 电脑端计分板窗口。
- net.py — 找板子、切热点。
- send_cmd.py — 手动发指令的窗口。
- side_shot.py / top_shot.py — 侧视 / 俯视拍一张完整画面，存到 shots_side/、shots_top/。
- both_shot.py — 侧视 + 俯视一起拍，左右拼成一张，存到 shots_both/。

calib/：
- calib_side_120.py — 用四角 120 mm 重建 board/side_map.json。
- verify_calib.py — 在板端验证标定（打印四角 + 实时抓一帧）。

**2026-12-29 相机移位后已经重标**（只改侧视，没动俯视）：
四角块 mask 质心 → 老机械坐标，`side_map.json` 已更新。
画面切割 `SIDE_ROI = (28,58,567,480)`（四角块外沿并集外扩 12px，
方块外全是线缆 / 机架 / 别的物件）。细节看 `docs/CALIBRATION.md`。

## 其他

改板端代码不用手动拷，跑 `run_flow.py` 会自动传上去。
标定、颜色阈值、协议细节、参数都在 `docs/` 里。
