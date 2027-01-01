# -*- coding: utf-8 -*-
"""
电控指令窗口（常驻，可输入）

这是专门用来手工发指令的窗口，连一次就一直连着，随时敲随时发。

输入格式
    指令 x y
        11 147.2 88     仅移动
        1  147.2 88     储物盒1
        -1 0 0          错误
        0  0 0          分类完成

    直接回车    重发上一条
    l           监听回包 3 秒（不发）
    s           查看连接状态
    ?           帮助
    q           退出
"""

import concurrent.futures
import os
import socket
import sys
import time

try:
    import paramiko
except ImportError:
    print("缺少 paramiko，请执行：py -m pip install paramiko")
    input("按回车退出...")
    raise SystemExit(1)

sys.stdout.reconfigure(encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
CONF = os.path.join(HERE, "board.txt")
RT = os.path.abspath(os.path.join(HERE, "..", "board"))
USER = "radxa"
PASS = "radxa"
REMOTE_DIR = "/home/radxa/project/gcxl2027_py"

CODES = {11: "仅移动", 0: "分类完成", -1: "错误"}
for _i in range(1, 7):
    CODES[_i] = "储物盒%d" % _i


def connect(host, timeout=8):
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(hostname=host, port=22, username=USER, password=PASS,
              timeout=timeout, banner_timeout=timeout, auth_timeout=timeout,
              look_for_keys=False, allow_agent=False)
    return c


def local_prefix():
    try:
        out = os.popen('powershell -NoProfile -Command '
                       '"(Get-NetIPAddress -InterfaceAlias WLAN '
                       '-AddressFamily IPv4).IPAddress"').read().strip()
        ip = out.splitlines()[0].strip()
        if ip.count(".") == 3:
            return ".".join(ip.split(".")[:3])
    except Exception:
        pass
    return None


def probe_22(ip):
    s = socket.socket()
    s.settimeout(0.25)
    try:
        s.connect((ip, 22))
        return ip
    except Exception:
        return None
    finally:
        s.close()


def _alive(ip, port=22, t=1.0):
    s = socket.socket()
    s.settimeout(t)
    try:
        s.connect((ip, port))
        return True
    except Exception:
        return False
    finally:
        s.close()


def is_board(ip):
    try:
        c = connect(ip, timeout=4)
        _, o, _ = c.exec_command("hostname", timeout=6)
        n = o.read().decode("utf-8", "replace").strip()
        c.close()
        return n.startswith("rock-4d")
    except Exception:
        return False


def find_board():
    if os.path.exists(CONF):
        for line in open(CONF, encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("#") and _alive(line):
                return line
    prefix = local_prefix()
    if not prefix:
        return ""
    ips = ["%s.%d" % (prefix, i) for i in range(1, 255)]
    with concurrent.futures.ThreadPoolExecutor(max_workers=128) as ex:
        live = [r for r in ex.map(probe_22, ips) if r]
    for ip in live:
        if is_board(ip):
            try:
                with open(CONF, "w", encoding="utf-8") as f:
                    f.write("# 板子 IP，换网络后改这里\n%s\n" % ip)
            except Exception:
                pass
            return ip
    return ""


def sh(c, cmd, timeout=90):
    _, o, e = c.exec_command(cmd, timeout=timeout)
    out = o.read().decode("utf-8", "replace")
    err = e.read().decode("utf-8", "replace")
    return o.channel.recv_exit_status(), out, err


class Session:
    def __init__(self):
        self.client = None
        self.host = ""
        self.last = None

    def open(self):
        self.host = find_board()
        if not self.host:
            return False
        try:
            self.client = connect(self.host)
        except Exception:
            self.client = None
            return False
        sftp = self.client.open_sftp()
        try:
            for name in ("send_mode.py", "proto.py", "cdc_pos.py", "listen.py"):
                p = os.path.join(RT, name)
                if os.path.exists(p):
                    sftp.put(p, REMOTE_DIR + "/" + name)
        finally:
            sftp.close()
        return True

    def ensure(self):
        if self.client is None:
            print("  [重连] ...")
            if not self.open():
                print("  [失败] 板子连不上")
                return False
        return True

    def tty_ok(self):
        if not self.ensure():
            return False
        rc, o, _ = sh(self.client, "ls /dev/ttyACM0 2>&1", timeout=20)
        return rc == 0

    def send(self, mode, x, y):
        if not self.ensure():
            return False
        rc, o, e = sh(self.client, "cd %s && python3 send_mode.py %d %s %s"
                      % (REMOTE_DIR, mode, x, y), timeout=60)
        if rc != 0:
            print("  发送失败:")
            for line in (o + e).strip().splitlines()[-5:]:
                print("    " + line)
            return False
        for line in o.strip().splitlines():
            print("  " + line)
        return True

    def listen(self, secs=3):
        if not self.ensure():
            return
        rc, o, e = sh(self.client, "cd %s && timeout %d python3 listen.py --only --wait %d"
                      % (REMOTE_DIR, int(secs) + 5, secs), timeout=int(secs) + 40)
        for line in (o + e).strip().splitlines():
            print("  " + line)

    def status(self):
        print()
        print("  板子      %s" % (self.host or "未连接"))
        if self.ensure():
            rc, o, _ = sh(self.client, "ls /dev/ttyACM0 2>&1", timeout=20)
            print("  电控      %s" % ("在线 (/dev/ttyACM0)"
                                     if rc == 0 else "离线（没插 USB）"))
        if self.last:
            m, x, y = self.last
            print("  上一条    %d (%.3f, %.3f)  %s"
                  % (m, x, y, CODES.get(m, "?")))
        else:
            print("  上一条    还没发过")
        print()


def parse(text):
    parts = text.replace(",", " ").split()
    if len(parts) < 3:
        return None
    try:
        return int(float(parts[0])), float(parts[1]), float(parts[2])
    except ValueError:
        return None


HELP = """\
  指令码:  11=仅移动   1~6=储物盒   -1=错误   0=分类完成

  输入:    指令 x y
           11 147.2 88      仅移动
           1  147.2 88      储物盒1
           -1 0 0           错误
           0  0 0           分类完成

  空回车   重发上一条
  l        监听电控回包 3 秒
  s        查看连接状态
  ?        这个帮助
  q        退出
"""


def main():
    print("=" * 60)
    print("  电控指令窗口")
    print("=" * 60)
    print(HELP)

    sess = Session()
    print("  连接板子 ...")
    if sess.open():
        print("  板子: %s" % sess.host)
        rc, _, _ = sh(sess.client, "ls /dev/ttyACM0 2>&1", timeout=20)
        if rc != 0:
            print("  ⚠ 电控未连接（/dev/ttyACM0 不存在）")
            print("    插好 STM32 的 USB 线后敲 s 重新检查")
    else:
        print("  ⚠ 找不到板子")
        print("    确认板子开机、电脑连同一 WiFi；连上后敲 s 重试")
    print()

    if len(sys.argv) >= 4:
        got = parse(" ".join(sys.argv[1:4]))
        if got:
            sess.last = got
            print("发送 %d (%.3f, %.3f)  %s"
                  % (got[0], got[1], got[2], CODES.get(got[0], "?")))
            sess.send(*got)
            print()

    while True:
        try:
            text = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        low = text.lower()
        if low in ("q", "quit", "exit"):
            break
        if low in ("?", "h", "help"):
            print(HELP)
            continue
        if low == "s":
            sess.status()
            continue
        if low == "l":
            sess.listen(3)
            continue
        if not text:
            if sess.last is None:
                print("  还没发过，先输入一条，例如: 11 147.2 88")
                continue
            got = sess.last
        else:
            got = parse(text)
            if got is None:
                print("  格式不对。要 指令 x y，例如: 11 147.2 88")
                continue
        sess.last = got
        print("发送 %d (%.3f, %.3f)  %s"
              % (got[0], got[1], got[2], CODES.get(got[0], "?")))
        sess.send(*got)
        print()

    print("已退出")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
