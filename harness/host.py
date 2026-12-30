import argparse
import base64
import ipaddress
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import time

UNPACK_HEADER = """
import base64, json, os, pathlib, runpy, sys, tempfile
if os.geteuid() == 0: sys.exit(1)
with tempfile.TemporaryDirectory(prefix='cw-bg-', dir='/tmp') as tmp:
    os.chdir(tmp)
    os.environ['HOME'] = tmp
    for key in ('DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY', 'DBUS_SESSION_BUS_ADDRESS', 'XDG_RUNTIME_DIR'):
        os.environ.pop(key, None)
    # Credential envelope stays in memory and is never extracted with the source bundle.
    auth = json.loads(sys.stdin.buffer.readline()) if sys.argv[1] == 'live' else None
    for name, data in json.load(sys.stdin.buffer).items():
        path = pathlib.Path(name)
        if path.is_absolute() or '..' in path.parts: sys.exit(1)
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(base64.b64decode(data, validate=True))
"""
class Unavailable(Exception):
    pass


class EgressUnavailable(Unavailable):
    pass


def run(args, data=b'', timeout=30):
    result = subprocess.run(args, input=data, capture_output=True, timeout=timeout,
                            creationflags=subprocess.CREATE_NO_WINDOW,
                            env=dict(os.environ, WSL_UTF8='1'))
    if result.returncode:
        # Avoid forwarding arbitrary application output, profile names or egress details.
        missing = re.search(rb'(?m)^CW_UNAVAILABLE ([a-zA-Z0-9/ -]+)\r?$', result.stdout)
        if missing:
            raise Unavailable('缺少组件 ' + missing[1].decode('ascii'))
        status = re.search(rb'(?m)^CW_GATEWAY_HTTP (\d{3})\r?$', result.stdout)
        if status:
            code = status[1].decode('ascii')
            hint = '，请核对权限或运行 --configure-gateway' if code in ('401', '403') else ''
            raise Unavailable('Gateway 返回 HTTP ' + code + hint)
        ui = re.search(rb'(?m)^CW_WIN_STEP (ready|prepare|send|reply) (\d+)\r?$', result.stdout)
        if ui:
            raise Unavailable('独立窗口控件未就绪，步骤 ' + ui[1].decode() + ' (' + ui[2].decode() + ')')
        for marker, reason in ((b'CW_PROFILE_BUSY', '专用配置正被另一次测试使用'),
                               (b'CW_CREDENTIALS', '请核对 Windows Gateway 及 --configure-gateway 配置'),
                               (b'CW_CHAT_FAILED', '已尝试提交，未确认聊天回复，不自动重发'),
                               (b'CW_CHAT_MISSING', '未收到含本轮测试文字与原始 PNG 的请求，未转发聊天'),
                               (b'CW_NO_PROBE', '未确认客户端的单次 Gateway 连接探测，禁止自动重发'),
                               (b'CW_NO_MODELS', '网关没有返回可识别的 Claude 模型'),
                               (b'CW_NOT_CONNECTED', 'Linux 客户端没有读取 Gateway 模型列表')):
            if marker in result.stdout.splitlines():
                raise Unavailable(reason)
        frames = re.findall(rb'/(test-[a-z-]+\.py|claude-[a-z-]+)", line (\d+), in (\w+)', result.stderr)
        location = ' / '.join('%s:%s %s' % tuple(t.decode('ascii') for t in frame)
                              for frame in frames[:3])
        raise RuntimeError('子进程退出码 %d %s' % (result.returncode, location))
    return result.stdout


def ps(*args):
    powershell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    return run([powershell, '-NoProfile', '-NonInteractive', '-STA', *args])


def wsl(*args, data=b'', timeout=20):
    return run(['wsl.exe', '-d', 'Claude-WSL', '-u', 'root', '--cd', '/', '--exec', *args],
               data, timeout)


def verified():
    status = json.loads(wsl('/usr/local/sbin/claude-egress-guard', 'status'))
    expected = status.get('expected_ip')
    probes = status.get('probes', [])
    good = {p['endpoint'] for p in probes if p.get('ok') and p.get('ip') == expected}
    checks = {
        'closed': status.get('open') is True,
        'monitor': status.get('monitor_alive') is True,
        'unverified': status.get('reason') == 'verified',
        'expected IP': bool(expected),
        f'probes={len(good)}/2': len(good) >= 2,
        'stale': 0 <= time.time() - status.get('verified_at', 0) < 12,
        'no lease': 'expires' in status.get('kernel_lease', ''),
        'IP mismatch': not any(p.get('ip') and p['ip'] != expected for p in probes),
    }
    failures = [label for label, ok in checks.items() if not ok]
    if failures:
        raise EgressUnavailable('固定出口未通过核验，禁止联网测试 (' + ', '.join(failures) + ')')
    return str(ipaddress.IPv4Address(status['gateway'])), str(ipaddress.IPv4Address(expected))
