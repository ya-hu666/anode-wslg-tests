"""Black-box assertions for the dedicated 1440x900 Anode session."""
import json
import os
from pathlib import Path
import re
import time

from PIL import Image


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def windows(s):
    s.check()
    return json.loads(s.cli('windows', '--json'))['windows']


def window(s, pid, kind, title=None):
    for _ in range(10):
        items = [w for w in windows(s) if w['pid'] == pid and w['className'].startswith(kind)
                 and (not title or w['title'] == title) and w['enabled'] and not w['minimized']]
        if len(items) == 1:
            return items[0]
        time.sleep(.4)
    raise RuntimeError('Missing or ambiguous window ' + kind)


def act(s, *args):
    s.check()
    s.cli(*args)
    time.sleep(.4)


def focus(s, win):
    for _ in range(5):
        for w in windows(s):
            if w['foreground'] and w['windowId'] == win['windowId'] and w['pid'] == win['pid']:
                return w
        time.sleep(.25)
    raise RuntimeError('Unexpected focus for ' + win['className'])


def client(s):
    w = window(s, s.renderer, 'RAIL_WINDOW', 'Claude (Claude-WSL)')
    rect = w['bounds']
    require(rect['x'] < 630 < rect['x'] + rect['width'] and rect['y'] < 470 < rect['y'] + rect['height'],
            'Unexpected client layout')
    if not w['foreground']:
        act(s, 'window', w['windowId'], 'focus')
    focus(s, w)
    return w


def screenshot(s):
    s.check()
    path = s.run / 'view.png'
    s.cli('shot', path)
    with Image.open(path) as img:
        require(img.size == (1440, 900), 'Wrong seat resolution')
        return img.convert('RGB')


def onboard(s):
    """Only the fresh test profile gets the Engineering role."""
    w = client(s)
    for _ in range(18):
        view = screenshot(s)
        # The role selector and the disabled Continue button are 448px wide.
        if all(view.getpixel((480, y)) == view.getpixel((960, y)) != view.getpixel((803, y))
               for y in (455, 520)) and view.getpixel((480, 430)) == view.getpixel((803, 430)):
            for point in ((900, 465), (558, 536), (728, 530)):
                focus(s, w)
                act(s, 'click', *point)
            time.sleep(1)
            return
        time.sleep(.4)
    raise RuntimeError('Unknown first-run screen')


def dialog_action(s, dialog, role, names, action, *args):
    current = window(s, s.host, '#32770', 'Claude Desktop · 打开')
    require(current['windowId'] == dialog['windowId'], 'Dialog changed')
    if not current['foreground']:
        act(s, 'window', current['windowId'], 'focus')
    focus(s, current)
    snapshot = json.loads(s.cli('inspect', current['windowId'], '--json'))
    matches = [e for e in snapshot['elements'] if e['role'] == role and e['enabled']
               and not e['offscreen'] and action in e['actions'] and e['name'].startswith(names)]
    require(len(matches) == 1, 'Missing or ambiguous file dialog control ' + role)
    focus(s, current)
    act(s, 'element', snapshot['snapshotId'], matches[0]['id'], action, *args)


