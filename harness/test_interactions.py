"""Scripted snapshots only. No desktop, files or keyboard."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import interactions as ui


class Dialog(unittest.IsolatedAsyncioTestCase):
    async def test_draft_selection_never_deletes_original(self):
        def snapshot(text, selection=None):
            return dict(elements=[dict(role='paragraph', parent=1, text=text, caret=len(text),
                                       selection=selection)]), dict(id=1)
        for selection in ([0, 2], [1, 2]):
            snapshots = [snapshot('a'), snapshot('a'), snapshot('a测'), snapshot('a测'),
                         snapshot('a测', selection), snapshot('a')]
            self.g.call.reset_mock()
            with patch.object(ui, 'focus_clients', AsyncMock()), patch.object(ui, 'editor', AsyncMock(side_effect=snapshots)):
                if selection[0] == 0:
                    with self.assertRaisesRegex(RuntimeError, 'no deletion'):
                        await ui.draft(self.g)
                else:
                    await ui.draft(self.g)
            keys = [c.kwargs.get('keys') for c in self.g.call.await_args_list]
            self.assertEqual('backspace' in keys, selection[0] == 1)
            self.assertNotIn('enter', keys)

    def setUp(self):
        quiet = patch('builtins.print')
        quiet.start()
        self.addCleanup(quiet.stop)
        self.window = dict(pid=2, className='#32770', title='Claude Desktop · 打开',
                           windowId='dialog', enabled=True, minimized=False, foreground=True)
        self.g = SimpleNamespace(state=dict(dialogHost=2), call=AsyncMock())

    def test_chooser_identity(self):
        for change in (dict(pid=3), dict(title='other'), dict(className='other')):
            self.assertIsNone(ui.chooser(self.g.state, [dict(self.window, **change)]))
        with self.assertRaisesRegex(RuntimeError, 'Ambiguous'):
            ui.chooser(self.g.state, [self.window, self.window])

    async def test_no_input_after_unconfirmed_edit_focus(self):
        view = dict(window=dict(pid=2), elements=[dict(role='Edit', enabled=True, offscreen=False,
                    name='文件名', value='', focused=False)])
        self.g.call.return_value = view
        with self.assertRaisesRegex(RuntimeError, 'Unexpected file field'):
            await ui.file_field(self.g, self.window, '')
        self.g.call.assert_awaited_once_with('seat_observe', windowId='dialog', includeScreenshot=False,
                                             maxDepth=18, maxElements=460, maxTextChars=20000)

    async def test_empty_and_unicode_file_name(self):
        field = dict(role='Edit', enabled=True, offscreen=False, focused=True, readOnly=False,
                     password=False, name='文件名')
        for expected in ('', '中文'):
            view = dict(window=dict(pid=2), elements=[dict(field, text=expected) if expected else field])
            self.g.call.side_effect = [view, dict(windows=[self.window])]
            await ui.file_field(self.g, self.window, expected)
        self.g.call.side_effect = [dict(window=dict(pid=2), elements=[field], truncated=True)]
        with self.assertRaisesRegex(RuntimeError, 'Incomplete'):
            await ui.file_field(self.g, self.window, '')

    async def test_shortcut_sent_once_even_when_chooser_is_late(self):
        calls = []
        async def command(name, **args):
            calls.append((name, args))
            if name == 'debug_guest':
                return dict(count=0)
        self.g.call.side_effect = command
        with patch.object(ui, 'focus_clients', AsyncMock()), patch.object(ui, 'editor', AsyncMock()),              patch.object(ui, 'activate', AsyncMock()), patch.object(ui.asyncio, 'sleep', AsyncMock()),              patch.object(ui, 'windows', AsyncMock(side_effect=[[], [], [self.window], []])),              patch.object(ui, 'file_field', AsyncMock()) as field:
            await ui.dialog_edit(self.g)
        self.assertEqual([args['keys'] for name, args in calls if name == 'seat_key'],
                         ['ctrl+u', 'backspace', 'esc'])
        self.assertEqual([args['text'] for name, args in calls if name == 'seat_type'], ['中文测试AB'])
        self.assertEqual([c.args[-1] for c in field.await_args_list], ['', '中文测试AB', '中文测试A'])

    async def test_preserve_start_failure_when_cleanup_unconfirmed(self):
        from workflows import Guard
        guard = Guard(None)
        guard.call = AsyncMock(side_effect=[dict(active=False), RuntimeError('start failed at broker'),
                                            dict(active=False, state='restoration unconfirmed')])
        with self.assertRaisesRegex(RuntimeError, 'start failed at broker.*cleanup incomplete'):
            await guard.run(dict(mode='desktop'), AsyncMock())
        self.assertEqual(guard.call.await_args_list[-1].args, ('debug_stop',))
