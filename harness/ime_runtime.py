"""Export only packaged input-method files from a network-less Linux namespace."""
import hashlib
import io
import os
from pathlib import Path
import socket
import sys
import tarfile


def allowed(name):
    p = Path(name)
    return ('..' not in p.parts and not p.is_absolute() and
            (name in ('usr/bin/fcitx5', 'usr/share/libime/sc.dict') or
             p.is_relative_to('usr/share/fcitx5') or p.is_relative_to('usr/share/X11/xkb')))


def export():
    if not os.getuid() or socket.if_nameindex() != [(1, 'lo')]:
        raise RuntimeError('Expected isolated guest')
    os.chdir('/')
    with tarfile.open(fileobj=sys.stdout.buffer, mode='w|gz') as archive:
        for name in ('usr/bin/fcitx5', 'usr/share/libime/sc.dict', 'usr/share/fcitx5', 'usr/share/X11/xkb'):
            root = Path(name)
            for p in sorted(root.rglob('*')) if root.is_dir() else [root]:
                if not p.is_file() or p.is_symlink():
                    continue
                st = p.stat()
                if p.resolve() != Path('/') / p or st.st_uid or st.st_mode & 0o022 or not allowed(str(p)):
                    raise RuntimeError('Unsafe IME component')
                archive.add(p, recursive=False)


def install_ime(size, digest):
    if os.getuid() or not 0 < size < 32000000 or Path('/etc/cw-anode').read_bytes() != b'1\n':
        raise RuntimeError('Expected offline test VM')
    data = sys.stdin.buffer.read(size)
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise RuntimeError('IME transfer mismatch')
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as archive:
        for item in archive:
            if not item.isfile() or not allowed(item.name) or item.size > 16000000:
                raise RuntimeError('Invalid IME component')
            path = Path('/') / item.name
            if path.resolve() != path:
                raise RuntimeError('Unexpected guest link')
            content = archive.extractfile(item).read()
            if path.exists():
                if path.read_bytes() != content:
                    raise RuntimeError('Different installed IME file')
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('xb') as out:
                out.write(content)
            path.chmod(0o755 if item.name == 'usr/bin/fcitx5' else 0o644)


if __name__ == '__main__':
    export()
