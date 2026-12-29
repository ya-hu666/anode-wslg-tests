"""No VM, desktop or real profile access."""
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import code_runtime as runtime


class Runtime(unittest.TestCase):
    def test_paths_size_and_hash(self):
        valid = ['2.1.358', '1' * 64, 'a' * 64, 2000000]
        self.assertEqual(runtime.metadata(*valid), valid)
        for index, value in [(0, '../etc'), (1, '1' * 63), (2, 'z' * 64), (3, True), (3, 700000000)]:
            bad = valid.copy()
            bad[index] = value
            with self.assertRaises(RuntimeError):
                runtime.metadata(*bad)

    def test_nonisolated_or_root(self):
        with patch.object(runtime.os, 'getuid', return_value=0, create=True):
            with self.assertRaises(RuntimeError):
                runtime.isolated()
        with patch.object(runtime.os, 'getuid', return_value=1000, create=True), \
                patch.object(runtime.socket, 'if_nameindex', return_value=[(1, 'lo'), (2, 'eth0')]):
            with self.assertRaises(RuntimeError):
                runtime.isolated()

    def test_offline_copy_only_transfers_runtime(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(runtime, 'isolated'):
            root = Path(temp).resolve()
            cache = root / 'source'
            folder = cache / '2.1.358' / ('1' * 12)
            folder.mkdir(parents=True)
            binary = b'\x7fELF' + b'x' * 1100000
            (folder / 'claude').write_bytes(binary)
            (folder / '.verified').write_text('1' * 64)
            payload = dict(sha256=hashlib.sha256(binary).hexdigest(), size=len(binary))
            (folder / '.payload').write_text(json.dumps(payload))
            (folder / 'unrelated').write_bytes(b'not a runtime')
            buf = io.BytesIO()
            with patch.object(runtime, 'CACHE', cache), patch.object(sys, 'stdout', io.TextIOWrapper(buf)) as stream, \
                    patch.object(runtime.os, 'getuid', return_value=folder.stat().st_uid, create=True):
                for path in folder.iterdir():
                    path.chmod(0o444)
                try:
                    runtime.export_runtime()
                    self.assertNotIn(b'not a runtime', buf.getvalue())
                    wire = buf.getvalue()
                finally:
                    for path in folder.iterdir():
                        path.chmod(0o644)
                    stream.detach()
            with patch.object(runtime, 'CACHE', root / 'dest'), \
                    patch.object(Path, 'home', return_value=Path('/home/claude')), \
                    patch.object(Path, 'read_bytes', return_value=b'1\n'):
                for packet in (wire[:-1] + b'y', wire[:-128]):
                    with patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(packet))):
                        with self.assertRaises((RuntimeError, EOFError)):
                            runtime.receive_runtime()
                for _ in range(2):
                    with patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(wire + b'stop\n'))):
                        runtime.receive_runtime()
                        self.assertEqual(sys.stdin.buffer.readline(), b'stop\n')
            self.assertEqual((root / 'dest' / folder.relative_to(cache) / 'claude').read_bytes(), binary)


if __name__ == '__main__':
    unittest.main()
