"""Offline fixtures for the guarded observation workflows."""
import base64
import io
import json
from pathlib import Path
import runpy
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from PIL import Image
import guest
import host
import workflows


class Evidence(unittest.TestCase):
    def test_focus_excludes_containers_and_ambiguous_fields(self):
        field = dict(focused=True, editable=True, showing=True, text='', caret=0)
        tree = dict(state='observed', errors=0, truncated=False,
                    elements=[dict(field, editable=False), field, dict(field, focused=False)])
        self.assertIs(workflows.focused_editor(tree), field)
        for bad in (dict(tree, errors=1), dict(tree, truncated=True), dict(tree, elements=[field, field]),
                    dict(tree, elements=[dict(field, partial=True)]), dict(tree, elements=[])):
            with self.assertRaises(RuntimeError):
                workflows.focused_editor(bad)

    def test_busy_guard_waits_only_before_start(self):
        ready = dict(ready=True, busy=False, disabled=True, deny=1, tcp=0, udp=0, blocks=0, firewall=[0, 0, 1])
        busy = dict(ready, ready=False, busy=True, disabled=False)
        query = Mock(side_effect=[json.dumps(x) for x in (busy, ready, busy)])
        with patch.dict(workflows.runner.BG, ps=query), patch.object(time, 'sleep') as delay:
            self.assertEqual(workflows.baseline(wait_for_owner=True), ready)
            with self.assertRaises(RuntimeError):
                workflows.baseline()
            delay.assert_called_once_with(12)

    def test_egress_reasons_reveal_no_addresses(self):
        status = dict(open=True, monitor_alive=True, reason='verified', expected_ip='192.0.2.1',
                      verified_at=time.time(), kernel_lease='expires', gateway='192.0.2.2',
                      probes=[dict(endpoint=v, ok=True, ip='192.0.2.1') for v in ('one', 'two')])
        with patch.object(host, 'wsl', side_effect=lambda *args: json.dumps(status)):
            self.assertEqual(host.verified(), ('192.0.2.2', '192.0.2.1'))
            status['probes'].append(dict(endpoint='three', ok=False, ip='192.0.2.3'))
            with self.assertRaisesRegex(host.EgressUnavailable, 'IP mismatch') as caught:
                host.verified()
            self.assertNotIn('192.0.2.', str(caught.exception))
            status.update(probes=[], verified_at=0, kernel_lease='')
            with self.assertRaisesRegex(host.EgressUnavailable, 'probes=0/2, stale, no lease'):
                host.verified()

    def test_ambiguous_client_is_not_selected(self):
        state = dict(windowsClaude=11, renderer=22)
        win = dict(pid=11, className='Chrome_WidgetWin_1', enabled=True, minimized=False)
        rail = dict(win, pid=22, className='RAIL_WINDOW', title='Claude (Claude-WSL)')
        self.assertEqual(workflows.clients(state, [rail, win]), (win, rail))
        for items in ([win, rail, rail], [win, dict(rail, pid=23)], [win, dict(rail, minimized=True)]):
            with self.assertRaises(RuntimeError):
                workflows.clients(state, items)

    def test_imports_reject_duplicate_names(self):
        prefix = 'cw123456abcdef'
        with tempfile.TemporaryDirectory() as root, patch.object(guest, 'HOME', Path(root)):
            for folder in ('a', 'b'):
                file = Path(root) / 'Downloads/Imports' / folder / (prefix + 'open.png')
                file.parent.mkdir(parents=True)
                file.write_bytes(b'fixture')
            with self.assertRaisesRegex(ValueError, 'Ambiguous'):
                guest.samples(prefix)

    def test_accessibility_only_reads_owned_non_password_nodes(self):
        gi = SimpleNamespace(Gio=Mock(), GLib=SimpleNamespace(Variant=lambda *a: a, Error=OSError))
        with patch.dict(sys.modules, {'gi.repository': gi}):
            module = runpy.run_path(str(Path(__file__).with_name('accessible.py')))
        root = module['ROOT']
        roles = {root: 'application', '/editor': 'entry', '/password': 'password text'}
        def query(owner, path, interface, method, params, *args):
            self.assertEqual(owner, ':app')
            if method == 'GetRoleName':
                return roles[path]
            self.assertNotEqual(path, '/password')
            if method == 'GetChildren':
                return [(':app', '/password'), (':foreign', '/other'), (':app', '/editor')] if path == root else []
            if method == 'GetExtents':
                raise OSError()
            if method == 'Get':
                return {'Name': 'test', 'CaretOffset': 2}[params[1][1]]
            return {'GetState': [(1 << 12 | 1 << 7) if path == '/editor' else 0],
                    'GetText': '中文', 'GetNSelections': 1, 'GetSelection': 0}[method]
        def call(*args):
            value = query(*args)
            return SimpleNamespace(unpack=lambda: (0, 2) if args[3] == 'GetSelection' else (value,))
        portal = Mock()
        portal.app.poll.return_value = None
        portal.app.pid = 123
        portal.dbus.side_effect = [[':app'], 123]
        portal.bus.call_sync.side_effect = call
        tree = module['inspect'](portal)
        self.assertEqual(len(tree['elements']), 2)
        editor = tree['elements'][1]
        self.assertEqual((editor['text'], editor['caret'], editor['selection']), ('中文', 2, [0, 2]))
        self.assertTrue(editor['partial'])


