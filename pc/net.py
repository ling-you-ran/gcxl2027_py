# -*- coding: utf-8 -*-
"""上位机网络自适应

比赛现场网络会变。策略：
    1. 先试已知地址（192.168.1.123 / .128）
    2. 不行就扫本机所在网段的 22 端口
    3. 还不行才切热点 Linght，再找一遍

注意
    Windows 上 `netsh wlan connect` 需要管理员权限和定位权限，
    普通权限调用会失败。所以切热点失败时本模块会提示用
    `pc\\切热点.bat`（会自动请求管理员权限）。

用法
    import net
    ip = net.ensure_board()

命令行
    py net.py status    看网络状态
    py net.py find      找板子
    py net.py join      切热点
"""

import os
import socket
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

# ───────────────────────── 配置 ─────────────────────────
HOTSPOT_SSID = "Linght"
HOTSPOT_PW = "576981268"

KNOWN_HOSTS = ["192.168.1.123", "192.168.1.128"]

SSH_PORT = 22
USER = "radxa"
PW = "radxa"

_CACHE = {"host": None, "t": 0.0}
_CACHE_TTL = 30.0


# ───────────────────────── 基础 ─────────────────────────
def _ps(cmd, timeout=25):
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                           capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
        return p.stdout or ""
    except Exception:
        return ""


def port_open(ip, port=SSH_PORT, timeout=1.5):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        return s.connect_ex((ip, port)) == 0
    finally:
        s.close()


def local_ips():
    out = _ps("Get-NetIPAddress -AddressFamily IPv4 | "
              "Where-Object {$_.IPAddress -notmatch '^127\\.' "
              "-and $_.IPAddress -notmatch '^169\\.254\\.'} | "
              "ForEach-Object { $_.IPAddress }")
    return [l.strip() for l in out.splitlines() if l.strip()]


def wifi_name():
    """当前无线网络名（不需要管理员）"""
    out = _ps("Get-NetConnectionProfile | "
              "Where-Object {$_.InterfaceAlias -match 'WLAN|Wi-Fi|无线'} | "
              "ForEach-Object { $_.Name }")
    name = out.strip().splitlines()
    return name[0].strip() if name else ""


def wifi_profiles():
    out = _ps("netsh wlan show profiles")
    names = []
    for line in out.splitlines():
        if ":" in line:
            tail = line.split(":", 1)[-1].strip()
            if tail and " " not in tail[:1]:
                names.append(tail)
    return names


# ───────────────────────── 切热点 ─────────────────────────
_PROFILE_XML = """<?xml version="1.0"?>
<WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1">
  <name>{ssid}</name>
  <SSIDConfig><SSID><name>{ssid}</name></SSID></SSIDConfig>
  <connectionType>ESS</connectionType>
  <connectionMode>auto</connectionMode>
  <MSM><security>
    <authEncryption>
      <authentication>WPA2PSK</authentication>
      <encryption>AES</encryption>
      <useOneX>false</useOneX>
    </authEncryption>
    <sharedKey>
      <keyType>passPhrase</keyType>
      <protected>false</protected>
      <keyMaterial>{pw}</keyMaterial>
    </sharedKey>
  </security></MSM>
</WLANProfile>
"""


def _is_admin():
    try:
        return subprocess.run(
            ["net", "session"], capture_output=True, timeout=8).returncode == 0
    except Exception:
        return False


def join_hotspot(ssid=HOTSPOT_SSID, pw=HOTSPOT_PW, wait=25.0, verbose=True):
    def log(m):
        if verbose:
            print(m)

    if wifi_name().lower() == ssid.lower():
        log("  已经连在 %s 上" % ssid)
        return True

    if not _is_admin():
        log("  切 WiFi 需要管理员权限，当前不是管理员")
        log("  请右键以管理员运行：pc\\切热点.bat")
        log("  或者手动连一次 %s（密码 %s）" % (ssid, pw))
        return False

    if ssid not in wifi_profiles():
        log("  创建 %s 的配置" % ssid)
        path = os.path.join(os.environ.get("TEMP", "."), "_wlan.xml")
        with open(path, "w", encoding="utf-8") as f:
            f.write(_PROFILE_XML.format(ssid=ssid, pw=pw))
        _ps('netsh wlan add profile filename="%s" user=all' % path)
        try:
            os.remove(path)
        except Exception:
            pass

    log("  连接 %s ..." % ssid)
    out = _ps('netsh wlan connect name="%s" ssid="%s"' % (ssid, ssid))
    if "error" in out.lower() and "完成" not in out:
        log("  netsh 返回: %s" % out.strip()[:200])

    t0 = time.time()
    while time.time() - t0 < wait:
        time.sleep(1.5)
        if wifi_name().lower() == ssid.lower() and local_ips():
            log("  已连上 %s，本机 IP %s" % (ssid, ", ".join(local_ips())))
            return True
    log("  连接 %s 超时或失败" % ssid)
    return False


