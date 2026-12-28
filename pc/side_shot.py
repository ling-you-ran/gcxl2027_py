# -*- coding: utf-8 -*-
"""
侧视拍照 —— 完整画面（默认 1280x720）

从侧视相机拍一张全分辨率画面（不做白平衡/裁剪/缩放），
下载到电脑，用系统看图工具打开，同时在电脑上留一份。

用法
    python side_shot.py              # 拍 1280x720（相机原生 720p）
    python side_shot.py --640        # 回到 640x480
    python side_shot.py --save-dir D # 指定保存目录

说明
    - 只拍照，不动机器、不给电控发任何指令。
    - 曝光用和流程一样的闭环自动曝光（目标灰度 95）。
    - 板端 grab_auto 没有 size 参数，所以这里自己按 720p 抓一帧再套用同样的闭环。
"""

import os
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import run_flow  # noqa: E402  复用找板子 / SSH 连接 / 账号

REMOTE_DIR = run_flow.REMOTE_DIR
LOCAL_OUT = os.path.join(HERE, "..", "shots_side")

# 在板子上跑的拍照代码：闭环自动曝光 + 指定分辨率
SHOOT = r'''
import json, cv2, camset
cfg = json.load(open('cameras.json', encoding='utf-8'))
size = {size}
target, tol = 95.0, 12.0
exp = int(cfg.get('side_exp', 500))
best = None
fr = None
for _ in range(4):
    fr = camset.grab(cfg['side'], exp, cfg['wb'], warmup=8, size=size)
    if fr is None:
        break
    g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY).mean()
    err = target - g
    if best is None or abs(err) < abs(best[0]):
        best = (err, exp, fr, g)
    if abs(err) <= tol:
        break
    ratio = max(0.4, min(2.5, target / max(g, 1.0)))
    exp = int(max(20, min(6000, round(exp * ratio))))
if best is not None:
    fr = best[2]
    print('FRAME', fr.shape, 'exp', best[1], 'gray %.1f' % best[3])
else:
    print('FRAME NONE')
    raise SystemExit(1)
cv2.imwrite('/tmp/side_full.jpg', fr)
'''


def main():
    argv = sys.argv[1:]
    out_dir = LOCAL_OUT
    if "--save-dir" in argv:
        out_dir = argv[argv.index("--save-dir") + 1]
    out_dir = os.path.abspath(out_dir)
    want = (640, 480) if "--640" in argv else (1280, 720)

    host = run_flow.find_board()
    if not host:
        print("找不到板子。确认板子开机、电脑连同一 WiFi；或先跑 python run_flow.py once 让它扫一遍")
        return 2
    print("板子: %s" % host)

    c = run_flow.connect(host)
    try:
        # 把拍照代码写成板子上的一个文件再执行，避免长 -c 字符串穿越 SSH 的引号/换行问题
        code = SHOOT.format(size=want)
        sftp = c.open_sftp()
        try:
            with sftp.open("/tmp/side_shot_run.py", "w") as fh:
                fh.write(code)
        finally:
            sftp.close()
        remote = "cd %s && PYTHONPATH=. python3 /tmp/side_shot_run.py && ls -l /tmp/side_full.jpg" % REMOTE_DIR
        _, o, e = c.exec_command(remote, timeout=180)
        out = o.read().decode("utf-8", "replace")
        err = e.read().decode("utf-8", "replace")
        print(out.strip())
        if err.strip():
            print("[stderr]", err.strip())

        if "FRAME NONE" in out or "Traceback" in err:
            print("侧视抓帧失败：可能相机被占用或设备号变了。")
            print("  ssh radxa@%s \"ls -l /dev/video*\"" % host)
            print("  ssh radxa@%s \"pkill -f flow_run\"" % host)
            return 3

        os.makedirs(out_dir, exist_ok=True)
        name = "side_%dx%d_%s.jpg" % (want[0], want[1], time.strftime("%H%M%S"))
        local = os.path.join(out_dir, name)
        sftp = c.open_sftp()
        try:
            sftp.get("/tmp/side_full.jpg", local)
        finally:
            sftp.close()
        print("已存: %s  (%d 字节)" % (local, os.path.getsize(local)))
    finally:
        c.close()

    try:
        os.startfile(local)
    except Exception as exc:
        print("打开图片失败: %s（文件已存，可手动打开）" % exc)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
