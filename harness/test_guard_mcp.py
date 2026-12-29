"""Offline tests only. No subprocess, desktop, network, scheduled task or credentials."""
import json
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

import guard_mcp as g


def result(obj, text=False):
    return g.types.CallToolResult(content=[g.types.TextContent(type='text', text=json.dumps(obj))],
                                  structuredContent=None if text else obj)


class Safety(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = AsyncMock()
        self.b = g.Bridge(self.client, 'cwtest')
        self.status = dict(channel='cwtest', agentId='cwtestmcp', session=2, parentSession=1,
                           state='ready', agentReady=True, viewOnly=True, viewerVisible=False,
                           pointerGuard={'installed': True})
        self.s = Mock(seat=2, desktop_only=True, expected='verified')
        self.s.parent = 1
        self.s.stop.exists.return_value = False
        self.s.phases.return_value = ['ready']
        self.s.run.exists.return_value = True
        self.b.idle = self.b.limit = time.monotonic() + 100
        self.b.session = self.s
        self.b.leased = True
        self.owner = 'cwtestmcp'
        self.client.call_tool.side_effect = self.rpc

    async def rpc(self, name, args):
        if name == 'seat_status':
            return result(self.status, text=True)
        if name == 'seat_lease':
            return result({'ownerAgentId': self.owner})
        return result({'ok': True})

    def sent(self):
        return [c.args[0] for c in self.client.call_tool.await_args_list]

    async def test_inactive_or_forbidden(self):
        self.b.session = None
        for name in ('seat_click', 'seat_show', 'seat_run', 'seat_exec', 'seat_lease', 'seat_start',
                     'seat_stop', 'seat_audio_play', 'seat_display', 'seat_browser'):
            with self.assertRaises(RuntimeError):
                await self.b.dispatch(name, {})
        self.assertFalse((await self.b.dispatch('debug_status', {}))['active'])
        self.client.call_tool.assert_not_called()

    async def test_private_desktop_only(self):
        for key, value in [('viewerVisible', True), ('viewOnly', False), ('channel', 'other'),
                           ('session', 1), ('parentSession', 3), ('pointerGuard', {'installed': False})]:
            with patch.dict(g.runner.BG, verified=lambda: 'verified'), patch.dict(self.status, {key: value}):
                with self.assertRaises(RuntimeError):
                    await self.b.validate()
        self.assertNotIn('seat_click', self.sent())

    async def test_lease_changed(self):
        self.owner = 'someone-else'
        with patch.dict(g.runner.BG, verified=lambda: 'verified'), self.assertRaises(RuntimeError):
            await self.b.dispatch('seat_click', {'x': 2, 'y': 5})
        self.assertNotIn('seat_click', self.sent())
        self.s.close.assert_called_once()

    async def test_egress_changed(self):
        with patch.dict(g.runner.BG, verified=lambda: 'other'), self.assertRaises(RuntimeError):
            await self.b.dispatch('seat_key', {'keys': 'ctrl+u'})
        self.assertNotIn('seat_key', self.sent())
        self.s.close.assert_called_once()

    async def test_expired_never_sends_input(self):
        self.b.idle = 0
        with self.assertRaises(RuntimeError):
            await self.b.dispatch('seat_type', {'text': 'never'})
        self.assertNotIn('seat_type', self.sent())
        self.s.close.assert_called_once()
        await self.b.dispatch('debug_stop', {})
        self.s.close.assert_called_once()

    async def test_repeated_start_never_replaces(self):
        with self.assertRaises(RuntimeError):
            await self.b.dispatch('debug_start', {'mode': 'desktop'})
        self.s.close.assert_not_called()
        self.client.call_tool.assert_not_called()

    async def test_timeout_no_replay(self):
        async def timeout(name, args):
            if name == 'seat_drag':
                raise TimeoutError()
            return await self.rpc(name, args)
        self.client.call_tool.side_effect = timeout
        with patch.dict(g.runner.BG, verified=lambda: 'verified'), self.assertRaises(RuntimeError):
            await self.b.dispatch('seat_drag', {})
        self.assertEqual(self.sent().count('seat_drag'), 1)
        self.s.close.assert_called_once()

    async def test_named_control(self):
        with patch.dict(g.runner.BG, verified=lambda: 'verified'):
            await self.b.dispatch('seat_wait', {'name': 'Open', 'windowId': 'id'})
        self.assertEqual(self.sent(), ['seat_status', 'seat_lease', 'seat_wait', 'seat_status', 'seat_lease'])

    def test_no_external_checkout(self):
        for path in ('..', '../outside', 'D:\\checkout', '//server/share', 'x:y', '', '.git'):
            with self.assertRaises(RuntimeError):
                g.checkout(path)


if __name__ == '__main__':
    unittest.main()
