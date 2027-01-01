# -*- coding: utf-8 -*-
"""
分拣流程入口（电脑端）

用法
    python run_flow.py once --send --home     单件：回原点 -> 处理一件 -> 回原点
    python run_flow.py loop --send --home     全流程：一直处理到没有物料

    python run_flow.py loop --send            同上（--home 默认就开）
    python run_flow.py loop --no-home         不先回原点
    python run_flow.py loop --send --hotspot  先切热点 Linght 再找板子
    python run_flow.py loop --send --no-show  不弹电脑端计分板

选项（会转给板端的）
    --send / --hmi / --pos-x N / --pos-y N / --ok-timeout N / --preview-bin
选项（电脑端自己用的）
    --home / --no-home / --hotspot / --no-show

说明
    不加 --send 就是干跑：板端只打印帧，不发串口（但 --home 仍会真发回原点，
    要纯干跑请加 --no-home）。
    板端代码在 ../board，每次运行会经 SFTP 覆盖上传到 /home/radxa/project/gcxl2027_py。
"""

import concurrent.futures
import os
import socket
import sys

try:
    import paramiko
except ImportError:
    print("缺少 paramiko，请执行：py -m pip install paramiko")
    raise SystemExit(1)

sys.stdout.reconfigure(encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
CONF = os.path.join(HERE, "board.txt")

# 网络自适应（连不上就切热点 Linght）
sys.path.insert(0, HERE)
try:
    import net as _net
except Exception:
    _net = None
RT = os.path.abspath(os.path.join(HERE, "..", "board"))
USER = "radxa"
PASS = "radxa"
REMOTE_DIR = "/home/radxa/project/gcxl2027_py"

NEED = ["flow_run.py", "views.py", "top_split.py", "split_oversize.py",
        "recognize.py", "color_rules.py", "shape_geom.py", "camset.py",
        "cameras.json", "proto.py", "cdc_pos.py", "binplan.py", "spec.py",
        "coord.py", "hmi.py", "screen_art.py", "tray_frame.py",
        "mapper.py", "side_map.json", "top_map.json", "send_mode.py",
        "shape_poly.py", "glyphs.json", "score_display.py"]


def connect(host, timeout=8, tries=3):
    """连板子。WiFi / sshd 偶尔会瞬时断（EOFError、TimeoutError），重试几次。

    2026-12-29 现场见过一次：both_shot 停在 start_client 的 EOFError
    （SSH banner 还没读完连接就断了，WiFi 抖动 / sshd 忙），
    过一会儿就好了。所以这里做 3 次重试，每次隔 1 秒。
    """
    import time
    last = None
    for i in range(tries):
        c = paramiko.SSHClient()
        c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            c.connect(hostname=host, port=22, username=USER, password=PASS,
                      timeout=timeout, banner_timeout=timeout, auth_timeout=timeout,
                      look_for_keys=False, allow_agent=False)
            return c
        except Exception as e:
            last = e
            try:
                c.close()
            except Exception:
                pass
            print("  SSH 连接失败（%s），第 %d/%d 次%s"
                  % (type(e).__name__, i + 1, tries,
                     "，重试..." if i + 1 < tries else ""))
            if i + 1 < tries:
                time.sleep(1.0)
    raise last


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


def alive(ip, t=1.0):
    s = socket.socket()
    s.settimeout(t)
    try:
        s.connect((ip, 22))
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
            if line and not line.startswith("#") and alive(line):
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

    # 当前网络找不到板子：交给 net 去扫，必要时切热点 Linght
    if _net is not None:
        print("  当前网段没有板子，尝试网络自适应（连不上会切热点）...")
        ip = _net.ensure_board()
        if ip:
            if is_board(ip):
                try:
                    with open(CONF, "w", encoding="utf-8") as f:
                        f.write("# 板子 IP，换网络后改这里\n%s\n" % ip)
                except Exception:
                    pass
                return ip
    return ""


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("once", "loop"):
        print("用法: python run_flow.py once|loop [选项]")
        print("  --send            真发给电控（不加 = 干跑，只打印帧）")
        print("  --home/--no-home  先回原点（默认 --home）")
        print("  --no-show         不弹电脑端计分板")
        print("  --hmi             让板端刷 TJC 串口屏（默认不刷）")
        print("  --hotspot         先切到热点 Linght 再找板子")
        print("  --preview-bin / --ok-timeout N / --pos-x N / --pos-y N")
        return 1
    mode = sys.argv[1]
    extra = sys.argv[2:]

    # --hotspot：强制先切到热点再找板子
    if "--hotspot" in extra and _net is not None:
        print("切到热点 %s ..." % _net.HOTSPOT_SSID)
        if not _net.join_hotspot():
            print("切热点失败。请以管理员运行 pc\\切热点.bat，或手动连一次。")
            return 2
        try:
            os.remove(CONF)
        except Exception:
            pass

    host = find_board()
    if not host:
        print("找不到板子。确认板子开机并连同一 WiFi")
        return 2
    print("板子: %s" % host)

    try:
        c = connect(host)
    except Exception as e:
        print("连接失败: %s" % e)
        return 3

    sftp = c.open_sftp()
    try:
        for name in NEED:
            p = os.path.join(RT, name)
            if os.path.exists(p):
                sftp.put(p, REMOTE_DIR + "/" + name)
        try:
            sftp.mkdir(REMOTE_DIR + "/art")
        except Exception:
            pass
        art = os.path.join(RT, "art")
        if os.path.isdir(art):
            for fn in os.listdir(art):
                if fn.lower().endswith(".png"):
                    sftp.put(os.path.join(art, fn), REMOTE_DIR + "/art/" + fn)
    finally:
        sftp.close()

    # --home：先回原点，这样机器位置是确定的 (0,0)，
    # 侧视算出的绝对坐标才有意义。
    if "--home" in extra or "--no-home" not in extra:
        print()
        print("  先回原点 (11 0 0) ...")
        _, o, e = (lambda: (None,) + c.exec_command(
            "cd %s && python3 send_mode.py 11 0 0" % REMOTE_DIR,
            timeout=60))()[1:]
        out = o.read().decode("utf-8", "replace")
        for line in out.strip().splitlines():
            print("    " + line)
        import time as _t
        _t.sleep(0.5)

    flag = "--once" if mode == "once" else "--loop"

    # 只转发认识给板端的参数
    if "--pos-x" not in extra:
        extra = extra + ["--pos-x", "0"]
    if "--pos-y" not in extra:
        extra = extra + ["--pos-y", "0"]
    ALLOWED = {"--send", "--hmi", "--pos-x", "--pos-y", "--ok-timeout",
               "--preview-bin"}
    WITH_VAL = {"--pos-x", "--pos-y", "--ok-timeout"}
    opts = []
    k = 0
    while k < len(extra):
        a = extra[k]
        if a in ALLOWED:
            opts.append(a)
            if a in WITH_VAL and k + 1 < len(extra):
                opts.append(extra[k + 1])
                k += 1
        k += 1

    cmd = "cd %s && rm -rf __pycache__ && python3 flow_run.py %s %s" % (
        REMOTE_DIR, flag, " ".join(opts))
    print("  执行: %s" % cmd)
    print()
    # 电脑端计分板：屏幕不管了，结果挂电脑上
    board = None
    if "--no-show" not in extra:
        try:
            sys.path.insert(0, HERE)
            from scoreboard import Board
            board = Board()
        except Exception as _e:
            print("  计分板启动失败: %s" % _e)
            board = None

    import re as _re
    _seq = 0
    _count = 0

    stdin, out, err = c.exec_command(cmd, timeout=1800, get_pty=True)
    while True:
        line = out.readline()
        if not line:
            break
        sys.stdout.write(line)
        sys.stdout.flush()
        if board is None:
            continue
        txt = line.strip()
        m = _re.search(r"第\s*(\d+)\s*件", txt)
        if m and "====" in txt:
            _seq = int(m.group(1))
        m = _re.search(r"归到\s*储物盒(\d+)（(.+?)\s*/\s*(.+?)）", txt)
        if m:
            _count += 1
            board.update(seq=_seq, color=m.group(2).strip(),
                         shape=m.group(3).strip(),
                         bin_no=int(m.group(1)), count=_count)
        if "全部做完" in txt or "没有物料了" in txt:
            board.update(msg="分拣结束")
    rc = out.channel.recv_exit_status()
    e = err.read().decode("utf-8", "replace")
    if e.strip():
        print("--- stderr ---")
        print(e[:800])
    c.close()
    return 0 if rc == 0 else 4


if __name__ == "__main__":
    raise SystemExit(main())
