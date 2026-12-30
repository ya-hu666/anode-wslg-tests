"""Opt-in WSLg reply test. No inference from the offline guest."""
import base64
import json
import re
import secrets
import shutil
import subprocess
import time

import exercise as ui
import runner
from runner import HERE, ROOT, require


def stage_runtime(session):
    code = (HERE / 'code_runtime.py').read_text(encoding='ascii')
    with (session.path / 'code.bin').open('xb') as f:
        subprocess.run(['wsl.exe', '-d', 'Claude-WSL', '-u', 'root', '--cd', '/', '--exec',
                        '/usr/bin/unshare', '--net', '/usr/sbin/runuser', '-u', 'claude', '--',
                        '/usr/bin/python3', '-IB', '-'], input=(code + '\nexport_runtime()\n').encode(),
                       stdout=f, check=True, timeout=90)
    return code


def stage_observer():
    service = runner.BG['wsl']('/usr/bin/unshare', '--net', '/usr/sbin/runuser', '-u', 'claude', '--',
                               '/usr/bin/python3', '-IB', '-c', """
from pathlib import Path
import socket, sys
p = Path('/usr/libexec/at-spi2-registryd')
if (socket.if_nameindex() != [(1,'lo')] or p.resolve() != p or p.stat().st_uid
        or p.stat().st_mode & 0o022 or p.stat().st_size > 1000000):
    raise RuntimeError('Unsafe AT-SPI service')
sys.stdout.buffer.write(p.read_bytes())
""")
    require(service.startswith(b'\x7fELF'), 'Expected packaged AT-SPI service')
    return service


MENU_CHECK = r'''
    bool menuRequested;
    [DllImport("user32.dll")] static extern IntPtr WindowFromPoint(Point point);
    void CheckMenu(ContextMenuStrip menu) {
        if (!menuRequested && File.Exists(Path.Combine(root,"show-menu"))) {
            menuRequested=true;
            menu.Show(970,300);
        }
        if (!menuRequested || !menu.Visible) return;
        var point=new Point(1010,315);
        var item=menu.GetItemAt(menu.PointToClient(point));
        if (item!=null && item==menu.Items[0] && item.Text=="返回 Claude" &&
            item.Enabled && WindowFromPoint(point)==menu.Handle) Evidence("MENU");
    }
'''


def stage_shell(session):
    shutil.copyfile(ROOT / 'outputs/Desktop-Drop.cs', session.path / 'Desktop-Drop.cs')
    (session.path / 'panel/icons').mkdir(parents=True)
    shutil.copyfile(ROOT / 'panel/icons/desktop.ico', session.path / 'panel/icons/desktop.ico')
    source = (ROOT / 'outputs/Preview-Shell.cs').read_text(encoding='utf8')
    if session.menu:
        require(not session.live and source.count('void Activate() {') == 1, 'Unexpected tray menu')
        source = source.replace('void Activate() {', MENU_CHECK + 'void Activate() { Evidence("ACTIVATE");')
    # This guest is offline. The host's independent guard watches the actual exit.
    for before, after in [
        ('"Claude 有新通知。点击返回窗口。"', '"Claude 有新通知。点击返回窗口。 ' + session.prefix + '"'),
        ('TrackWindows(); RefreshNetwork();', 'TrackWindows();' + (' CheckMenu(menu);' if session.menu else '')),
        ('public void Progress(string stage) {', r'''void Evidence(string mark) {
            lock(this) File.AppendAllText(Path.Combine(root,@"out\events"), mark+"\n");
        }
        public void Progress(string stage) { Evidence(stage);'''),
        ('tray.Icon=icon;', '''tray.BalloonTipShown+=delegate { Evidence("SHOWN"); };
                    tray.BalloonTipClicked+=delegate { Evidence("CLICKED"); };
                    tray.Icon=icon;'''),
        ('tray.Visible=true;', 'tray.Visible=true; Evidence("TRAY");'),
        ('public void Notify() {', 'public void Notify() { Evidence("NOTIFY");'),
        ('                ShowNotification(h);', '                Evidence("AUTO"); ShowNotification(h);')
    ]:
        require(source.count(before) == 1, 'Review tray observer for changed source')
        source = source.replace(before, after)
    (session.path / 'Preview-Shell.cs').write_text(source, encoding='utf8')


def wait_for(session, predicate, label, seconds=25):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        session.running()
        require('failure' not in (session.out / 'broker.log').read_text(), 'Offline relay exited')
        require('failure' not in (session.out / 'client.log').read_text(), 'Client launch failed')
        if predicate():
            return
        time.sleep(.15)
    raise TimeoutError(label)