def upload(s, digest):
    w = client(s)
    rect = w['bounds']
    if rect['x'] + rect['width'] <= 1081 or rect['y'] + rect['height'] < 760:
        act(s, 'window', w['windowId'], 'maximize')
        # RAIL reports the old bounds until the guest has handled the resize.
        for _ in range(18):
            current = window(s, s.renderer, 'RAIL_WINDOW', w['title'])
            require(w['windowId'] == current['windowId'], 'Claude replaced after maximize')
            rect = current['bounds']
            if rect['x'] + rect['width'] > 1081 and rect['y'] + rect['height'] >= 760:
                break
            time.sleep(.35)
        focus(s, w)
    require(rect['x'] < 1081 < rect['x'] + rect['width'] and rect['y'] < 476 < rect['y'] + rect['height'],
            'Drag destination outside Claude: ' + str(rect))
    clear(s)
    w = client(s)
    act(s, 'key', 'ctrl+u')
    time.sleep(1)
    dialog = window(s, s.host, '#32770', 'Claude Desktop · 打开')
    path = Path(r'C:\Users\CWDesktopTest\AppData\Local') / s.prefix / (s.prefix + 'open.png')
    dialog_action(s, dialog, 'Edit', ('文件名', 'File name'), 'set_value', '--value', path)
    dialog_action(s, dialog, 'Button', ('打开', 'Open'), 'invoke')
    time.sleep(2)
    require(not any(x['pid'] == s.host and x['className'] == '#32770' for x in windows(s)),
            'Dialog still open')
    if not window(s, s.renderer, 'RAIL_WINDOW', w['title'])['foreground']:
        act(s, 'window', w['windowId'], 'focus')
    focus(s, w)
    evidence(s, digest, ['open'])


def evidence(s, digest, suffixes):
    files = json.loads(s.stage('samples').splitlines()[0])
    expected = {s.prefix + suffix + '.png' for suffix in suffixes}
    require(set(files) == expected, 'Missing or unexpected Linux sample after ' + suffixes[-1])
    for name in expected:
        require(files[name] == digest(s.path / s.prefix / name), 'Wrong transfer hash')
    require(set(thumbnails(s)) == set(suffixes), 'Attachment thumbnail missing')


