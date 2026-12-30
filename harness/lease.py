"""Demand start only. The installed guard never takes a script path or command."""
import json
import os
from pathlib import Path
import subprocess
import time
import winreg

DIR = Path(os.environ['ProgramFiles']) / 'AnodeWslgTests'
KEY = r'Software\AnodeWslgTests'
TASK = 'AnodeWslgTests-Guard'


class Lease:
    def __init__(self, run):
        self.tag = run.name

    def start(self):
        config = json.loads((DIR / 'identity.json').read_bytes())
        if config['test'] != (Path(os.environ['LOCALAPPDATA']) / 'Claude-WSL-Anode/account.sid').read_text():
            raise RuntimeError('Wrong account binding')
        gate = getattr(self, 'admission', None)
        if gate is not None:
            if gate.queue.handle is None or gate.queue.handle.closed or gate.before is None:
                raise RuntimeError('Desktop admission expired')
        else:
            from desktop_queue import try_lock
            self.lock = try_lock(Path(os.environ['LOCALAPPDATA']) / 'Claude-WSL-Anode')
            if not self.lock:
                raise RuntimeError('Another hidden desktop is busy')
        # WSL startup and model discovery can outlast the guard's 45 s window.
        # Timestamp the actual request without extending its validity.
        self.request = f'{self.tag}-{os.getpid()}-{int(time.time())}'
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, KEY) as key:
            winreg.SetValueEx(key, 'Request', 0, winreg.REG_SZ, self.request)
        try:
            subprocess.run([Path(os.environ['SystemRoot']) / 'System32/schtasks.exe', '/Run', '/TN', TASK],
                           capture_output=True, check=True, timeout=10)
        except BaseException:
            self.release()
            raise

    def release(self):
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, KEY) as key:
            try:
                if winreg.QueryValueEx(key, 'Request')[0] == self.request:
                    winreg.DeleteValue(key, 'Request')
            except FileNotFoundError:
                pass

    def phases(self):
        try:
            rows = (DIR / 'phase.txt').read_text().splitlines()
        except (PermissionError, FileNotFoundError):
            return []
        return [row[33:] for row in rows if row.startswith(self.tag + ' ')]
