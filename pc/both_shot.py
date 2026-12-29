# -*- coding: utf-8 -*-
"""
双视拍照 —— 侧视 + 俯视 拼成一张

从侧视和俯视相机各拍一张全分辨率画面（不做白平衡/裁剪/缩放），
下载到电脑，左右拼成一张图，用系统看图工具打开。

用法
    python both_shot.py              # 各拍 1280x720
    python both_shot.py --640        # 回到 640x480
    python both_shot.py --save-dir D # 指定保存目录

输出（默认 pc/../shots_both/）
    side_1280x720_HHMMSS.jpg   侧视原图
    top_1280x720_HHMMSS.jpg    俯视原图
    both_1280x720_HHMMSS.jpg   拼图（左侧 SIDE，右侧 TOP）

说明
    - 只拍照，不动机器、不给电控发任何指令。
    - 两张都用闭环自动曝光（目标灰度 95），初值取 cameras.json 的 side_exp / top_exp。
"""

import os
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import run_flow  # noqa: E402  复用找板子 / SSH 连接 / 账号

REMOTE_DIR = run_flow.REMOTE_DIR
LOCAL_OUT = os.path.join(HERE, "..", "shots_both")

# 在板子上跑的拍照代码：侧视 + 俯视 都闭环自动曝光
SHOOT = r'''
import json, cv2, camset
cfg = json.load(open('cameras.json', encoding='utf-8'))
size = {size}

def shoot(dev, exp0, target=95.0, tol=12.0):
    exp = int(exp0)
    best = None
    fr = None
    for _ in range(4):
        fr = camset.grab(dev, exp, cfg['wb'], warmup=8, size=size)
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
    if best is None:
        return None, None, None
    return best[2], best[1], best[3]

fs, es, gs = shoot(cfg['side'], cfg.get('side_exp', 500))
if fs is None:
    print('FRAME NONE side')
    raise SystemExit(1)
print('SIDE', fs.shape, 'exp', es, 'gray %.1f' % gs)
cv2.imwrite('/tmp/side_full.jpg', fs)

ft, et, gt = shoot(cfg['top'], cfg.get('top_exp', 500))
if ft is None:
    print('FRAME NONE top')
    raise SystemExit(1)
print('TOP', ft.shape, 'exp', et, 'gray %.1f' % gt)
cv2.imwrite('/tmp/top_full.jpg', ft)
'''


def compose(side_path, top_path, out_path):
    """左右拼接：左边 SIDE，右边 TOP，上方一条 36px 标题带"""
    import cv2
    import numpy as np

    a = cv2.imread(side_path)
    b = cv2.imread(top_path)
    if a is None or b is None:
        raise RuntimeError("读图失败: %s / %s" % (side_path, top_path))
    bar = 36
    h = max(a.shape[0], b.shape[0]) + bar
    w = a.shape[1] + b.shape[1]
    canvas = np.full((h, w, 3), 32, dtype=np.uint8)
    canvas[bar:bar + a.shape[0], :a.shape[1]] = a
    canvas[bar:bar + b.shape[0], a.shape[1]:] = b
    cv2.putText(canvas, "SIDE", (14, 27), cv2.FONT_HERSHEY_SIMPLEX,
                0.8, (255, 255, 255), 2, cv2.LINE_AA)
    cv2.putText(canvas, "TOP", (a.shape[1] + 14, 27), cv2.FONT_HERSHEY_SIMPLEX,
                0.8, (255, 255, 255), 2, cv2.LINE_AA)
    if not cv2.imwrite(out_path, canvas, [cv2.IMWRITE_JPEG_QUALITY, 92]):
        raise RuntimeError("写拼图失败: %s" % out_path)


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
        code = SHOOT.format(size=want)
        sftp = c.open_sftp()
        try:
            with sftp.open("/tmp/both_shot_run.py", "w") as fh:
                fh.write(code)
        finally:
            sftp.close()
        remote = ("cd %s && PYTHONPATH=. python3 /tmp/both_shot_run.py "
                  "&& ls -l /tmp/side_full.jpg /tmp/top_full.jpg") % REMOTE_DIR
        _, o, e = c.exec_command(remote, timeout=240)
        out = o.read().decode("utf-8", "replace")
        err = e.read().decode("utf-8", "replace")
        print(out.strip())
        if err.strip():
            print("[stderr]", err.strip())

        if "FRAME NONE" in out or "Traceback" in err:
            print("双视抓帧失败：可能相机被占用或设备号变了。")
            print("  ssh radxa@%s \"ls -l /dev/video*\"" % host)
            print("  ssh radxa@%s \"pkill -f flow_run\"" % host)
            print("  相机角色在 board/cameras.json 的 side / top 字段（设备号可能插拔后互换）")
            return 3

        os.makedirs(out_dir, exist_ok=True)
        stamp = time.strftime("%H%M%S")
        base = "%dx%d_%s" % (want[0], want[1], stamp)
        side_local = os.path.join(out_dir, "side_%s.jpg" % base)
        top_local = os.path.join(out_dir, "top_%s.jpg" % base)
        both_local = os.path.join(out_dir, "both_%s.jpg" % base)

        sftp = c.open_sftp()
        try:
            sftp.get("/tmp/side_full.jpg", side_local)
            sftp.get("/tmp/top_full.jpg", top_local)
        finally:
            sftp.close()

        compose(side_local, top_local, both_local)
        print("已存: %s" % side_local)
        print("已存: %s" % top_local)
        print("拼图: %s  (%d 字节)" % (both_local, os.path.getsize(both_local)))
    finally:
        c.close()

    try:
        os.startfile(both_local)
    except Exception as exc:
        print("打开图片失败: %s（文件已存，可手动打开）" % exc)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
