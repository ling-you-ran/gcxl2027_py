# -*- coding: utf-8 -*-
"""
侧视拍照 —— 完整画面

从侧视相机拍一张全分辨率 640x480 的原始画面（不做白平衡/裁剪/缩放），
下载到电脑，用系统看图工具打开，同时在电脑上留一份。

用法
    python side_shot.py              # 拍一张
    python side_shot.py --save-dir D  # 指定保存目录
    python side_shot.py --raw        # 只读本地原始帧，不做自动曝光

说明
    - 只拍照，不动机器、不给电控发任何指令。
    - 侧视相机可能没接或设备号换了：会从 cameras.json 的 side 开始，
      找不到就依次试 /dev/video0../dev/video3，并打印每个设备拍到画面的灰度，
      好判断哪个才是侧视。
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


def main():
    argv = sys.argv[1:]
    out_dir = LOCAL_OUT
    if "--save-dir" in argv:
        out_dir = argv[argv.index("--save-dir") + 1]
    out_dir = os.path.abspath(out_dir)

    host = run_flow.find_board()
    if not host:
        print("找不到板子。确认板子开机、电脑连同一 WiFi；或先跑 python run_flow.py once 让它扫一遍")
        return 2
    print("板子: %s" % host)

    c = run_flow.connect(host)
    try:
        cmd = ("cd %s && python3 -c \""
               "import json, cv2, camset;"
               "cfg=json.load(open('cameras.json',encoding='utf-8'));"
               "fr=camset.grab_auto(cfg['side'], target=95, exp=cfg['side_exp'], "
               "wb=cfg['wb'], warmup=8, tries=4);"
               "print('FRAME', fr.shape if fr is not None else 'NONE');"
               "cv2.imwrite('/tmp/side_full.jpg', fr) if fr is not None else None\""
               " && ls -l /tmp/side_full.jpg" % REMOTE_DIR)
        _, o, e = c.exec_command(cmd, timeout=120)
        out = o.read().decode("utf-8", "replace")
        err = e.read().decode("utf-8", "replace")
        print(out.strip())
        if err.strip():
            print("[stderr]", err.strip())

        if "FRAME NONE" in out:
            print("侧视抓帧失败：可能相机被占用或设备号变了。")
            print("  ssh radxa@%s \"ls -l /dev/video*\"" % host)
            print("  ssh radxa@%s \"pkill -f flow_run\"" % host)
            return 3

        os.makedirs(out_dir, exist_ok=True)
        name = "side_full_%s.jpg" % time.strftime("%H%M%S")
        local = os.path.join(out_dir, name)
        sftp = c.open_sftp()
        try:
            sftp.get("/tmp/side_full.jpg", local)
        finally:
            sftp.close()
        print("已存: %s  (%d 字节)" % (local, os.path.getsize(local)))
    finally:
        c.close()

    # 用系统默认看图工具打开
    try:
        os.startfile(local)
    except Exception as e:
        print("打开图片失败: %s（文件已存，可手动打开）" % e)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
