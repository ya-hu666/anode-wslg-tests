"""Stream the installed Linux client and its system dependencies, never export a running distro."""
import io
import os
from pathlib import Path
import sys
import tarfile
import uuid


def trusted(item):
    if item.uid or (not item.issym() and item.mode & 0o022):
        raise ValueError(f'Untrusted system file {item.name}')
    if not (item.isfile() or item.issym() or item.isdir() or item.islnk()):
        raise ValueError('Unexpected system file type')
    if item.name != 'usr/lib/claude-desktop/chrome-sandbox':
        item.mode &= 0o777
    if '__pycache__' not in item.name and not item.name.endswith('/sitecustomize.py'):
        return item


def entry(name, data=None, uid=0, mode=None):
    item = tarfile.TarInfo(name)
    item.uid = item.gid = uid
    item.mode = mode or (0o755 if data is None else 0o644)
    if data is None:
        item.type = tarfile.DIRTYPE
        image.addfile(item)
    else:
        raw = data.encode()
        item.size = len(raw)
        image.addfile(item, io.BytesIO(raw))


if __name__ == '__main__':
    if os.getuid() == 0 or sys.version_info[:2] != (3, 12) or os.uname().machine != 'x86_64':
        raise SystemExit('Expected the unprivileged Ubuntu 24.04 guest')
    os.chdir('/')
    with tarfile.open(fileobj=sys.stdout.buffer, mode='w|', bufsize=1024 * 1024) as image:
        for folder in ('usr', 'usr/bin', 'usr/sbin', 'usr/lib', 'usr/local', 'usr/local/libexec',
                       'usr/local/sbin', 'usr/share', 'etc', 'dev', 'sys', 'proc', 'run', 'mnt',
                       'root', 'var', 'var/lib', 'var/cache', 'home', 'opt'):
            entry(folder)
        entry('tmp', mode=0o1777)
        entry('home/claude', uid=1000, mode=0o700)
        entry('etc/passwd', 'root:x:0:0:root:/root:/bin/bash\nclaude:x:1000:1000:Test:/home/claude:/bin/bash\n')
        entry('etc/group', 'root:x:0:\nclaude:x:1000:\n')
        entry('etc/nsswitch.conf', 'passwd: files\ngroup: files\nhosts: files\n')
        entry('etc/hosts', '127.0.0.1 localhost\n::1 localhost\n')
        entry('etc/fstab', '')
        entry('etc/resolv.conf', '')
        entry('etc/machine-id', uuid.uuid4().hex + '\n')
        entry('etc/cw-anode', '1\n')
        entry('etc/wsl.conf', """[automount]
enabled=false
mountFsTab=false
[network]
generateHosts=false
generateResolvConf=false
[interop]
enabled=false
appendWindowsPath=false
[boot]
systemd=false
[user]
default=claude
""")
        for name in ('bin', 'lib', 'lib64', 'sbin', 'etc/fonts', 'etc/os-release', 'usr/lib/os-release',
                     'usr/lib64', 'usr/lib/claude-desktop', 'usr/lib/x86_64-linux-gnu',
                     'usr/lib/locale', 'usr/lib/python3.12', 'usr/lib/python3/dist-packages/gi',
                     'usr/share/fonts', 'usr/share/fontconfig', 'usr/share/glib-2.0',
                     'usr/share/icons', 'usr/share/mime', 'usr/share/X11', 'usr/share/themes',
                     'usr/share/dbus-1/session.conf'):
            image.add(name, filter=trusted)
        for name in ('sh', 'dash', 'bash', 'python3', 'python3.12', 'env', 'true', 'false', 'ls', 'cat',
                     'id', 'mount', 'umount', 'mkdir', 'readlink', 'uname', 'sleep', 'setpriv', 'getent',
                     'dbus-run-session', 'dbus-daemon', 'dbus-uuidgen', 'dbus-launch', 'fc-cache',
                     'fc-list', 'fc-match', 'xdg-mime', 'xdg-settings'):
            image.add(Path('usr/bin') / name, filter=trusted)