# ───────────────────────── 找板子 ─────────────────────────
def verify_board(ip, timeout=5):
    """确认是板子，返回 hostname；不是返回 None"""
    try:
        import paramiko
        c = paramiko.SSHClient()
        c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        c.connect(ip, port=SSH_PORT, username=USER, password=PW,
                  timeout=timeout, banner_timeout=timeout + 2,
                  auth_timeout=timeout + 2,
                  look_for_keys=False, allow_agent=False)
        _i, o, _e = c.exec_command("hostname", timeout=6)
        name = o.read().decode("utf-8", "replace").strip().lower()
        c.close()
        return name
    except Exception:
        return None


def _sweep(prefix, verbose=True):
    import concurrent.futures as cf
    hosts = ["%s.%d" % (prefix, i) for i in range(1, 255)]
    found = []
    try:
        with cf.ThreadPoolExecutor(max_workers=96) as ex:
            futs = {ex.submit(port_open, h, SSH_PORT, 0.9): h for h in hosts}
            for f in cf.as_completed(futs, timeout=15):
                try:
                    if f.result():
                        found.append(futs[f])
                except Exception:
                    pass
    except Exception:
        pass
    if verbose and found:
        print("  %s.x 上有 SSH: %s" % (prefix, ", ".join(sorted(found))))
    return sorted(found)


def _search(known_first=True, verbose=True):
    def log(m):
        if verbose:
            print(m)

    if known_first:
        for ip in KNOWN_HOSTS:
            if port_open(ip):
                name = verify_board(ip)
                if name:
                    log("  %s 可用（hostname=%s）" % (ip, name))
                    return ip

    for ip in local_ips():
        prefix = ip.rsplit(".", 1)[0]
        for cand in _sweep(prefix, verbose):
            name = verify_board(cand)
            if name and ("rock" in name or "radxa" in name):
                log("  %s 网段找到板子 %s（%s）" % (prefix, cand, name))
                return cand
    return None


def ensure_board(verbose=True, force_hotspot=False, use_cache=True):
    """返回可用板子 IP；找不到返回 None"""
    now = time.time()
    if (use_cache and _CACHE["host"]
            and now - _CACHE["t"] < _CACHE_TTL and port_open(_CACHE["host"])):
        return _CACHE["host"]

    if verbose:
        print("当前无线: %s" % (wifi_name() or "（未连接）"))

    ip = None
    if not force_hotspot:
        ip = _search(verbose=verbose)
        if not ip and verbose:
            print("  当前网络找不到板子")

    if not ip:
        if verbose:
            print("切换到热点 %s" % HOTSPOT_SSID)
        if join_hotspot(verbose=verbose):
            ip = _search(verbose=verbose)

    if ip:
        _CACHE["host"] = ip
        _CACHE["t"] = now
    return ip


# ───────────────────────── 命令行 ─────────────────────────
def _main():
    act = sys.argv[1] if len(sys.argv) > 1 else "status"
    if act == "status":
        print("无线网络 : %s" % (wifi_name() or "（未连接）"))
        print("本机 IP  : %s" % ", ".join(local_ips() or ["（无）"]))
        for ip in KNOWN_HOSTS:
            print("  %-16s SSH %s" % (ip, "通" if port_open(ip) else "不通"))
        print("管理员   : %s" % ("是" if _is_admin() else "否"))
    elif act == "find":
        print("板子: %s" % (ensure_board() or "未找到"))
    elif act == "join":
        print("切热点: %s" % ("成功" if join_hotspot() else "失败"))
    else:
        print(__doc__)


if __name__ == "__main__":
    _main()
