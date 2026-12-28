"""Persistent, offline WSLg test user. The primary guest owns all upstream traffic."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import secrets
import shutil
import subprocess as sp
import threading
import time

from lease import Lease

HERE = Path(__file__).resolve().parent
ROOT = Path(os.environ.get('CLAUDE_WSL_ROOT', HERE.parents[1] / 'claude-wsl')).resolve()
BG = runpy.run_path(str(HERE / 'host.py'))
BG['GATEWAY'] = runpy.run_path(str(HERE / 'desktop-gateway.py'), init_globals={'SOURCE_ROOT': ROOT})
STATE = Path(os.environ['LOCALAPPDATA']) / 'Claude-WSL-Anode'
EXE = STATE / 'anode.exe'
PS = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
DIGEST = '257414249fb8a82a550978e0732d7565ccdf9febacc01c3b1d15d2798bab5994'
UPSTREAM = BG['UNPACK_HEADER'] + """
    gw = runpy.run_path('work/tests/desktop-gateway.py')
    if pathlib.Path('request').exists():
        reply = gw['request'](*auth, message=pathlib.Path('request').read_bytes())
        result = json.dumps(reply).encode()
        if auth[2].encode() in result: sys.exit(1)
    else:
        result = gw['models'](auth)
    print('CW_REPLY ' + base64.b64encode(result).decode())