class Capture(unittest.IsolatedAsyncioTestCase):
    async def test_foreground_requires_exact_identity(self):
        w = dict(pid=2, windowId='a', title='Claude', className='RAIL_WINDOW',
                 foreground=True, enabled=True, minimized=False)
        g = SimpleNamespace(call=AsyncMock())
        g.call.return_value = dict(windows=[w])
        await workflows.foreground(g, w)
        for change in (dict(pid=3), dict(windowId='b'), dict(minimized=True), dict(foreground=False)):
            g.call.return_value = dict(windows=[dict(w, **change)])
            with self.assertRaises(RuntimeError):
                await workflows.foreground(g, w)

    async def test_snapshot_without_embedded_id_requires_stable_window(self):
        win = dict(windowId='a', pid=1, className='Chrome_WidgetWin_1', enabled=True, minimized=False)
        rail = dict(win, windowId='b', pid=2, className='RAIL_WINDOW', title='Claude (Claude-WSL)')
        g = SimpleNamespace(state=dict(windowsClaude=1, renderer=2), call=AsyncMock())
        windows = dict(windows=[win, rail])
        view = dict(window=dict(pid=1))
        g.call.side_effect = [windows, view, windows]
        self.assertEqual(await workflows.observe_client(g, win), view)
        g.call.side_effect = [windows, view, dict(windows=[dict(win, windowId='c'), rail])]
        with self.assertRaisesRegex(RuntimeError, 'replaced'):
            await workflows.observe_client(g, win)
        g.call.side_effect = [windows, dict(window=dict(pid=1, windowId='wrong'))]
        with self.assertRaisesRegex(RuntimeError, 'Snapshot window'):
            await workflows.observe_client(g, win)

    async def test_invalid_capture(self):
        client = AsyncMock()
        guard = workflows.Guard(client)
        for size, blank, error in [((4, 4), False, 'dimensions'), ((1440, 900), True, 'Blank'),
                                   ((1440, 900), False, None)]:
            image = Image.new('RGB', size)
            if not blank:
                image.putpixel((0, 0), (255, 255, 255))
            data = io.BytesIO()
            image.save(data, format='PNG')
            part = SimpleNamespace(type='image', data=base64.b64encode(data.getvalue()))
            client.call_tool.return_value = SimpleNamespace(isError=False, content=[part])
            if error:
                with self.assertRaisesRegex(RuntimeError, error):
                    await guard.call('seat_screenshot')
            else:
                self.assertEqual(await guard.call('seat_screenshot'), size)