def thumbnails(s):
    image = screenshot(s)
    points = {'open': [], 'drop': []}
    for y in range(240, 760, 2):
        for x in range(320, 1180, 2):
            r, g, b = image.getpixel((x, y))
            if 10 <= r <= 35 and 30 <= g <= 65 and 95 <= b <= 165:
                points['open'].append((x, y))
            if 10 <= r <= 35 and 105 <= g <= 165 and 25 <= b <= 65:
                points['drop'].append((x, y))
    found = {}
    for key, pixels in points.items():
        if len(pixels) < 700:
            continue
        xs, ys = zip(*pixels)
        x, y = sorted(xs)[len(xs)//2], sorted(ys)[len(ys)//2]
        require(sum(abs(a-x) <= 33 and abs(b-y) <= 33 for a, b in pixels) > 700,
                'Ambiguous thumbnail')
        found[key] = x, y
    return found


def clear(s):
    for _ in range(2):
        w = client(s)
        found = thumbnails(s)
        if not found:
            return
        x, y = min(found.values())
        act(s, 'move', x, y)
        focus(s, w)
        act(s, 'click', x+30, y-30)
        act(s, 'move', 845, 719)
    require(not thumbnails(s), 'Draft cleanup failed')


def explorer_source(s):
    # Explorer may delegate opening to another process. Use the new Shell
    # window, never the PID returned by Start-Process or an existing tab.
    existing = {w['windowId'] for w in windows(s)}
    overlay = re.fullmatch(r'overlay ([1-9]\d*)', s.stage('explorer'))
    require(overlay, 'Missing Explorer drop host')
    for _ in range(25):
        found = [w for w in windows(s) if w['className'] == 'CabinetWClass'
                 and s.prefix in w['title'] and w['windowId'] not in existing]
        require(len(found) < 2, 'Ambiguous Explorer window')
        if found and found[0]['enabled']:
            src = found[0]
            act(s, 'window', src['windowId'], 'restore')
            act(s, 'window', src['windowId'], 'move', '--x', 15, '--y', 60,
                '--width', 850, '--height', 680)
            return src, int(overlay[1])
        time.sleep(.4)
    raise RuntimeError('Missing Explorer window for this test')


def focus_explorer(s, source, *, minimize=None):
    """Hand off once, then observe. Never replay the action that started a turn."""
    require(s.source == 'explorer', 'Expected full Explorer')

    def snapshot():
        items = windows(s)
        folders = [w for w in items if w['className'] == 'CabinetWClass' and s.prefix in w['title']]
        require(len(folders) == 1 and folders[0]['windowId'] == source['windowId']
                and folders[0]['pid'] == source['pid'] and folders[0]['enabled']
                and not folders[0]['minimized'], 'Explorer identity or state changed')
        if minimize is None:
            return folders[0], True
        # The conversation can change the title. Bind to the previously verified
        # Claude window and renderer, not whichever RAIL window is foreground now.
        matches = [w for w in items if w['windowId'] == minimize['windowId']
                   and w['pid'] == minimize['pid'] == s.renderer and w['className'] == 'RAIL_WINDOW']
        require(len(matches) == 1 and matches[0]['enabled'], 'Claude window changed')
        return folders[0], matches[0]['minimized']

    folder, ready = snapshot()
    if not ready:
        act(s, 'window', minimize['windowId'], 'minimize')
        folder, ready = snapshot()
    if not folder['foreground']:
        act(s, 'window', folder['windowId'], 'focus')
    # RAIL can briefly reclaim focus after Enter. A single foreground frame
    # is insufficient for a notification test or the start of an OLE drag.
    consecutive = 0
    for _ in range(24):
        folder, ready = snapshot()
        consecutive = consecutive + 1 if ready and folder['foreground'] else 0
        if consecutive == 3:
            return folder
        time.sleep(.25)
    raise RuntimeError('Explorer did not retain foreground in hidden session')


def folder_source(s):
    pid = int(re.search(r'source (\d+)', s.stage('source'))[1])
    src = window(s, pid, 'WindowsForms10.Window', s.prefix)
    for console in windows(s):
        if console['pid'] == pid and console['className'] == 'ConsoleWindowClass' and not console['minimized']:
            act(s, 'window', console['windowId'], 'minimize')
    return src, s.host


def drag(s, digest):
    w = client(s)
    src, overlay = explorer_source(s) if s.source == 'explorer' else folder_source(s)
    if s.source == 'explorer':
        src = focus_explorer(s, src)
    else:
        act(s, 'window', src['windowId'], 'focus')
        src = focus(s, src)
    snapshot = json.loads(s.cli('inspect', src['windowId'], '--json'))
    item = s.prefix + 'drop'
    matches = [e['bounds'] for e in snapshot['elements'] if e['role'] == 'ListItem'
               and e['enabled'] and not e['offscreen'] and e['name'] in (item, item + '.png')]
    require(len(matches) == 1, 'Expected one Shell sample')
    box = matches[0]
    x = box['x'] + min(51, box['width'] // 2)
    y = box['y'] + box['height'] // 2
    bounds = src['bounds']
    require(0 <= bounds['x'] < x < bounds['x'] + bounds['width'] < 1080
            and 0 <= bounds['y'] < y < bounds['y'] + bounds['height'] <= 900,
            'Sample outside folder view or target obstructed')
    focus(s, src)
    shell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    result = json.loads(s.cli('exec', '--json', '--wait', 10000, '--timeout', 15000, '--',
                              shell, '-NoProfile', '-NonInteractive', '-File',
                              s.run / 'mouse.ps1', s.seat, s.parent, src['pid'], s.renderer, x, y,
                              overlay, s.source))
    require(result['session'] == s.seat, 'Mouse job outside seat')
    if result.get('exitCode') is None:
        # Collect this job once without replaying the gesture on a slow seat.
        s.check()
        result = json.loads(s.cli('job', result['jobId'], '--json', '--wait', 10000))
    require(result['session'] == s.seat and result.get('exitCode') == 0
            and result['stdout'].strip() == str(overlay), 'Drag did not reach production overlay')
    time.sleep(2)
    act(s, 'window', src['windowId'], 'close')
    act(s, 'window', w['windowId'], 'focus')
    focus(s, w)
    evidence(s, digest, ['open', 'drop'])
    clear(s)
    time.sleep(1)