"""


def encode(raw):
    return base64.b64encode(raw).decode('ascii')


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def upstream(expected, message=None):
    require(BG['verified']() == expected, 'Egress changed')
    files = {name: encode((ROOT / name).read_bytes()) for name in
             ('work/linux/claude-desktop-drop', 'work/linux/claude-clipboard-target')}
    files['work/tests/desktop-gateway.py'] = encode((HERE / 'desktop-gateway.py').read_bytes())
    if message:
        files['request'] = encode(message)
    data = json.dumps(BG['GATEWAY']['credentials']()).encode() + b'\n' + json.dumps(files).encode()
    try:
        output = BG['wsl']('/usr/local/sbin/claude-workspace', 'run', expected[0],
                           '/usr/bin/python3', '-IB', '-c', UPSTREAM, 'live', data=data, timeout=28)
    finally:
        require(BG['verified']() == expected, 'Egress changed')
    reply, = [line[9:] for line in output.splitlines() if line.startswith(b'CW_REPLY ')]
    return base64.b64decode(reply, validate=True)


def digest(file):
    with file.open('rb') as source:
        h = hashlib.sha256()
        for chunk in iter(lambda: source.read(1048576), b''):
            h.update(chunk)
        return h.hexdigest()


def build():
    payload = STATE / 'payload'
    payload.mkdir(exist_ok=True)
    with (payload / 'guest.tar').open('xb') as dest:
        sp.run(['wsl.exe', '-d', 'Claude-WSL', '-u', 'claude', '--cd', '/', '--exec',
                '/usr/bin/python3', '-IB', '-'], input=(HERE / 'image.py').read_bytes(),
               stdout=dest, check=True, timeout=240)


class Session:
    def __init__(self, provision=False, send=False):
        require(digest(EXE) == DIGEST, 'Expected attested Anode v0.11.5')
        self.env = dict(os.environ, WSL_UTF8='1')
        self.parent = int(BG['ps']('-Command', '(Get-Process -Id $PID).SessionId'))
        self.run = STATE / secrets.token_hex(16)
        self.path = self.run / 'input'
        self.out = self.path / 'out'
        self.stop = self.run / 'stop.request'
        self.prefix = 'cw' + secrets.token_hex(6)
        self.cmd = [str(EXE), '--channel', self.prefix]
        self.lease = Lease(self.run)
        self.provision = provision
        self.send = send
        self.seat = None
        self.started = False
        self.done = threading.Event()

    def cli(self, *args, timeout=32):
        result = sp.run([*self.cmd, *map(str, args)], env=self.env, capture_output=True,
                        creationflags=sp.CREATE_NO_WINDOW, timeout=timeout)
        require(not result.returncode, 'Anode failed at ' + args[0])
        return result.stdout.decode('utf-8-sig').strip()

    def phases(self):
        return self.lease.phases()

    def check(self):
        require(self.phases()[-1:] == ['ready'] and not self.stop.exists(),
                'Guard no longer ready')
        s = json.loads(self.cli('status', '--json'))
        require(s['state'] == 'ready' and s['agentReady'] and s['session'] != self.parent
                and s['parentSession'] == self.parent and not s['viewerVisible'] and s['viewOnly']
                and s['pointerGuard']['installed'] and (not self.seat or s['session'] == self.seat),
                'Not an isolated seat')
        self.seat = s['session']

    def stage(self, name):
        self.check()
        log = self.out / (name + '.log')
        log.unlink(missing_ok=True)
        self.cli('exec', '--json', '--wait', '500', '--timeout', '850000', '--', PS, '-NoProfile',
                 '-NonInteractive', '-ExecutionPolicy', 'RemoteSigned', '-File', self.run / 'seat.ps1',
                 '-Seat', self.seat, '-ParentSession', self.parent, '-Stage', name)
        end = time.monotonic() + (165 if name == 'install' else 45)
        marker = {'broker': 'READY', 'client': 'host ', 'source': 'source '}.get(name, 'done')
        while time.monotonic() < end and not self.stop.exists():
            lines = log.read_text() if log.exists() else ''
            require('failure' not in lines, 'Failed ' + name + ' ' + lines[-65:])
            if marker in lines:
                return lines
            time.sleep(.2)
        raise TimeoutError(name)

    def prepare(self):
        self.out.mkdir(parents=True)
        shutil.copyfile(HERE / 'seat.ps1', self.run / 'seat.ps1')
        shutil.copyfile(HERE / 'mouse.ps1', self.run / 'mouse.ps1')
        shutil.copyfile(HERE / 'user.ps1', self.path / 'user.ps1')
        shutil.copyfile(HERE / 'FolderView.cs', self.path / 'FolderView.cs')
        for name in ('Clipboard-Files.ps1', 'Clipboard-Files.cs', 'Desktop-Drop.cs', 'Native-Dialogs.cs'):
            shutil.copyfile(ROOT / 'outputs' / name, self.path / name)
        files = [HERE / 'guest.py', HERE / 'desktop-gateway.py']
        files += [ROOT / 'work/linux' / ('claude-' + name) for name in
                  ('native-dialogs', 'desktop-drop', 'clipboard-files', 'clipboard-target')]
        bundle = {f.name: encode(f.read_bytes()) for f in files}
        code = files[0].read_text().partition("if __name__ == '__main__':")[0]
        bootstrap = '\ninstall(' + repr(bundle) + ')\nuser()\nwait_display()\nbroker()\n'
        (self.path / 'install.py').write_text(code + bootstrap, encoding='ascii')
        (self.path / 'models.json').write_text(json.dumps(dict(models=json.loads(self.body), probe=self.send)))
        (self.path / 'prefix').write_text(self.prefix)
        folder = self.path / self.prefix
        folder.mkdir()
        from PIL import Image
        (folder / (self.prefix + 'open.png')).write_bytes(BG['GATEWAY']['sample_png']())
        Image.new('RGB', (64, 64), (24, 152, 54)).save(folder / (self.prefix + 'drop.png'))
        if self.provision:
            image = STATE / 'payload/guest.tar'
            if not image.exists():
                build()
            shutil.copyfile(image, self.path / 'guest.tar')
            (self.path / 'image.sha256').write_text(digest(image).upper())

    def monitor(self):
        try:
            while not self.done.wait(3):
                require(BG['verified']() == self.expected, 'Egress changed')
        except Exception:
            self.stop.touch()

    def start(self):
        require((ROOT / 'outputs/Desktop-Drop.cs').is_file(), 'Set CLAUDE_WSL_ROOT to the trusted project checkout')
        running = BG['run'](['wsl.exe', '--list', '--quiet', '--running'], timeout=90).replace(b'\0', b'')
        require(b'Claude-WSL' in running.splitlines(), 'Start the isolated workspace first')
        self.expected = BG['verified']()
        self.body = upstream(self.expected)
        self.prepare()
        self.lease.start()
        self.guard_requested = True
        threading.Thread(target=self.monitor, daemon=True).start()
        for _ in range(120):
            phase = self.phases()
            require(not any(p.startswith('error') for p in phase), 'Guard refused ' + str(phase))
            if phase and phase[-1] == 'ready':
                break
            time.sleep(.5)
        else:
            raise TimeoutError('Guard')
        sid = (STATE / 'account.sid').read_text()
        require(re.fullmatch('S-1-5-21-[0-9-]+', sid), 'Bad SID')
        (self.path / 'sid.txt').write_text(sid)
        for path, rights in [(self.path, 'RX'), (self.out, 'M')]:
            BG['run'](['icacls.exe', path, '/grant', '*' + sid + ':(OI)(CI)(' + rights + ')'])
        self.started = True
        self.cli('start', '--hidden', '--no-background-rendering', '--state-dir', self.run / 'seat',
                 '--width', 1440, '--height', 900, timeout=60)
        self.check()
        self.env['ANODE_AGENT_ID'] = self.prefix
        lease = json.loads(self.cli('lease', 'acquire', '--ttl', 580, '--wait', 5))
        self.env['ANODE_LEASE_TOKEN'] = lease['leaseToken']
        if self.provision:
            self.stage('install')
            (STATE / 'payload/guest.tar').unlink()
        self.boot()

    def boot(self):
        self.stage('broker')
        log = self.stage('boot')
        self.renderer = int(re.search(r'renderer (\d+)', log)[1])
        (self.path / 'renderer').write_text(str(self.renderer))
        self.host = int(re.search(r'host (\d+)', self.stage('client'))[1])

    def connected(self):
        for _ in range(75):
            lines = (self.out / 'broker.log').read_text().splitlines()
            require(not any(line.startswith('failure') for line in lines), 'Broker exited')
            if 'MODELS' in lines and (not self.send or 'CONNECTED' in lines):
                return
            answer = self.path / 'answer'
            for line in lines:
                if line.startswith('PROBE ') and not answer.exists() and self.send:
                    raw = base64.b64decode(line[6:], validate=True)
                    message = BG['GATEWAY']['probe'](raw, self.body)
                    response = upstream(self.expected, message)
                    tmp = self.path / 'pending'
                    tmp.write_text(encode(response))
                    tmp.replace(answer)
            time.sleep(.6)
        raise TimeoutError('Client did not confirm Gateway')

    def close(self):
        if not getattr(self, 'guard_requested', False):
            self.stop.touch()
            shutil.rmtree(self.run)
            return
        try:
            if self.seat:
                (self.path / 'end').touch()
                self.stage('stop')
        finally:
            try:
                if self.started:
                    try:
                        if 'ANODE_LEASE_TOKEN' in self.env:
                            self.cli('lease', 'release')
                    finally:
                        self.cli('quit')
            finally:
                self.done.set()
                self.lease.release()
                self.stop.touch()
                for _ in range(65):
                    if 'restored' in self.phases():
                        shutil.rmtree(self.run)
                        break
                    time.sleep(.5)
                else:
                    raise RuntimeError('Check RDP and firewall restoration')


def run(provision=False, send=False, progress=print):
    import importlib.util
    spec = importlib.util.spec_from_file_location('exercise', HERE / 'exercise.py')
    ui = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ui)
    session = Session(provision, send)
    try:
        session.start()
        if provision:
            ui.onboard(session)
        session.connected()
        progress('Anode 隐藏会话、独立账户、真实 WSLg Claude 和 Gateway 模型列表')
        if send:
            progress('真实 Gateway 单次连接探测')
        ui.upload(session, digest)
        progress('Windows 原生文件选择、传输哈希及附件缩略图')
        ui.drag(session, digest)
        progress('同账户 Windows Shell 文件夹视图跨窗口 OLE 拖放、传输哈希及两张附件缩略图')
        require(BG['verified']() == session.expected, 'Egress changed')
    finally:
        if session.run.exists():
            session.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--configure-gateway', action='store_true', help='Store the test key via DPAPI')
    parser.add_argument('--provision', action='store_true', help='Import the offline VM once')
    parser.add_argument('--send', action='store_true')
    args = parser.parse_args()
    if args.configure_gateway:
        BG['GATEWAY']['credentials'](configure=True)
    else:
        run(args.provision, args.send)
        print('测试已完成，守护任务已恢复系统设置。')
