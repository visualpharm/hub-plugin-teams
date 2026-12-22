"""The owner's pressed reply goes at once: queue order, early receipt, an edited source. Mocked transport only."""
import copy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_inbox_delivery as base   # module import: its TestCase is not collected twice
import sources
delivery, main, state = base.delivery, base.main, base.state

AT = '2026-10-15T12:00:00Z'
WA = {'send': '/bin/false', 'wa': 'line', 'to': '100@c.us'}


def outside(ref=WA):
    return {'refs': {'w': dict(ref)}, 'open': {'w': ['wa:100', AT]},
            'hours': {'from': '00:00', 'to': '24:00', 'weekends': True}}


def ask(rid, after=None, **more):
    return {'id': 'w', 'rid': rid, 'text': f'Text {rid}', 'ts': time.time(), **({'after': after} if after else {}), **more}


def run(st, queue, deliver, now=None):
    out, calls = [], []

    def send(st_, reader, ref, text=None, *a, **k):
        calls.append(text)
        result = deliver(text) if callable(deliver) else deliver
        if isinstance(result, Exception):
            raise result
        return result
    reader = type('Reader', (), {'close': lambda self: None})()
    with patch.object(main, 'save'), patch.object(main, 'deliver', side_effect=send):
        main.send_replies(st, reader, queue, out.append, **({'now': now} if now else {}))
    return out, calls


def kinds(out, rid):
    return [p['kind'] for p in out if p.get('rid') == rid]


