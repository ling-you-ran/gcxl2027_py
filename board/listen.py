# -*- coding: utf-8 -*-
"""
发一帧并监听电控回包

用法
    python3 listen.py 1 147.2 88             发一帧，听 3 秒
    python3 listen.py 1 147.2 88 --wait 8    听 8 秒
    python3 listen.py --only                 只听，不发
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
    ap.add_argument("mode", nargs="?", type=int, default=None)
    ap.add_argument("x", nargs="?", type=float, default=0.0)
    ap.add_argument("y", nargs="?", type=float, default=0.0)
    ap.add_argument("--port", default="/dev/ttyACM0")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--wait", type=float, default=3.0)
    ap.add_argument("--only", action="store_true", help="只监听不发送")
    a = ap.parse_args()

    import serial
    try:
        ser = serial.Serial(a.port, a.baud, bytesize=8, parity="N",
                            stopbits=1, timeout=0.1, write_timeout=3.0)
    except Exception as e:
        print("打不开 %s: %s" % (a.port, e))
        return 3

    ser.reset_input_buffer()

    if not a.only and a.mode is not None:
        f = cdc_pos.build_frame(a.mode, a.x, a.y)
        n = ser.write(f)
        ser.flush()
        print("发送 %s  %s  (%d 字节)"
              % (proto.name(a.mode), f.hex(" "), n))
    else:
        print("只监听，不发送")

    print("监听 %s 回包 %.1f 秒 ..." % (a.port, a.wait))
    t_end = time.time() + a.wait
    buf = bytearray()
    while time.time() < t_end:
        try:
            chunk = ser.read(256)
        except Exception as e:
            print("读失败: %s" % e)
            break
        if chunk:
            buf += chunk
            print("  收到 %3d 字节: %s  |%s|"
                  % (len(chunk), chunk.hex(" "),
                     "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)))
    ser.close()

    print()
    print("=" * 52)
    if buf:
        print("共收到 %d 字节:" % len(buf))
        print("  hex: %s" % buf.hex(" "))
        txt = "".join(chr(b) if 32 <= b < 127 else "." for b in buf)
        print("  ascii: %s" % txt)
        if b"ok" in buf.lower() or b"OK" in buf:
            print("  >>> 里面有 ok")
        else:
            print("  >>> 没有 ok 字样")
    else:
        print("一个字节都没收到 —— 电控没有回话")
    print("=" * 52)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
