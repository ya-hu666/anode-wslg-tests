#!/usr/bin/python3 -I
"""Offline test VM. Only allow the two launch forms emitted by the production Windows bridges."""
import base64
import json
import os
from pathlib import Path
import runpy
import sys
import threading
import time

LIB = Path('/usr/local/libexec')
STATE = Path('/run/claude-workspace')
HOME = Path('/home/claude')
APP = '/usr/lib/claude-desktop/claude-desktop'


def offline():
    if Path('/etc/cw-anode').read_bytes() != b'1\n' or os.path.exists('/mnt/c/Windows'):
        raise RuntimeError('Wrong test system')
    if (os.listdir('/sys/class/net') != ['lo'] or len(Path('/proc/net/route').read_text().splitlines()) > 1
            or os.environ.get('DISPLAY') != ':0'):
        raise RuntimeError('Expected private WSLg without networking')


def install(bundle):
    offline()
    if os.getuid() or not os.access(APP, os.X_OK):
        raise RuntimeError('Missing packaged app')
    paths = {'guest.py': Path('/usr/local/sbin/claude-workspace')}
    for name in ('desktop-gateway.py', 'claude-native-dialogs', 'claude-desktop-drop',
                 'claude-clipboard-target', 'claude-clipboard-files'):
        paths[name] = LIB / name
    STATE.mkdir(exist_ok=True)
    (STATE / 'inspect-enabled').unlink(missing_ok=True)
    if 'accessible.py' in bundle:
        paths['accessible.py'] = LIB / 'accessible.py'
        paths['daemon'] = STATE / 'at-spi2-registryd'
    if 'preview-notify.py' in bundle:
        for name in ('preview-notify.py', 'preview-attention.py', 'preview-ime.py'):
            paths[name] = LIB / name
        paths['daemon'] = STATE / 'at-spi2-registryd'
    for name, target in paths.items():
        tmp = target.with_suffix('.new')
        with tmp.open('xb') as stream:
            stream.write(base64.b64decode(bundle[name], validate=True))
        tmp.chmod(0o755)
        tmp.replace(target)
    if 'accessible.py' in bundle:
        (STATE / 'inspect-enabled').touch()
    (STATE / 'netns-id').write_text(os.readlink('/proc/self/ns/net'))
    print('CW_OFFLINE', flush=True)


def wait_display():
    import ctypes as C
    x = C.CDLL('libX11.so.6')
    x.XOpenDisplay.restype = C.c_void_p
    for _ in range(28):
        display = C.c_void_p(x.XOpenDisplay(None))
        if display:
            size = x.XDisplayWidth(display, 0), x.XDisplayHeight(display, 0)
            x.XCloseDisplay(display)
            if size == (1440, 900):
                return
        time.sleep(.4)
    raise RuntimeError('Expected 1440x900 Xwayland')


def user():
    offline()
    if os.readlink('/proc/self/ns/net') != (STATE / 'netns-id').read_text():
        raise RuntimeError('Unexpected namespace')
    os.umask(0o077)
    os.setgroups([])
    os.setgid(1000)
    os.setuid(1000)
    os.chdir(HOME)
    runtime = HOME / '.cw-runtime'
    runtime.mkdir(mode=0o700, exist_ok=True)
    os.environ.clear()
    os.environ.update(HOME=str(HOME), USER='claude', LOGNAME='claude', LANG='C.UTF-8',
                      PATH='/usr/bin:/bin', DISPLAY=':0', XDG_RUNTIME_DIR=str(runtime),
                      XDG_CURRENT_DESKTOP='GNOME', GDK_BACKEND='x11', ELECTRON_OZONE_PLATFORM_HINT='x11',
                      XDG_CONFIG_HOME=str(HOME / '.local/state/claude-wsl-gateway-tests'))


def ime_profile(config, profile):
    if os.getuid() != 1000:
        raise RuntimeError('Expected offline test user')
    folder = (HOME / '.config/fcitx5').resolve()
    if not folder.is_relative_to(HOME):
        raise RuntimeError('Unexpected config path')
    folder.mkdir(parents=True, exist_ok=True)
    for key, encoded in [('config', config), ('profile', profile)]:
        target = folder / key
        data = base64.b64decode(encoded, validate=True)
        if target.is_symlink() or (target.exists() and target.read_bytes() != data):
            raise RuntimeError('Preserve existing test IME config')
        if not target.exists():
            with target.open('xb') as out:
                out.write(data)


def line():
    raw = sys.stdin.buffer.readline(2**21)
    if not raw.endswith(b'\n'):
        raise EOFError()
    return raw.strip().removeprefix(b'\xef\xbb\xbf')


