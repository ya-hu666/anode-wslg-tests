"""Stream just the verified Code runtime from the Linux test profile into the offline VM."""
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import sys
import tempfile

CACHE = Path.home() / '.local/state/claude-wsl-gateway-tests/Claude-3p/claude-code'
VERSION = r'\d+\.\d+\.\d+'
HASH = '[0-9a-f]{64}'


def isolated():
    if not os.getuid() or socket.if_nameindex() != [(1, 'lo')]:
        raise RuntimeError('Unprivileged offline namespace required')


def metadata(version, receipt, digest, size):
    if (not re.fullmatch(VERSION, version) or not re.fullmatch(HASH, receipt)
            or not re.fullmatch(HASH, digest) or type(size) is not int or not 1000000 < size < 600000000):
        raise RuntimeError('Invalid Code runtime metadata')
    return [version, receipt, digest, size]


def checksum(stream):
    h = hashlib.sha256()
    while chunk := stream.read(1024 * 1024):
        h.update(chunk)
    return h.hexdigest()


def export_runtime():
    isolated()
    versions = []
    for path in CACHE.glob('*/*/claude'):
        version = path.parent.parent.name
        if (path.resolve() == path and re.fullmatch(VERSION, version)
                and re.fullmatch('[0-9a-f]{12}', path.parent.name) and path.is_file()):
            versions.append((tuple(map(int, version.split('.'))), path))
    if not versions:
        raise RuntimeError('Missing test profile Code cache')
    binary = max(versions)[1]
    for path in (binary, binary.with_name('.verified'), binary.with_name('.payload')):
        if (path.resolve() != path or not path.is_file() or path.stat().st_uid != os.getuid()
                or path.stat().st_mode & 0o022 or (path != binary and path.stat().st_size > 512)):
            raise RuntimeError('Unsafe cache entry')
    receipt = binary.with_name('.verified').read_text()
    payload = json.loads(binary.with_name('.payload').read_bytes())
    size = binary.stat().st_size
    with binary.open('rb') as source:
        digest = checksum(source)
        source.seek(0)
        if (not receipt.startswith(binary.parent.name) or payload != dict(sha256=digest, size=size)
                or source.read(4) != b'\x7fELF'):
            raise RuntimeError('Invalid binary or receipt')
        header = metadata(binary.parent.parent.name, receipt, digest, size)
        source.seek(0)
        print(json.dumps(header), flush=True)
        while chunk := source.read(1024 * 1024):
            sys.stdout.buffer.write(chunk)


def receive_runtime():
    isolated()
    if Path.home() != Path('/home/claude') or Path('/etc/cw-anode').read_bytes() != b'1\n':
        raise RuntimeError('Wrong offline guest')
    version, receipt, digest, size = metadata(*json.loads(sys.stdin.buffer.readline(512)))
    dest = CACHE / version / receipt[:12]
    if dest.resolve() != dest:
        raise RuntimeError('Unsafe destination')
    dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=dest.parent) as folder:
        stage = Path(folder)
        binary = stage / 'claude'
        h = hashlib.sha256()
        left = size
        with binary.open('xb') as output:
            while left:
                buf = sys.stdin.buffer.read(min(left, 1024 * 1024))
                if not buf:
                    raise EOFError()
                h.update(buf)
                output.write(buf)
                left -= len(buf)
        if h.hexdigest() != digest:
            raise RuntimeError('Bad runtime transfer')
        binary.chmod(0o755)
        (stage / '.verified').write_text(receipt)
        (stage / '.payload').write_text(json.dumps(dict(sha256=digest, size=size), indent=2))
        if (dest / 'claude').exists():
            if (dest / 'claude').is_symlink():
                raise RuntimeError('Unexpected runtime link')
            with (dest / 'claude').open('rb') as existing:
                if checksum(existing) != digest:
                    raise RuntimeError('Unexpected installed binary')
        else:
            # An earlier blocked download can leave an empty version directory.
            # Linux rename replaces only an empty directory, never other files.
            stage.rename(dest)
    print('CODE_READY', flush=True)
