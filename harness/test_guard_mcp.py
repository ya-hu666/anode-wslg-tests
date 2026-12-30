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
    def test_wslg_jobs_outlive_session_within_anode_ceiling(self):
        self.assertLessEqual(g.runner.JOB_TIMEOUT_MS, 1_800_000)
        self.assertLessEqual(g.session_limit('wslg', False) + 180, g.runner.JOB_TIMEOUT_MS // 1000)
        self.assertEqual(g.session_limit('desktop', False), g.LIMIT)
        self.assertEqual(g.session_limit('wslg', True), 660)

    def setUp(self):
        self.client = AsyncMock()
        self.b = g.Bridge(self.client, 'cwtest')
        self.status = dict(channel='cwtest', agentId='cwtestmcp', session=2, parentSession=1,
                           state='ready', agentReady=True, viewOnly=True, viewerVisible=False,
                           pointerGuard={'installed': True})
        self.s = Mock(seat=2, desktop_only=True, expected='verified', monitor_failure=None)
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

    async def test_native_failure_redacted_and_never_replayed(self):
        async def fail(name, args):
            if name == 'seat_screenshot':
                return g.types.CallToolResult(isError=True, content=[
                    g.types.TextContent(type='text', text='capture failed: private-data')])
            return await self.rpc(name, args)
        self.client.call_tool.side_effect = fail
        with patch.dict(g.runner.BG, verified=lambda: 'verified'), self.assertRaisesRegex(
                RuntimeError, 'capture') as caught:
            await self.b.dispatch('seat_screenshot', {})
        self.assertNotIn('private-data', str(caught.exception))
        self.assertEqual(self.sent().count('seat_screenshot'), 1)
        self.s.close.assert_called_once()

    async def test_lease_deadline_and_status_do_not_extend_idle(self):
        self.b.lease_until = time.monotonic() + 20
        original = self.b.idle
        with patch.dict(g.runner.BG, verified=lambda: 'verified'):
            state = await self.b.dispatch('debug_status', {})
            self.assertEqual(state['usableSecondsLeft'], state['leaseSecondsLeft'])
            self.assertEqual(self.b.idle, original)
            with self.assertRaisesRegex(RuntimeError, 'Not enough time'):
                await self.b.dispatch('seat_drag', {})
        self.assertNotIn('seat_drag', self.sent())

    async def test_idle_releases_channel_once(self):
        release, finished = g.anyio.Event(), g.anyio.Event()
        finished.set()
        self.b.release_channel = release, finished
        self.b.idle = 0
        state = await self.b.dispatch('debug_status', {})
        self.assertEqual(state['cause'], 'idle')
        self.assertTrue(state['cleanupConfirmed'] and release.is_set())
        self.assertIsNone(self.b.native)
        await self.b.dispatch('debug_stop', {})
        self.s.close.assert_called_once()

    async def test_egress_failure_preserved_after_stop(self):
        self.s.monitor_failure = 'status query timeout'
        self.s.stop.exists.return_value = True
        self.b.idle = 0
        state = await self.b.dispatch('debug_status', {})
        self.assertEqual(state['cause'], 'egress')
        self.assertEqual(state['monitorFailure'], 'status query timeout')
        self.assertEqual(await self.b.dispatch('debug_stop', {}), state)

    async def test_desktop_rejects_guest(self):
        with patch.dict(g.runner.BG, verified=lambda: 'verified'), self.assertRaisesRegex(
                RuntimeError, 'WSLg inspection'):
            await self.b.dispatch('debug_guest', {'kind': 'observe'})
        self.assertNotIn('debug_guest', self.sent())

    async def test_cleanup_failure_preserves_initial_stage_without_raw_logs(self):
        self.s.close.side_effect = OSError('private cleanup detail')
        with patch.dict(g.runner.BG, verified=lambda: 'verified'), self.assertRaisesRegex(
                RuntimeError, 'WSLg inspection.*Cleanup unconfirmed') as caught:
            await self.b.dispatch('debug_guest', {'kind': 'observe'})
        self.assertNotIn('private cleanup detail', str(caught.exception))
        state = await self.b.dispatch('debug_stop', {})
        self.assertFalse(state['cleanupConfirmed'])
        self.s.close.assert_called_once()

    def test_no_external_checkout(self):
        for path in ('..', '../outside', 'D:\\checkout', '//server/share', 'x:y', '', '.git'):
            with self.assertRaises(RuntimeError):
                g.checkout(path)


if __name__ == '__main__':
    unittest.main()
