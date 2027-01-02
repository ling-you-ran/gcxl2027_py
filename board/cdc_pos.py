# -*- coding: utf-8 -*-
"""
USB CDC 坐标发送（给 STM32 电控）

协议与 `USB_CDC_Transmit_Pos.py` 完全一致：

    帧: AA 55 | mode int32 LE | x float32 LE | y float32 LE | xor
    xor = 中间 12 个字节逐字节异或
    整帧 15 字节

与原脚本的区别
    原脚本每次 send() 都开关一次串口，所以只能一件一件传，而且每件都有
    几十毫秒的开关开销。这里保持串口常开，逐件写、逐件 flush，
    语义仍然是"一次一件"，但不会反复开关设备。

单独用（兼容原脚本的命令行）
    python3 cdc_pos.py <mode> <x> <y>
    python3 cdc_pos.py 1 100.0 50.0
"""

import struct
import sys

HEADER = b"\xaa\x55"
BODY_FMT = "<iff"          # mode int32, x float32, y float32
BODY_LEN = struct.calcsize(BODY_FMT)      # 12
FRAME_LEN = 2 + BODY_LEN + 1              # 15

DEFAULT_PORT = "/dev/ttyACM0"
DEFAULT_BAUD = 115200

# 发 1~6（储物盒）时 x 的下限：若 x < 74 一律按 74 发
# （只对 1~6 生效，11 仅移动 / 0 完成 / -1 错误都不改）
BIN_MIN_X = 74.0


def build_frame(mode, x, y):
    """按协议组一帧 15 字节"""
    m = int(mode)
    x = float(x)
    if 1 <= m <= 6 and x < BIN_MIN_X:
        x = BIN_MIN_X
    body = struct.pack(BODY_FMT, m, x, float(y))
    chk = 0
    for b in body:
        chk ^= b
    return HEADER + body + bytes([chk])


def parse_frame(buf):
    """调试用：解析一帧，返回 (mode, x, y) 或 None"""
    if len(buf) < FRAME_LEN:
        return None
    if buf[0:2] != HEADER:
        return None
    body = buf[2:2 + BODY_LEN]
    chk = 0
    for b in body:
        chk ^= b
    if chk != buf[2 + BODY_LEN]:
        return None
    mode, x, y = struct.unpack(BODY_FMT, body)
    return mode, x, y


class CdcSender:
    """
    常开串口，逐件发送

    用法
        s = CdcSender("/dev/ttyACM0")
        s.send(1, 100.0, 50.0)     # 一件
        s.send(1,  20.0, 130.0)    # 下一件
        s.close()
    """

    def __init__(self, port=DEFAULT_PORT, baud=DEFAULT_BAUD, timeout=0.2):
        import serial
        self.port = port
        self.ser = serial.Serial(port, baud, bytesize=8, parity="N",
                                 stopbits=1, timeout=timeout,
                                 write_timeout=3.0)
        self.count = 0

    def send(self, mode, x, y):
        f = build_frame(mode, x, y)
        self.ser.write(f)
        self.ser.flush()
        self.count += 1
        return f

    def close(self):
        try:
            self.ser.close()
        except Exception:
            pass


if __name__ == "__main__":
    if len(sys.argv) >= 4:
        s = CdcSender()
        f = s.send(int(sys.argv[1]), float(sys.argv[2]), float(sys.argv[3]))
        s.close()
        print("发送 %d 字节: %s" % (len(f), f.hex(" ")))
        print("回读解析: %s" % (parse_frame(f),))
    else:
        # 自检
        f = build_frame(1, 100.0, 50.0)
        print("帧长 %d（应为 %d）" % (len(f), FRAME_LEN))
        print("HEX: %s" % f.hex(" "))
        print("解析: %s" % (parse_frame(f),))
        assert len(f) == 15
        assert parse_frame(f) == (1, 100.0, 50.0)
        bad = bytearray(f)
        bad[5] ^= 0xFF
        assert parse_frame(bytes(bad)) is None
        print("自检: 通过")