def upstream_body(body, index, prompt):
    # Never forward raw UI content, even if the guest is compromised.
    models = json.loads(body)['data']
    require(type(index) is int and 0 <= index < len(models), 'Invalid model')
    require(re.fullmatch('test [0-9a-f]{6} reply only ok', prompt), 'Unexpected prompt')
    return json.dumps(dict(model=models[index]['id'], max_tokens=32, stream=False,
                           messages=[dict(role='user', content=prompt)])).encode()


class ReplySession(runner.Session):
    def __init__(self, live, center=False, menu=False):
        require(not menu or not (live or center), 'Use a separate local fixture for the tray menu')
        super().__init__(False, True, source='explorer')
        self.live = live
        self.center = center
        self.menu = menu
        self.prompt = 'test ' + secrets.token_hex(3) + ' reply only ok'
        self.attempted = False

    def prepare(self):
        super().prepare()
        helper = stage_runtime(self)
        stage_shell(self)
        shutil.copyfile(HERE / 'banner.ps1', self.run / 'banner.ps1')
        paths = [HERE / 'guest.py', HERE / 'desktop-gateway.py']
        paths += [ROOT / 'work/linux' / n for n in ('claude-native-dialogs', 'claude-clipboard-files',
                  'claude-clipboard-target', 'claude-desktop-drop', 'preview-notify.py',
                  'preview-ime.py', 'preview-attention.py')]
        bundle = {f.name: runner.encode(f.read_bytes()) for f in paths}
        attention = paths[-1].read_bytes()
        service = b'/usr/libexec/at-spi2-registryd'
        require(attention.count(service) == 1, 'Review AT-SPI path')
        bundle[paths[-1].name] = runner.encode(attention.replace(service, b'/run/claude-workspace/at-spi2-registryd'))
        bundle['daemon'] = runner.encode(stage_observer())
        code = paths[0].read_text().partition("if __name__ == '__main__':")[0]
        bootstrap = '\ninstall(' + repr(bundle) + ')\nuser()\n' + helper + '\nreceive_runtime()\nwait_display()\nbroker()\n'
        (self.path / 'install.py').write_text(code + bootstrap, encoding='ascii')
        (self.path / 'models.json').write_text(json.dumps(dict(models=json.loads(self.body),
                                                probe=True, prompt=self.prompt)))
        require(runner.BG['verified']() == self.expected, 'Changed exit during staging')

    def logs(self):
        return (self.out / 'broker.log').read_text().splitlines()

    def events(self):
        path = self.out / 'events'
        return path.read_text().splitlines() if path.exists() else []

    def connect(self):
        wait_for(self, lambda: any(x.startswith('PROBE ') for x in self.logs()), 'Built-in probe', 48)
        probe, = [x for x in self.logs() if x.startswith('PROBE ')]
        message = runner.BG['GATEWAY']['probe'](base64.b64decode(probe[6:], validate=True), self.body)
        self.reply(message, 'answer')
        wait_for(self, lambda: 'CONNECTED' in self.logs() and 'MODELS' in self.logs(), 'Connection receipt')

    def reply(self, message, name):
        self.check()
        if self.live:
            response = runner.upstream(self.expected, message)
        else:
            response = json.dumps(dict(type='message', role='assistant', content=[dict(type='text', text='ok')],
                                       model=json.loads(message)['model'], id='msg_fixture',
                                       usage=dict(input_tokens=1, output_tokens=1), stop_reason='end_turn')).encode()
        if name == 'response':
            runner.BG['GATEWAY']['Chat']().events(json.loads(response))
            print('Validated reply OK:', 'real gateway' if self.live else 'local fixture', flush=True)
        self.running()
        tmp = self.path / 'pending'
        tmp.write_text(runner.encode(response))
        tmp.replace(self.path / name)

    def chat(self):
        self.connect()
        print('Connection confirmed. Offline runtime ready.', flush=True)
        require('CODE_READY' in self.logs(), 'Missing Code runtime receipt')
        wait_for(self, lambda: 'TRAY' in self.events(), 'Tray unavailable')
        folder, _ = ui.explorer_source(self)
        window = ui.client(self)
        ui.act(self, 'window', window['windowId'], 'maximize')
        time.sleep(1)
        ui.focus(self, window)
        ui.act(self, 'key', 'ctrl+n')
        time.sleep(1.5)
        ui.focus(self, window)
        wait_for(self, lambda: 'observer-ready' in self.events(), 'Missing button observer')
        self.check()
        if not self.menu:
            job = json.loads(self.cli('exec', '--json', '--wait', 350, '--timeout', 155000, '--', runner.PS,
                                      '-NoProfile', '-NonInteractive', '-STA', '-File',
                                      self.run / 'banner.ps1', self.seat, self.parent))
            require(job['session'] == self.seat, 'Observer outside hidden session')
            wait_for(self, lambda: (self.run / 'listening').exists(), 'Banner observer')
        for key in ['ctrl+a', 'backspace', *self.prompt]:
            ui.focus(self, window)
            self.cli('key', 'space' if key == ' ' else key)
            time.sleep(.075)
        time.sleep(.45)
        ui.focus(self, window)
        require('NOTIFY' not in self.events() and 'AUTO' not in self.events(), 'Unexpected earlier alert')
        self.check()
        self.cli('key', 'enter')
        wait_for(self, lambda: any(x.startswith('TURN ') for x in self.logs()), 'No matching text-only request')
        request, = [x for x in self.logs() if x.startswith('TURN ')]
        require(re.fullmatch('TURN [0-9]{1,6}', request), 'Unexpected turn')
        wait_for(self, lambda: 'generating' in self.events(), 'No generation event', 7)
        ui.focus_explorer(self, folder, minimize=window)
        print('Exact turn matched and stable Explorer foreground verified.', flush=True)
        message = upstream_body(self.body, int(request.split()[1]), self.prompt)
        require(not self.attempted, 'Already submitted')
        self.attempted = True
        self.reply(message, 'response')
        wait_for(self, lambda: 'DELIVERED' in self.logs(), 'No client delivery receipt')
        wait_for(self, lambda: 'AUTO' in self.events(), 'No automatic notification', 18)
        print('Delivery confirmed, automatic Windows notification requested.', flush=True)
        if self.menu:
            self.check_menu(folder, window)
        else:
            self.check_notification(folder, window)
        time.sleep(3)
        self.check()
        events = self.events()
        require(events.count('AUTO') == events.count('SHOWN') == 1, 'Unexpected notification count')
        require(events.index('generating') < events.index('NOTIFY') < events.index('AUTO'), 'Invalid event order')
        require(runner.BG['verified']() == self.expected, 'Exit changed')
        print('One Windows acknowledgement. Fixed exit verified.', flush=True)

    def check_menu(self, folder, window):
        wait_for(self, lambda: 'SHOWN' in self.events(), 'No Windows acknowledgement')
        ui.focus(self, folder)
        (self.path / 'show-menu').touch(exist_ok=False)
        wait_for(self, lambda: 'MENU' in self.events(), 'No visible return action', 8)
        self.check()
        require(self.events()[-1:] == ['MENU'] and 0 <= time.time() - (self.out / 'events').stat().st_mtime < .8,
                'Stale menu')
        self.cli('click', 1010, 315)
        wait_for(self, lambda: 'ACTIVATE' in self.events(), 'Missing activation receipt', 5)
        ui.focus(self, window)
        print('Clicked Return in the test-opened tray menu. Same Claude window focused.', flush=True)

    def check_notification(self, folder, window):
        hit = self.run / 'hit'
        for center in ([False, True] if self.center else [False]):
            if center:
                ui.focus(self, folder)
                ui.act(self, 'key', 'win+n')
                print('Requested hidden notification center.', flush=True)
            until = time.monotonic() + 8
            while time.monotonic() < until and not hit.exists():
                self.running()
                time.sleep(.08)
            if hit.exists():
                break
        if hit.exists():
            x, y, stamp = map(int, hit.read_text().split())
            self.check()
            require(800 < x < 1440 and 0 < y < 900 and 0 <= time.time() - stamp / 1000 < .8,
                    'Invalid or stale banner')
            self.cli('click', x, y)
            wait_for(self, lambda: 'CLICKED' in self.events(), 'Missing click receipt', 5)
            ui.focus(self, window)
            print('Notification click returned to the same Claude window.', flush=True)
        else:
            print('No unique visible notification. Click not verified.', flush=True)
            print('Shell window observed:', (self.run / 'shell-visible').exists(),
                  'Notification tag observed:', (self.run / 'tag-visible').exists(), flush=True)
            ui.act(self, 'window', window['windowId'], 'restore')
            ui.act(self, 'window', window['windowId'], 'focus')
            ui.focus(self, window)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--live-chat', action='store_true', help='One billable probe and one text-only chat')
    parser.add_argument('--center', action='store_true', help='Also check the hidden notification center')
    parser.add_argument('--menu', action='store_true', help='Local fixture with a test-opened tray menu')
    args = parser.parse_args()
    session = ReplySession(args.live_chat, args.center, args.menu)
    with runner.admitted(session):
        try:
            session.start()
            session.chat()
        finally:
            if session.run.exists():
                try:
                    print('Text relay attempted:', session.attempted, 'Live:', session.live, flush=True)
                    print('Events:', [x for x in session.events() if x in
                          ('TRAY', 'observer-ready', 'observer-off', 'generating', 'NOTIFY', 'AUTO',
                           'SHOWN', 'CLICKED', 'MENU', 'ACTIVATE')])
                finally:
                    session.close()
