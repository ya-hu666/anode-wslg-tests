"""Offline checks for Windows. Never request a task or touch the live desktop."""
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import exercise
import lease
import runner


class Safety(unittest.TestCase):
    def test_child_slot_requires_explicit_not_found(self):
        with patch.object(runner.ctypes, 'WinDLL') as api, patch.object(runner.ctypes, 'get_last_error') as error:
            child = api.return_value.WTSGetChildSessionId
            child.return_value = 1
            with self.assertRaisesRegex(RuntimeError, 'already exists'):
                runner.check_child_slot()
            child.return_value = 0
            error.return_value = 5
            with self.assertRaisesRegex(RuntimeError, 'Cannot verify'):
                runner.check_child_slot()
            error.return_value = 1168
            runner.check_child_slot()

    def test_rdp_fail_closed(self):
        with patch.dict(runner.BG, ps=Mock()) as bg, patch.object(runner, 'check_child_slot') as slot, \
                patch.object(runner.socket, 'socket') as sock:
            for services, listener, reason in [(False, True, 'service'), (True, False, 'listener')]:
                bg['ps'].return_value = json.dumps(dict(services=services, listener=listener))
                with self.assertRaisesRegex(RuntimeError, reason):
                    runner.check_rdp()
            slot.assert_not_called()
            bg['ps'].return_value = b'{"services":true,"listener":true}'
            slot.side_effect = RuntimeError('busy')
            with self.assertRaisesRegex(RuntimeError, 'busy'):
                runner.check_rdp()
            sock.assert_not_called()
            slot.side_effect = None
            probe = sock.return_value.__enter__.return_value
            for error, label in [(TimeoutError(), 'TCP timeout'), (ConnectionRefusedError(), 'connection failed')]:
                probe.connect.side_effect = error
                with self.assertRaisesRegex(RuntimeError, label):
                    runner.check_rdp()
                probe.connect.assert_called_once_with(('127.0.0.1', 3389))
                probe.connect.reset_mock()
            probe.connect.side_effect = None
            runner.check_rdp()
            probe.connect.assert_called_once_with(('127.0.0.1', 3389))
            self.assertEqual(sock.return_value.__exit__.call_count, 3)

    def test_startup_diagnostics_only_return_fixed_labels(self):
        with patch.dict(runner.BG, ps=Mock(return_value=b'516')):
            self.assertEqual(runner.startup_hint(b'private', 1), 'concurrent RDP TCP timeout (516)')
        with patch.dict(runner.BG, ps=Mock(side_effect=RuntimeError('private'))):
            for message, expected in [(b'Logon failure', 'authentication failed'),
                                      (b'Failed to create child session', 'session creation failed'),
                                      (b'timed out', 'startup timeout'), (b'', 'startup cause unknown')]:
                self.assertEqual(runner.startup_hint(b'private ' + message, 1), expected)

    def test_monitor_records_safe_reason_and_stops_on_first_failure(self):
        for failure, detail in [(RuntimeError('private output'), 'status query failed (RuntimeError)'),
                                (runner.BG['EgressUnavailable']('no lease'), 'no lease'),
                                ('changed', 'gateway or expected IP changed')]:
            session, _ = self.seat()
            session.done = Mock()
            session.done.wait.side_effect = [False, True]
            session.expected = 'verified'
            check = Mock(side_effect=[failure])
            with patch.dict(runner.BG, verified=check):
                session.monitor()
            check.assert_called_once()
            session.stop.touch.assert_called_once()
            self.assertEqual(session.monitor_failure, detail)

    def test_recovery_offline_powershell(self):
        result = runner.sp.run([runner.PS, '-NoProfile', '-NonInteractive', '-File',
                                runner.HERE / 'Test-GuardRecovery.ps1'],
                               capture_output=True, timeout=20, check=True)
        self.assertIn(b'Guard recovery checks passed', result.stdout)

    def test_recovery_delayed_or_pending(self):
        for pending in (True, False):
            session, _ = self.seat()
            session.guard_requested = True
            session.started = False
            session.seat = None
            session.watcher = Mock()
            session.done, session.lease = Mock(), Mock()
            session.remove_run = Mock()
            end = 'recovery pending' if pending else 'restored'
            session.phases.side_effect = [['restoring']] * 94 + [[end]]
            with patch.object(runner.time, 'sleep'):
                if pending:
                    with self.assertRaisesRegex(RuntimeError, 'recovery pending'):
                        session.close()
                    session.remove_run.assert_not_called()
                else:
                    session.close()
                    session.remove_run.assert_called_once()

    def test_installer_pins_script(self):
        expected = hashlib.sha256((runner.HERE / 'task.ps1').read_bytes()).hexdigest().upper()
        installer = (runner.HERE.parent / 'Manage-Guard.ps1').read_text(encoding='utf8')
        self.assertIn("if($hash -ne '" + expected + "')", installer)

    def seat(self):
        session = runner.Session.__new__(runner.Session)
        session.parent, session.seat = 1, 2
        session.stop = Mock()
        session.stop.exists.return_value = False
        session.phases = Mock(return_value=['ready'])
        seat = dict(state='ready', session=2, parentSession=1, agentReady=True,
                    viewerVisible=False, viewOnly=True, pointerGuard={'installed': True})
        session.cli = Mock(return_value=json.dumps(seat))
        return session, seat

    def test_reject_changed_seat(self):
        session, seat = self.seat()
        session.check()
        for mutation in [dict(viewerVisible=True), dict(viewOnly=False), dict(parentSession=3),
                         dict(session=0), dict(session=1), dict(session=3), dict(pointerGuard={'installed': False})]:
            session.cli.return_value = json.dumps({**seat, **mutation})
            with self.assertRaises(RuntimeError):
                session.check()

    def test_stop_blocks_input_but_allows_bound_teardown(self):
        session, seat = self.seat()
        session.stop.exists.return_value = True
        with self.assertRaisesRegex(RuntimeError, 'Egress'):
            exercise.act(session, 'click', 100, 100)
        session.cli.assert_not_called()
        session.check(cleanup=True)
        session.cli.return_value = json.dumps({**seat, 'viewerVisible': True})
        with self.assertRaises(RuntimeError):
            session.check(cleanup=True)
        session.phases.return_value = ['restoring']
        with self.assertRaisesRegex(RuntimeError, 'Guard'):
            session.check(cleanup=True)

    def test_explorer_requires_a_new_unique_window(self):
        session = Mock(prefix='cw123456abcdef')
        session.stage.return_value = 'overlay 401'
        win = dict(className='CabinetWClass', title=session.prefix, enabled=True, windowId='old', pid=6)
        new = {**win, 'windowId': 'new', 'pid': 7}
        with patch.object(exercise, 'windows', side_effect=[[win], [win, new]]), \
                patch.object(exercise, 'act') as act:
            self.assertEqual(exercise.explorer_source(session), (new, 401))
            self.assertEqual([call.args[2] for call in act.call_args_list], ['new', 'new'])
        with patch.object(exercise, 'windows', side_effect=[[], [win, new]]), \
                patch.object(exercise, 'act') as act:
            with self.assertRaisesRegex(RuntimeError, 'Ambiguous'):
                exercise.explorer_source(session)
            act.assert_not_called()

    def test_explorer_cannot_fall_back(self):
        session = Mock(source='explorer')
        with patch.object(exercise, 'client'), patch.object(exercise, 'folder_source') as folder, \
                patch.object(exercise, 'explorer_source', side_effect=RuntimeError('No Explorer')):
            with self.assertRaisesRegex(RuntimeError, 'No Explorer'):
                exercise.drag(session, Mock())
            folder.assert_not_called()

    def test_shell_handoff_waits_out_focus_theft_without_replaying_input(self):
        seat = SimpleNamespace(source='explorer', prefix='cw123456abcdef', renderer=91)
        folder = dict(windowId='folder', pid=79, className='CabinetWClass', title=seat.prefix,
                      foreground=False, enabled=True, minimized=False)
        app = dict(windowId='app', pid=91, className='RAIL_WINDOW', enabled=True, minimized=False)
        frames = [[folder, app]] + [[{**folder, 'foreground': focused}, {**app, 'minimized': True}]
                                    for focused in (False, True, False, True, True, True)]
        with patch.object(exercise, 'windows', side_effect=frames) as read, \
                patch.object(exercise, 'act') as act, patch.object(exercise.time, 'sleep'):
            result = exercise.focus_explorer(seat, folder, minimize=app)
        self.assertEqual(read.call_count, len(frames))
        self.assertTrue(result['foreground'])
        self.assertEqual([c.args[1:] for c in act.call_args_list],
                         [('window', 'app', 'minimize'), ('window', 'folder', 'focus')])

    def test_shell_handoff_stops_on_replacement_or_unconfirmed_minimize(self):
        seat = SimpleNamespace(source='explorer', prefix='cw123456abcdef', renderer=91)
        folder = dict(windowId='folder', pid=79, className='CabinetWClass', title=seat.prefix,
                      foreground=True, enabled=True, minimized=False)
        app = dict(windowId='app', pid=91, className='RAIL_WINDOW', enabled=True, minimized=False)
        for frame in ([{**folder, 'pid': 80}, app], [folder, folder, app],
                      [folder, {**app, 'windowId': 'other'}], [folder, {**app, 'pid': 92}]):
            with patch.object(exercise, 'windows', return_value=frame), patch.object(exercise, 'act') as act:
                with self.assertRaises(RuntimeError):
                    exercise.focus_explorer(seat, folder, minimize=app)
                act.assert_not_called()
        with patch.object(exercise, 'windows', return_value=[folder, app]), \
                patch.object(exercise, 'act') as act, patch.object(exercise.time, 'sleep'):
            with self.assertRaisesRegex(RuntimeError, 'retain foreground'):
                exercise.focus_explorer(seat, folder, minimize=app)
            act.assert_called_once_with(seat, 'window', 'app', 'minimize')

    def test_explorer_binds_only_one_known_launch(self):
        call = '    peer.Start();'
        code = runner.explorer_batch(call)
        self.assertTrue(code.startswith('    ExplorerPeer.Bind(peer.StartInfo, sources);\n' + call))
        for changed in ('', '// peer.Start();', call + '\n' + call, call + '\npeer.Start (args);'):
            with self.assertRaisesRegex(RuntimeError, 'launcher'):
                runner.explorer_batch(changed)

    def test_explorer_peer_policy(self):
        # A synthetic SecureString and ProcessStartInfo only. No logon or process start.
        runner.BG['ps']('-File', runner.HERE / 'test_explorer.ps1')

    def test_mouse_diagnostics_never_forward_job_output(self):
        session, _ = self.seat()
        session.cmd, session.env = ['anode'], {}
        failed = Mock(returncode=1, stdout=b'{"stdout":"CW_MOUSE release 51","other":"private"}')
        with patch.object(runner.sp, 'run', return_value=failed):
            with self.assertRaisesRegex(RuntimeError, '^Mouse check failed at release, line 51$'):
                runner.Session.cli(session, 'exec')

    def test_exec_timeout_reports_only_stage_and_category(self):
        session, _ = self.seat()
        session.cmd, session.env = ['anode'], {}
        failed = Mock(returncode=2, stdout=b'', stderr=b'--timeout private-value')
        with patch.object(runner.sp, 'run', return_value=failed):
            with self.assertRaisesRegex(RuntimeError, r'^Anode failed at exec \(2\) broker, timeout$'):
                runner.Session.cli(session, 'exec', '-Stage', 'broker')

    def test_slow_seat_collects_one_drag_without_replaying(self):
        s = SimpleNamespace(source='explorer', prefix='cw123456abcdef', seat=2, parent=1,
                            renderer=91, run=Path('run'), cli=Mock(), check=Mock())
        folder = dict(windowId='folder', pid=79, bounds=dict(x=15, y=60, width=850, height=680),
                      className='CabinetWClass', title=s.prefix, foreground=True, enabled=True, minimized=False)
        item = dict(role='ListItem', name=s.prefix + 'drop.png', enabled=True, offscreen=False,
                    bounds=dict(x=300, y=200, width=100, height=130))
        s.cli.side_effect = [json.dumps(dict(elements=[item])),
                             json.dumps(dict(session=2, jobId='original', exitCode=None)),
                             json.dumps(dict(session=2, jobId='original', exitCode=0, stdout='81\n'))]
        with patch.object(exercise, 'client', return_value={'windowId': 'client'}), \
                patch.object(exercise, 'explorer_source', return_value=(folder, 81)), \
                patch.object(exercise, 'windows', return_value=[folder]), \
                patch.object(exercise, 'focus', return_value=folder), patch.object(exercise, 'act'), \
                patch.object(exercise, 'clear'), patch.object(exercise, 'evidence') as evidence, \
                patch.object(exercise.time, 'sleep'):
            exercise.drag(s, runner.digest)
        self.assertEqual([c.args[0] for c in s.cli.call_args_list], ['inspect', 'exec', 'job'])
        self.assertEqual(s.cli.call_args.args[1], 'original')
        evidence.assert_called_once_with(s, runner.digest, ['open', 'drop'])

    def test_monitor_stops_before_guest_shutdown(self):
        session, _ = self.seat()
        session.guard_requested = True
        session.started = False
        session.watcher = Mock()
        session.done, session.lease = Mock(), Mock()
        session.phases.return_value = ['restored']

        def cleanup(stage):
            self.assertEqual(stage, 'stop')
            self.assertTrue((session.path / 'end').is_file())
            session.done.set.assert_called_once()
            session.watcher.join.assert_called_once()

        session.stage = cleanup
        with tempfile.TemporaryDirectory() as tmp:
            session.run = Path(tmp).resolve() / ('a' * 32)
            session.path = session.run / 'input'
            session.path.mkdir(parents=True)
            with patch.object(runner, 'STATE', Path(tmp)):
                session.close()
            self.assertFalse(session.run.exists())
        session.lease.release.assert_called_once()

    def test_transfer_requires_exact_files_hashes_and_thumbnails(self):
        session = Mock(prefix='cw123456abcdef', path=Path('test'))
        files = {session.prefix + name + '.png': name for name in ('open', 'drop')}
        session.stage.return_value = json.dumps(files)
        digest = lambda path: files[path.name]
        with patch.object(exercise, 'thumbnails', return_value={'open': (), 'drop': ()}) as thumbs:
            exercise.evidence(session, digest, ['open', 'drop'])
            with self.assertRaisesRegex(RuntimeError, 'unexpected'):
                exercise.evidence(session, digest, ['open'])
            with self.assertRaisesRegex(RuntimeError, 'hash'):
                exercise.evidence(session, lambda path: 'other', ['open', 'drop'])
            thumbs.return_value = {'open': ()}
            with self.assertRaisesRegex(RuntimeError, 'thumbnail'):
                exercise.evidence(session, digest, ['open', 'drop'])

    def test_cleanup_long_private_profile_only(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(runner, 'STATE', Path(tmp).resolve()):
            s = runner.Session.__new__(runner.Session)
            s.run = runner.STATE / 'other'
            s.run.mkdir()
            with self.assertRaises(RuntimeError):
                s.remove_run()
            s.run = runner.STATE / ('f' * 32)
            deep = Path('\\\\?\\' + str(s.run)) / ('a' * 180) / ('b' * 100)
            deep.mkdir(parents=True)
            (deep / 'cache').write_bytes(b'test')
            s.remove_run()
            self.assertFalse(s.run.exists())
            self.assertTrue((runner.STATE / 'other').is_dir())

    def test_request_timestamp_is_not_consumed_by_preparation(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(lease, 'DIR', Path(tmp)), \
                patch.dict(lease.os.environ, LOCALAPPDATA=tmp), patch.object(lease, 'winreg') as reg, \
                patch.object(lease.subprocess, 'run') as submit, patch.object(lease.time, 'time') as clock:
            Path(tmp, 'identity.json').write_text('{"test":"dedicated"}')
            state = Path(tmp, 'Claude-WSL-Anode')
            state.mkdir()
            (state / 'account.sid').write_text('dedicated')
            clock.return_value = 1000000000
            request = lease.Lease(Path('a' * 32))
            clock.return_value += 90
            request.start()
            request.lock.close()
            submit.assert_called_once()
            self.assertTrue(reg.SetValueEx.call_args.args[-1].endswith('-1000000090'))

    def test_fail_closed(self):
        request = Mock()
        with patch.dict(runner.BG, verified=lambda: ('a', 'changed'), wsl=request):
            with self.assertRaises(RuntimeError):
                runner.upstream(('a', 'expected'))
            request.assert_not_called()

    def test_request_binding(self):
        lease = runner.Lease(Path('a' * 32))
        with patch.object(Path, 'read_text', return_value='b' * 32 + ' ready\n' + lease.tag + ' restoring'):
            self.assertEqual(lease.phases(), ['restoring'])


if __name__ == '__main__':
    unittest.main()
