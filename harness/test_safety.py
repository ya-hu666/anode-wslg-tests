"""Offline checks for Windows. Never request a task or touch the live desktop."""
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import runner


class Safety(unittest.TestCase):
    def test_installer_pins_script(self):
        expected = hashlib.sha256((runner.HERE / 'task.ps1').read_bytes()).hexdigest().upper()
        installer = (runner.HERE.parent / 'Manage-Guard.ps1').read_text(encoding='utf8')
        self.assertIn("if($hash -ne '" + expected + "')", installer)

    def test_reject_changed_seat(self):
        session = runner.Session.__new__(runner.Session)
        session.parent, session.seat = 1, 2
        session.stop = Mock()
        session.stop.exists.return_value = False
        session.phases = Mock(return_value=['ready'])
        seat = dict(state='ready', session=2, parentSession=1, agentReady=True,
                    viewerVisible=False, viewOnly=True, pointerGuard={'installed': True})
        session.cli = Mock(return_value=json.dumps(seat))
        session.check()
        for mutation in [dict(viewerVisible=True), dict(viewOnly=False), dict(parentSession=3),
                         dict(session=1), dict(session=3), dict(pointerGuard={'installed': False})]:
            session.cli.return_value = json.dumps({**seat, **mutation})
            with self.assertRaises(RuntimeError):
                session.check()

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
