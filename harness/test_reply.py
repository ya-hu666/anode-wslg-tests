"""Local fixtures only. No real desktop, credentials, guest or remote requests."""
import http.client
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

import reply
import runner

GATEWAY = runner.BG['GATEWAY']
PROMPT = 'test 1a2b3c reply only ok'
MODELS = b'{"data":[{"id":"claude-one"},{"id":"claude-two"}]}'


def turn(content=PROMPT, role='user', stream=True):
    return json.dumps(dict(model='claude-two', stream=stream, system='private', tools=['ignore'],
                           messages=[dict(role='user', content='history'), dict(role=role, content=content)]))


class TextReply(unittest.TestCase):
    def test_only_exact_streaming_user_turn(self):
        chat = GATEWAY['TextTurn'](PROMPT, Mock())
        block = dict(type='text', text=PROMPT)
        for raw in (turn(stream=False), turn(role='assistant'), turn('title: ' + PROMPT),
                    turn(PROMPT + '!'), turn([block, block]), turn([block, dict(type='image')]),
                    turn([dict(type='tool_result'), block]), turn([])):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                chat.message(raw, MODELS)
        self.assertEqual(chat.message(turn(), MODELS), 1)
        index = chat.message(turn([dict(type='text', text='context'), block]), MODELS)
        self.assertEqual(json.loads(reply.upstream_body(MODELS, index, PROMPT)),
                         dict(model='claude-two', max_tokens=32, stream=False,
                              messages=[dict(role='user', content=PROMPT)]))

    def test_invalid_relay_inputs(self):
        for index in (-1, True, '0', 2):
            with self.assertRaises(RuntimeError):
                reply.upstream_body(MODELS, index, PROMPT)
        with self.assertRaises(RuntimeError):
            reply.upstream_body(MODELS, 0, PROMPT + ' extra')
        with self.assertRaises(ValueError):
            GATEWAY['TextTurn']('other', Mock())

    def test_one_connection_one_turn_even_after_failure(self):
        answer = dict(type='message', role='assistant', model='claude-two', id='fixture',
                      content=[dict(type='text', text='ok')], usage=dict(output_tokens=1))
        probe = json.dumps(dict(model='claude-one', max_tokens=1, messages=[dict(role='user', content='.')]))
        for ok in (True, False):
            connect = Mock(return_value=answer)
            relay = Mock(return_value=answer if ok else dict(answer, content=[]))
            chat = GATEWAY['TextTurn'](PROMPT, relay)
            with tempfile.TemporaryDirectory() as tmp, GATEWAY['catalog'](
                    MODELS, Path(tmp) / 'marker', ('', '', 'unused-key'), chat=chat, relay=connect
            ) as (url, token, _, sent):
                def post(data):
                    conn = http.client.HTTPConnection('127.0.0.1', urlsplit(url).port, timeout=3)
                    try:
                        conn.request('POST', '/v1/messages', data, {'Authorization': 'Bearer ' + token})
                        response = conn.getresponse()
                        response.read()
                        return response.status
                    finally:
                        conn.close()
                self.assertEqual(post(turn()), 400)
                self.assertEqual(post(probe), 200)
                self.assertTrue(sent.wait(1))
                self.assertEqual(post(probe), 400)
                self.assertEqual(post(turn(stream=False)), 400)
                self.assertEqual(post(turn()), 200 if ok else 502)
                self.assertEqual(post(turn()), 409)
                self.assertEqual(chat.done.is_set(), ok)
                connect.assert_called_once()
                relay.assert_called_once_with(1)

    def test_fixture_does_not_call_upstream(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(runner, 'upstream') as upstream:
            session = reply.ReplySession.__new__(reply.ReplySession)
            session.path, session.live = Path(tmp), False
            session.check, session.running = Mock(), Mock()
            session.reply(reply.upstream_body(MODELS, 0, PROMPT), 'response')
            self.assertTrue((session.path / 'response').is_file())
            upstream.assert_not_called()

    def test_stale_hit_never_clicks(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = Mock(run=Path(tmp), center=False)
            (session.run / 'hit').write_text('1200 650 1')
            with self.assertRaisesRegex(RuntimeError, 'stale'):
                reply.ReplySession.check_notification(session, {}, {})
            session.cli.assert_not_called()

    def test_tray_exercise_is_local_only(self):
        for live, center in ((True, False), (False, True)):
            with self.assertRaisesRegex(RuntimeError, 'local fixture'):
                reply.ReplySession(live=live, center=center, menu=True)

    def test_missing_menu_does_not_click_or_force_focus(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(reply.ui, 'focus') as focus, \
                patch.object(reply, 'wait_for', side_effect=[None, TimeoutError()]):
            session = Mock(path=Path(tmp))
            with self.assertRaises(TimeoutError):
                reply.ReplySession.check_menu(session, 'folder', 'client')
            session.cli.assert_not_called()
            focus.assert_called_once_with(session, 'folder')


if __name__ == '__main__':
    unittest.main()
