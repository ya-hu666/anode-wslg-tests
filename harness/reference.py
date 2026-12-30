"""Fixed Windows Claude comparison job. Executed only inside the verified child session."""
import ctypes
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import time


def main():
    owner, seat, checkout, run = sys.argv[1:]
    current = ctypes.c_ulong()
    if (not ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(current))
            or not current.value or current.value != int(seat) or current.value == int(owner)):
        raise RuntimeError('Wrong session')
    run = Path(run).resolve(strict=True)
    if run.parent != Path(os.environ['LOCALAPPDATA']) / 'Claude-WSL-Anode':
        raise RuntimeError('Wrong workspace')
    # Use the selected checkout's existing MSIX identification and profile layout.
    helpers = runpy.run_path(str(Path(checkout) / 'work/tests/background-desktop.py'))
    gateway = runpy.run_path(str(Path(__file__).with_name('desktop-gateway.py')))
    exe = helpers['windows_exe']()
    root = run / 'reference'
    root.mkdir()
    env = helpers['environment'](root)
    local = Path(env['LOCALAPPDATA'])
    body = json.dumps(json.loads((run / 'input/models.json').read_bytes())['models']).encode()
    # Reuse the already verified catalog. No credentials or inference relay here.
    with gateway['catalog'](body, root / 'seen', windows=True) as (url, token, seen, _):
        gateway['configure'](local, url, token, Path(env['APPDATA']) / 'Claude')
        if (run / 'stop.request').exists() or (run / 'input/end').exists():
            return
        process = subprocess.Popen([exe, '--user-data-dir=' + str(local / 'Claude'),
                                    '--no-first-run', '--force-renderer-accessibility',
                                    '--disable-gpu', '--disable-renderer-backgrounding',
                                    '--disable-backgrounding-occluded-windows',
                                    '--disable-features=CalculateNativeWinOcclusion'],
                                   env=env, cwd=root, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            (root / 'pid').write_text(str(process.pid))
            until = time.monotonic() + 3720
            while (time.monotonic() < until and not (run / 'stop.request').exists()
                   and not (run / 'input/end').exists() and process.poll() is None):
                time.sleep(.25)
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(6)


if __name__ == '__main__':
    main()
