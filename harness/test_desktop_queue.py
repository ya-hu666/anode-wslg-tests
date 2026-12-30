"""Only temporary folders, fake clocks and synthetic connections."""
import asyncio
import multiprocessing as mp
from pathlib import Path
import tempfile
import sqlite3
import unittest
from unittest.mock import Mock, patch

from desktop_queue import Queue, try_lock
import guard_mcp as g


def compete(path, barrier, results, go):
    q = Queue(path)
    barrier.wait(15)
    r = q.request('start')
    results.put((r['state'], r['position']))
    go.wait(15)
    if q.handle:
        q.release(True)


class Tickets(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.now = 1000
        self.a, self.b, self.c = [self.fresh() for _ in range(3)]

    def fresh(self):
        q = Queue(self.path, lambda: self.now)
        self.addCleanup(q.release, True)
        return q

    def test_process_race(self):
        ctx = mp.get_context('spawn')
        args = self.path, ctx.Barrier(3), ctx.Queue(), ctx.Event()
        children = [ctx.Process(target=compete, args=args) for _ in range(3)]
        for p in children:
            p.start()
        try:
            self.assertCountEqual([args[2].get(timeout=20) for _ in children],
                                  [('starting', None), ('queued', 1), ('queued', 2)])
        finally:
            args[3].set()
            for p in children:
                p.join(20)
                self.assertEqual(p.exitcode, 0)

    def test_fifo_and_legacy_lock(self):
        with try_lock(self.path):
            self.assertEqual(self.a.request('start')['state'], 'queued')
            self.assertEqual(self.b.request('start')['position'], 2)
            self.now += 4000
            self.assertEqual(self.a.request('start')['position'], 1)
        self.assertEqual(self.a.request('start')['state'], 'starting')
        self.assertIsNone(try_lock(self.path))
        self.assertEqual(self.c.request('enqueue')['position'], 2)
        self.c.request('cancel')
        self.assertEqual(self.a.request()['waiting'], 1)
        self.a.release(True)
        self.assertEqual(self.b.request('start')['state'], 'starting')

    def test_two_misses(self):
        self.a.request('enqueue')
        self.b.request('enqueue')
        self.now += 300
        self.assertEqual(self.a.request()['position'], 2)
        self.assertEqual(self.b.request()['state'], 'ready')
        self.b.request('cancel')
        self.now += 300
        self.assertIsNone(self.a.request()['position'])

    def test_pause_and_rotate(self):
        key = self.a.request('enqueue')['resumeToken']
        self.now += 180
        self.a.request('disconnect')
        self.now += 299
        with self.assertRaises(RuntimeError):
            self.c.request('resume', 'wrong')
        res = self.b.request('resume', key)
        self.assertEqual(res['claimSecondsLeft'], 120)
        self.assertNotEqual(res['resumeToken'], key)
        self.a.request('cancel')
        self.b.request('disconnect')
        with self.assertRaises(RuntimeError):
            self.a.request('resume', key)
        self.now += 300
        self.assertEqual(self.c.request('start')['state'], 'starting')

    def test_ready_during_disconnect(self):
        self.a.request('start')
        key = self.b.request('start')['resumeToken']
        self.b.request('disconnect')
        self.now += 120
        self.a.release(True)
        self.now += 120
        self.assertEqual(self.c.request('resume', key)['claimSecondsLeft'], 300)

    def test_crash_restoration_barrier(self):
        self.a.request('start')
        self.a.record({'safe': True})
        self.b.request('enqueue')
        self.a.release(False)
        self.now += 9999
        self.assertTrue(self.b.request()['recoveryPending'])
        with self.assertRaises(RuntimeError):
            self.b.recover(lambda: {'safe': False})
        self.b.recover(lambda: {'safe': True})
        self.assertEqual(self.b.request()['claimSecondsLeft'], 300)

    def test_dead_waiter_after_long_silence(self):
        self.a.request('enqueue')
        self.now += 900
        with patch('desktop_queue.alive', return_value=False):
            self.assertEqual(self.b.request()['waiting'], 0)

    def test_live_waiter_not_expired_by_long_command(self):
        self.a.request('start')
        self.b.request('enqueue')
        self.now += 900
        self.assertEqual(self.b.request()['position'], 1)

    def test_foreign_owner_cannot_release(self):
        self.a.request('start')
        self.b.release(True)
        self.b.request('cancel')
        self.assertTrue(self.c.request()['desktopBusy'])
        self.assertIsNone(try_lock(self.path))

    def test_db_unavailable(self):
        with self.assertRaises(sqlite3.OperationalError):
            Queue(self.path / 'missing').request('start')


class Waiting(unittest.IsolatedAsyncioTestCase):
    async def test_wait_does_not_block_cancel(self):
        with tempfile.TemporaryDirectory() as folder:
            a = Queue(folder)
            a.request('start')
            try:
                gate = g.runner.Admission()
                gate.queue = Queue(folder)
                b = g.Bridge(None, None, gate=gate)
                queued = await b.dispatch('debug_start', {'mode': 'desktop'})
                self.assertEqual(queued['state'], 'queued')
                waiter = asyncio.create_task(b.dispatch('debug_wait', {'seconds': 10}))
                await asyncio.sleep(.1)
                await b.dispatch('debug_cancel', {})
                self.assertIsNone((await asyncio.wait_for(waiter, 2))['position'])
            finally:
                a.release(True)

    async def test_changed_checkout_never_starts(self):
        with tempfile.TemporaryDirectory() as folder:
            gate = g.runner.Admission()
            gate.queue = Queue(folder)
            owner = Queue(folder)
            owner.request('start')
            b = g.Bridge(None, None, gate=gate)
            args = dict(mode='wslg', checkout='sample')
            with patch.object(g, 'checkout', return_value=Path(folder)), \
                    patch.object(g.runner, 'digest', side_effect=['first', 'changed']):
                try:
                    self.assertEqual((await b.dispatch('debug_start', args))['state'], 'queued')
                finally:
                    owner.release(True)
                with self.assertRaisesRegex(RuntimeError, 'source changed'):
                    await b.dispatch('debug_start', args)
                self.assertIsNone(gate.queue.handle)
                await b.dispatch('debug_cancel', {})

    async def test_renewal_refusal_stops_without_input(self):
        from unittest.mock import AsyncMock
        b = g.Bridge(None, 'channel')
        b.session = Mock()
        b.session.stop.exists.return_value = False
        b.session.phases.return_value = ['ready']
        b.validate = AsyncMock()
        b.call = AsyncMock(return_value=Mock(isError=True, content=[]))
        b.leased = True
        b.idle, b.limit, b.lease_until = 900, 3600, 580
        b.close = AsyncMock()
        with patch.object(g, 'time', Mock(monotonic=lambda: 415)), \
                patch.object(g.anyio, 'sleep', AsyncMock(side_effect=[None, asyncio.CancelledError()])):
            with self.assertRaises(asyncio.CancelledError):
                await b.watch()
        b.close.assert_awaited_once_with('lease renewal failed; stopped')
        b.call.assert_awaited_once_with('seat_lease', action='renew', ttlSeconds=580)

    async def test_renewal_respects_deadlines(self):
        from unittest.mock import AsyncMock
        b = g.Bridge(None, 'channel')
        b.session = Mock()
        b.session.stop.exists.return_value = False
        b.session.phases.return_value = ['ready']
        b.validate = AsyncMock()
        b.call = AsyncMock(return_value=Mock(isError=False))
        b.idle, b.limit, b.lease_until = 900, 3600, 580
        with patch.object(g, 'time', Mock(monotonic=lambda: 415)):
            await b.renew()
        self.assertEqual((b.idle, b.limit, b.lease_until), (900, 3600, 995))
        b.call.assert_awaited_once_with('seat_lease', action='renew', ttlSeconds=580)
        with patch.object(g, 'time', Mock(monotonic=lambda: 900)):
            self.assertEqual(b.expiry(), 'idle')
            b.idle = b.lease_until = 4001
        with patch.object(g, 'time', Mock(monotonic=lambda: 3600)):
            self.assertEqual(b.expiry(), 'limit')


    async def test_notification_only_reaches_head_after_request_returns(self):
        from mcp.shared.memory import create_connected_server_and_client_session as connect
        from unittest.mock import AsyncMock
        with tempfile.TemporaryDirectory() as folder:
            gate1, gate2 = g.runner.Admission(), g.runner.Admission()
            gate1.queue, gate2.queue = Queue(folder), Queue(folder)
            b1 = g.Bridge(None, None, gate=gate1)
            b2 = g.Bridge(None, None, gate=gate2)
            first, second = AsyncMock(), AsyncMock()
            async with connect(g.make_server(b1, []), logging_callback=first) as a, \
                       connect(g.make_server(b2, []), logging_callback=second) as b:
                await a.set_logging_level('notice')
                await b.set_logging_level('notice')
                await a.call_tool('debug_enqueue', {})
                await b.call_tool('debug_enqueue', {})
                async with g.anyio.create_task_group() as group:
                    group.start_soon(b1.watch_tickets)
                    group.start_soon(b2.watch_tickets)
                    with g.anyio.fail_after(6):
                        while not first.await_count:
                            await asyncio.sleep(.05)
                    self.assertEqual(first.await_args.args[0].data['event'], 'desktop_ready')
                    second.assert_not_awaited()
                    await a.call_tool('debug_cancel', {})
                    with g.anyio.fail_after(6):
                        while not second.await_count:
                            await asyncio.sleep(.05)
                    first.assert_awaited_once()
                    self.assertNotIn('resumeToken', second.await_args.args[0].data)
                    group.cancel_scope.cancel()