class Queue(unittest.TestCase):
    def test_the_journal_request_keeps_its_place_in_the_queue(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'journal.jsonl')
            rows = [{'type': 'ext.post', 'ts': time.time(), 'data': {'plugin': main.NAME, 'owner': True, 'channel': 'web', 'text': json.dumps(body)}}
                    for body in ({'kind': 'send', 'id': 'w', 'rid': 'one', 'text': 'A'},
                                 {'kind': 'send', 'id': 'w', 'rid': 'two', 'text': 'B', 'after': 'one'})]
            path.write_text(''.join(json.dumps(row) + '\n' for row in rows))
            choice = main.Choice(str(path))
            choice.poll()
            self.assertEqual([q.get('after') for q in choice.take_sends()], [None, 'one'])

    def test_both_go_in_order_and_a_failed_first_keeps_the_second_visible(self):
        st = outside()
        out, calls = run(st, [ask('one'), ask('two', 'one'), ask('three', 'two')], None)
        self.assertEqual(calls, ['Text one', 'Text two', 'Text three'])
        self.assertEqual([p['rid'] for p in out if p['kind'] == 'sent'], ['one', 'two', 'three'])
        st = outside()
        queue = [ask('one'), ask('two', 'one'), ask('three', 'two')]
        out, calls = run(st, queue, sources.NotSent('refused'))
        self.assertEqual(calls, ['Text one'])
        for rid in ('two', 'three'):
            event = next(p for p in out if p.get('rid') == rid)
            self.assertEqual((event['kind'], event['reason']), ('send_blocked', 'previous_failed'))
        # after a restart the refused ones stay refused: nothing goes later on its own
        st = json.loads(json.dumps(st))
        out, calls = run(st, queue, None)
        self.assertEqual(calls, [])
        self.assertEqual(kinds(out, 'two'), ['send_blocked'])

    def test_unknown_outcome_of_the_first_is_never_repeated_and_the_second_goes(self):
        st = outside()
        out, calls = run(st, [ask('one'), ask('two', 'one')],
                         lambda text: sources.Unknown('unknown') if text == 'Text one' else None)
        first = next(p for p in out if p.get('rid') == 'one')
        self.assertEqual((first['kind'], first.get('unresolved')), ('send_failed', True))
        self.assertEqual(kinds(out, 'two'), ['sent'])
        self.assertEqual(run(st, [ask('one')], None)[1], [])

    def test_restart_in_the_middle_of_the_first_sends_only_the_second(self):
        st, snaps = outside(), []
        with patch.object(main, 'save', side_effect=lambda s: snaps.append(copy.deepcopy(s))), \
                patch.object(main, 'deliver', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                main.send_replies(st, Mock(), [ask('one'), ask('two', 'one')], lambda e: None)
        out, calls = run(json.loads(json.dumps(snaps[-1])), [ask('one'), ask('two', 'one')], None)
        self.assertEqual(calls, ['Text two'])
        self.assertTrue(next(p for p in out if p.get('rid') == 'one').get('unresolved'))

    def test_a_request_whose_previous_never_arrived_is_not_sent(self):
        out, calls = run(outside(), [ask('two', 'lost')], None)
        self.assertEqual(calls, [])
        self.assertEqual(kinds(out, 'two'), ['send_blocked'])

    def test_the_second_waits_for_the_morning_behind_the_first(self):
        st = outside()
        night = datetime(2026, 10, 15, 4, 0, tzinfo=timezone.utc)
        out, calls = run(st, [ask('one'), ask('two', 'one')], sources.Held('night', 'night'), night)
        self.assertEqual(calls, ['Text one'])
        self.assertEqual([kinds(out, r) for r in ('one', 'two')], [['scheduled'], ['scheduled']])
        st = json.loads(json.dumps(st))
        out, calls = run(st, [], None, datetime(2026, 10, 17, 4, 0, tzinfo=timezone.utc))
        self.assertEqual(calls, ['Text one', 'Text two'])
        self.assertEqual(st['later'], {})


class EarlyReceipt(unittest.TestCase):
    def command(self, folder, body):
        path = Path(folder, 'send')
        path.write_text(f'#!{sys.executable}\nimport sys,time,json,pathlib\nif "--help" in sys.argv:\n    print("--json"); sys.exit()\n{body}\n')
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return str(path)

    def test_sent_as_soon_as_the_command_reports_it_and_the_rest_still_finishes(self):
        for ref in ({'wa': 'line', 'to': '100@c.us'}, {'tg': '100'}):
            with self.subTest(ref=ref), tempfile.TemporaryDirectory() as folder:
                mark, go = Path(folder, 'finished'), Path(folder, 'go')
                cmd = self.command(folder, 'print(json.dumps({"ok":True,"kind":"x","id":"1"}))\n'
                                           f'end=time.time()+3\nwhile not pathlib.Path({str(go)!r}).exists() and time.time()<end: time.sleep(.05)\n'
                                           f'pathlib.Path({str(mark)!r}).write_text("x")')
                sources.reply({**ref, 'send': cmd}, 'Text')
                self.assertFalse(mark.exists())   # the command is still at its tail work
                go.touch()
                for _ in range(100):
                    if mark.exists():
                        break
                    time.sleep(0.1)
                self.assertTrue(mark.exists())

    def test_refusals_keep_their_meaning_and_a_timeout_is_unknown(self):
        cases = [('sys.exit("send failed: WhatsApp Web: chat not found")', sources.NotSent),
                 ('sys.exit("send failed: WhatsApp Web: submitted; reconcile before retry")', sources.Unknown),
                 ('sys.exit("Blocked: quiet hours")', sources.Held), ('sys.exit("no route")', sources.Unknown)]
        for body, kind in cases:
            with self.subTest(body=body), tempfile.TemporaryDirectory() as folder:
                with self.assertRaises(OSError) as caught:
                    sources.reply({'wa': 'line', 'to': '100@c.us', 'send': self.command(folder, body)}, 'Text')
                self.assertIs(type(caught.exception), kind)
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(subprocess.TimeoutExpired):
                sources.run_sent([self.command(folder, 'time.sleep(30)')], 1)
        for ref in ({'wa': 'line', 'to': '100@c.us', 'send': '/bin/false'}, {'tg': '100', 'send': '/bin/false'},
                    {'mail': 'box', 'thread': 't', 'cmd': '/bin/false'}):
            with self.subTest(ref=ref), patch.object(sources, 'run', side_effect=subprocess.TimeoutExpired('x', 180)):
                with self.assertRaises(sources.Unknown):
                    sources.reply(ref, 'Text')


class Teams(unittest.TestCase):
    def setUp(self):
        self.st = state()
        self.st['refs']['a']['msg'] = 'source'
        delivery.observe(self.st, {**base.incoming(), 'ref': self.st['refs']['a']})
        self.rows = [{'id': 'source', 'messageType': 'message', 'createdDateTime': AT,
                      'from': {'user': {'id': 'counterpart'}}, 'body': {'content': 'Verified facts'}}]
        self.sent = []

    def ask(self, rid, token=None, **more):
        return {'id': 'a', 'rid': rid, 'text': f'Text {rid}', 'editor': 'web-a', 'ts': time.time(),
                'inbox': token or delivery.context(self.st, 'a'), **more}

    def send(self, *queue, fail=None):
        out = []

        def graph(tool, args):
            return {'id': 'account-a'} if tool == 'get-current-user' else {'value': copy.deepcopy(self.rows)}

        def deliver(st, reader, ref, text, **k):
            self.sent.append(text)
            if fail:
                raise fail
            n = len(self.sent)
            self.rows.insert(0, {'id': f'own-{n}', 'messageType': 'message', 'createdDateTime': f'2026-10-15T12:0{n}:00Z',
                                 'from': {'user': {'id': 'account-a'}}, 'body': {'content': text}})
            return {'id': f'own-{n}'}
        reader = Mock(); reader.mcp.call.side_effect = graph
        with patch.object(main, 'save'), patch.object(main, 'deliver', side_effect=deliver):
            main.send_replies(self.st, reader, list(queue), out.append)
        return out

    def test_queued_replies_with_the_same_token_go_in_order_once(self):
        token = delivery.context(self.st, 'a')
        queue = [self.ask('one', token), self.ask('two', token, after='one'), self.ask('three', token, after='two')]
        out = self.send(*queue)
        self.assertEqual(self.sent, ['Text one', 'Text two', 'Text three'])
        for event in (p for p in out if p['kind'] == 'sent'):
            self.assertEqual(event['submitted_inbox'], token)   # the client matches its own token
        self.st = json.loads(json.dumps(self.st))
        out = self.send(*queue)
        self.assertEqual(len(self.sent), 3)
        self.assertEqual([(p['kind'], p['state'], p['original_rid']) for p in out],
                         [('send_duplicate', 'sent', r) for r in ('one', 'two', 'three')])

    def hold(self, editor):
        return delivery.control(self.st, {'id': 'a', 'rid': 'hold-' + editor, 'action': 'hold', 'editor': editor,
                                          'inbox': delivery.context(self.st, 'a')})

    def test_a_reply_pressed_before_its_own_hold_was_confirmed_goes(self):
        token = delivery.context(self.st, 'a')
        self.hold('web-a')
        out = self.send(self.ask('one', token), self.ask('two', token, after='one'))
        self.assertEqual(self.sent, ['Text one', 'Text two'])
        self.assertEqual([p['submitted_inbox'] for p in out if p['kind'] == 'sent'], [token, token])

    def test_the_hold_and_an_edit_of_the_message_together_do_not_stop_the_reply(self):
        token = delivery.context(self.st, 'a')
        self.hold('web-a')
        self.rows[0]['body']['content'] = 'Edited facts'
        self.send(self.ask('one', token))
        self.assertEqual(self.sent, ['Text one'])

    def test_another_clients_hold_and_an_automatic_reply_still_keep_the_old_token_refused(self):
        token = delivery.context(self.st, 'a')
        self.hold('phone')
        self.assertEqual(kinds(self.send(self.ask('one', token)), 'one'), ['send_blocked'])
        self.assertEqual(delivery.rebase(self.st, self.ask('two', token, automatic=True))['inbox'], token)
        self.assertEqual(self.sent, [])

    def test_without_the_queue_mark_or_with_a_newer_message_the_second_is_still_refused(self):
        token = delivery.context(self.st, 'a')
        out = self.send(self.ask('one', token), self.ask('two', token))
        self.assertEqual(kinds(out, 'two'), ['send_blocked'])
        self.rows.insert(0, {**self.rows[-1], 'id': 'newer', 'createdDateTime': '2026-10-15T12:05:00Z'})
        out = self.send(self.ask('three', token, after='one'))
        self.assertEqual([p.get('reason') for p in out if p.get('rid') == 'three'], ['newer_messages'])
        self.assertEqual(self.sent, ['Text one'])

    def test_unknown_first_keeps_the_second_unsent_and_visible(self):
        token = delivery.context(self.st, 'a')
        out = self.send(self.ask('one', token), self.ask('two', token, after='one'), fail=RuntimeError('lost'))
        self.assertEqual((kinds(out, 'one'), kinds(out, 'two')), (['send_uncertain'], ['send_blocked']))
        self.assertEqual(self.sent, ['Text one'])

    def test_the_owners_reply_goes_after_the_counterpart_edited_the_message(self):
        token = delivery.context(self.st, 'a')
        self.rows[0]['body']['content'] = 'Edited facts'
        out = self.send(self.ask('one', token), self.ask('two', token, after='one'))
        self.assertEqual(self.sent, ['Text one', 'Text two'])
        self.assertEqual(delivery.store(self.st)['items']['a']['source_text'], 'Edited facts')
        self.assertEqual(next(p for p in out if p['kind'] == 'sent')['submitted_inbox'], token)

    def test_an_edit_the_collector_saw_first_does_not_refuse_the_pressed_reply(self):
        token = delivery.context(self.st, 'a')
        self.rows[0]['body']['content'] = 'Edited facts'
        delivery.observe(self.st, {**base.incoming(text='Edited facts'), 'ref': self.st['refs']['a']})
        self.send(self.ask('one', token))
        self.assertEqual(self.sent, ['Text one'])

    def test_the_agents_draft_waits_after_an_edit(self):
        token = delivery.context(self.st, 'a')
        self.rows[0]['body']['content'] = 'Edited facts'
        out = self.send(self.ask('auto', token, automatic=True))
        self.assertEqual(self.sent, [])
        self.assertEqual(out[-1]['reason'], 'source_changed')
        delivery.observe(self.st, {**base.incoming(text='Edited facts'), 'ref': self.st['refs']['a']})
        self.send(self.ask('auto-2', token, automatic=True))
        self.assertEqual(self.sent, [])

    def test_a_deleted_or_replaced_message_still_refuses(self):
        for change in ({'deletedDateTime': AT}, {'createdDateTime': '2026-10-15T11:00:00Z'},
                       {'attachments': [{'contentType': 'reference'}]}):
            with self.subTest(change=change):
                self.setUp()
                self.rows[0].update(change)
                self.assertEqual(self.send(self.ask('one'))[-1]['reason'], 'source_changed')
                self.assertEqual(self.sent, [])


if __name__ == '__main__':
    unittest.main()
