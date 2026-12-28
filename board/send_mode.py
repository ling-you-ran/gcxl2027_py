# -*- coding: utf-8 -*-
"""单独发一帧给电控，用来现场核对

用法
    python3 send_mode.py 11 147.2 88
    python3 send_mode.py 11 147.2 88 --port /dev/ttyACM0
"""

import os
import argparse
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

sys.stdout.reconfigure(encoding="utf-8")

import cdc_pos
import proto


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", type=int)
    ap.add_argument("x", type=float)
    ap.add_argument("y", type=float)
    ap.add_argument("--port", default="/dev/ttyACM0")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--gap", type=float, default=0.4)
    a = ap.parse_args()

    frame = cdc_pos.build_frame(a.mode, a.x, a.y)
    print("指令  %s" % proto.name(a.mode))
    print("坐标  (%.3f, %.3f)" % (a.x, a.y))
    print("帧    %s  (%d 字节)" % (frame.hex(" "), len(frame)))

    import serial
    ser = serial.Serial(a.port, a.baud, bytesize=8, parity="N",
                        stopbits=1, timeout=0.3, write_timeout=3.0)
    ser.reset_input_buffer()
    ser.reset_output_buffer()

    ok = 0
    for i in range(a.repeat):
        n = ser.write(frame)
        ser.flush()
        print("第%d次写出 %d 字节 %s" % (i + 1, n, "OK" if n == len(frame) else "不完整"))
        if n == len(frame):
            ok += 1
        if i + 1 < a.repeat:
            time.sleep(a.gap)
    ser.close()

    print()
    print("完成：%d/%d 帧发出" % (ok, a.repeat))
    return 0 if ok == a.repeat else 4


if __name__ == "__main__":
    raise SystemExit(main())