def snapshot():
    import socket
    try:
        with socket.socket(socket.AF_UNIX) as conn:
            conn.settimeout(5)
            conn.connect(str(Path(os.environ['XDG_RUNTIME_DIR']) / 'inspect.sock'))
            with conn.makefile('rb') as stream:
                body = stream.read(262145)
                if len(body) > 262144:
                    return {'state': 'observation too large'}
                return json.loads(body)
    except (OSError, ValueError):
        return {'state': 'observer unavailable'}


def broker():
    gateway = runpy.run_path(str(LIB / 'desktop-gateway.py'))
    settings = json.loads(line())
    marker = Path(os.environ['XDG_RUNTIME_DIR']) / 'ready'
    auth = ('', '', os.urandom(24).hex()) if settings['probe'] else None
    reply = threading.Event()
    response = []

    def relay(message):
        print('PROBE ' + base64.b64encode(message).decode(), flush=True)
        if not reply.wait(35):
            raise TimeoutError()
        return response[0]

    delivered = threading.Event()

    def forward_turn(index):
        if not reply.is_set():
            raise ValueError('No successful probe')
        print('TURN ' + str(index), flush=True)
        if not delivered.wait(50):
            raise TimeoutError()
        return response[1]

    chat = gateway['TextTurn'](settings['prompt'], forward_turn) if settings.get('prompt') else None
    body = json.dumps(settings['models']).encode()
    with gateway['catalog'](body, marker, auth, chat=chat, relay=relay) as (url, token, seen, sent):
        with gateway['profile'](url, token):
            print('READY', flush=True)

            def observe():
                if seen.wait(100):
                    print('MODELS', flush=True)
                if auth and sent.wait(55):
                    print('CONNECTED', flush=True)
                    if chat and chat.done.wait(200):
                        print('DELIVERED', flush=True)
            threading.Thread(target=observe, daemon=True).start()
            while True:
                value = line()
                if value == b'stop':
                    break
                if value in (b'observe', b'hashes') and not auth and settings.get('samplePrefix'):
                    offline()
                    data = snapshot() if value == b'observe' else samples(settings['samplePrefix'])
                    payload = json.dumps(data, ensure_ascii=False).encode()
                    print('EVIDENCE ' + base64.b64encode(payload).decode(), flush=True)
                    continue
                if not auth or delivered.is_set() or (reply.is_set() and not chat):
                    raise ValueError('Unexpected response')
                response.append(json.loads(base64.b64decode(value, validate=True)))
                (delivered if reply.is_set() else reply).set()


def launch(args):
    if args[:2] != ['run', '127.0.0.1']:
        raise ValueError('Unexpected invocation')
    native = ['/usr/bin/env', 'CLAUDE_NATIVE_DIALOGS=1', '/usr/local/bin/claude-desktop']
    alerts = native[:2] + ['CLAUDE_DESKTOP_ALERTS=auto', 'CLAUDE_DESKTOP_XIM=1'] + native[2:]
    if args[2:] in (native, alerts):
        if args[2:] == alerts:
            os.environ.update(CLAUDE_DESKTOP_ALERTS='auto', CLAUDE_DESKTOP_XIM='1')
        entry = 'accessible.py' if (STATE / 'inspect-enabled').exists() and args[2:] == native else 'claude-native-dialogs'
        cmd = ['/usr/bin/dbus-run-session', '--', '/usr/bin/python3', '-I', str(LIB / entry),
               APP, '--password-store=basic', '--ozone-platform=x11', '--disable-quic',
               '--proxy-server=http://127.0.0.1:3128', '--proxy-bypass-list=localhost;127.0.0.1;[::1]']
    elif args[2:4] == [str(LIB / 'claude-clipboard-files'), 'drop'] and args[4:] in (['none'], ['select']):
        cmd = args[2:]
    else:
        raise ValueError('Unsupported launch form')
    os.execv(cmd[0], cmd)


def samples(prefix, cleanup=False):
    import hashlib
    import re
    if not re.fullmatch('cw[a-f0-9]{12}', prefix):
        raise ValueError('Bad sample prefix')
    matches = {}
    for file in (HOME / 'Downloads/Imports').glob('*/' + prefix + '*.png'):
        if file.is_symlink() or file.parent.is_symlink() or file.name in matches:
            raise ValueError('Ambiguous imported sample')
        if file.is_file() and file.stat().st_size < 65536:
            matches[file.name] = hashlib.sha256(file.read_bytes()).hexdigest()
            if cleanup and file.name in (prefix + 'open.png', prefix + 'drop.png'):
                file.unlink()
                if not any(file.parent.iterdir()):
                    file.parent.rmdir()
    return matches


if __name__ == '__main__':
    user()
    args = sys.argv[1:]
    if args == ['broker']:
        broker()
    elif args[:1] in (['samples'], ['cleanup']):
        print(json.dumps(samples(args[1], args[0] == 'cleanup')))
    else:
        launch(args)
