"""A failed reply script is looked into by a session; the collector repeats once and only after its verdict."""
import json
import time
import unittest
from unittest.mock import patch

import test_send_now as base   # module import: its TestCases are not collected twice
import sources
delivery, main = base.delivery, base.main

BEFORE = sources.NotSent('send failed: WhatsApp Web: composer did not open (step: open chat)')
AFTER = sources.Unknown('Delivery outcome unknown (step: click)')


class Session:
    """The hub side: what the session was asked, and its verdicts."""
    def __enter__(self):
        self.asked = []
        self.p = [patch.object(main, 'to_hub', side_effect=lambda text, to='hub': self.asked.append((to, text))),
                  patch('core.journal.load_state', return_value={'sessions': {'inbox': {'state': 'idle'}}})]
        for p in self.p:
            p.start()
        return self

    def __exit__(self, *a):
        for p in self.p:
            p.stop()


def verdict(st, rid, delivered, **more):
    return {'delivery_checked': True, 'rid': rid, 'nonce': main.delivery_checks.store(st)[rid]['nonce'],
            'delivered': delivered, '_author': 'inbox', **more}


class Plain(unittest.TestCase):
    def fail(self, error, *queue):
        st = base.outside()
        with Session() as hub:
            out, calls = base.run(st, list(queue) or [base.ask('one')], error)
        return st, hub.asked, out, calls

    def test_error_before_the_click_is_checked_then_sent_exactly_once(self):
        st, asked, out, calls = self.fail(BEFORE)
        self.assertEqual((base.kinds(out, 'one'), calls), (['send_blocked'], ['Text one']))
        self.assertEqual([to for to, _ in asked], ['inbox'])
        for part in ('one', 'step: open chat', 'Text one', 'WhatsApp', 'delivery_checked'):
            self.assertIn(part, asked[0][1])
        st = json.loads(json.dumps(st))
        no = verdict(st, 'one', False)
        with Session() as hub:
            out, calls = base.run(st, [no, no], None)
        self.assertEqual((calls, base.kinds(out, 'one')), (['Text one'], ['sent', 'delivery_check_rejected']))
        self.assertEqual(hub.asked, [])

    def test_the_repeat_failing_too_is_final(self):
        st, *_ = self.fail(BEFORE)
        with Session() as hub:
            out, calls = base.run(st, [verdict(st, 'one', False)], AFTER)
            again, more = base.run(st, [verdict(st, 'one', False)], None)
        self.assertEqual((calls, more, hub.asked), (['Text one'], [], []))
        self.assertTrue(out[-1]['unresolved'])

    def test_timeout_after_the_click_waits_for_the_verdict(self):
        st, asked, out, calls = self.fail(AFTER)
        self.assertTrue(out[-1]['unresolved'])
        self.assertIn('unknown whether', asked[0][1])
        with Session():
            out, calls = base.run(st, [base.ask('one'), verdict(st, 'one', True)], None)
        self.assertEqual(calls, [])
        self.assertEqual(base.kinds(out, 'one'), ['send_failed', 'sent'])
        self.assertNotIn('w', st['open'])

    def test_restart_inside_the_transport_reports_unknown_and_asks(self):
        st, kept = base.outside(), []

        def die(text):
            kept.append(json.dumps(st))
            raise KeyboardInterrupt
        with Session(), self.assertRaises(KeyboardInterrupt):
            base.run(st, [base.ask('one'), base.ask('two', 'one')], die)
        st, out = json.loads(kept[0]), []
        with Session() as hub, patch.object(main, 'save'):
            main.recover_sends(st, out.append)
            main.recover_sends(st, out.append)
        self.assertEqual([(p['kind'], p['rid'], p['unresolved']) for p in out], [('send_failed', 'one', True)])
        self.assertEqual(len(hub.asked), 1)
        with Session():
            out, calls = base.run(st, [base.ask('one'), base.ask('two', 'one')], None)
            self.assertEqual(calls, ['Text two'])
            self.assertEqual(base.run(st, [verdict(st, 'one', False)], None)[1], [])   # the conversation was answered

    def test_what_the_owner_did_meanwhile_wins(self):
        for text in ('Text one', 'Edited'):
            st, *_ = self.fail(BEFORE)
            with Session():
                out, calls = base.run(st, [base.ask('retry', text=text), verdict(st, 'one', False)], None)
            self.assertEqual(calls, [text])
            self.assertEqual(out[-1]['kind'], 'delivery_check_rejected')

    def test_a_repeat_never_overtakes_what_left_later(self):
        for second in (None, AFTER):
            st = {**base.outside(), 'open': {}}
            with Session():
                base.run(st, [base.ask('one'), base.ask('two', 'one')], lambda text: AFTER if text == 'Text one' else second)
                out, calls = base.run(json.loads(json.dumps(st)), [verdict(st, 'one', False)], None)
            self.assertEqual(calls, [])
            self.assertEqual([(p['kind'], p['rid'], p.get('unresolved')) for p in out], [('send_failed', 'one', None)])

    def test_a_late_verdict_ends_as_not_sent_instead_of_an_endless_unknown(self):
        st, *_ = self.fail(AFTER)
        main.delivery_checks.store(st)['one']['at'] = time.time() - 3 * 3600
        with Session():
            out, calls = base.run(st, [verdict(st, 'one', False)], None)
        self.assertEqual((calls, [p['kind'] for p in out], 'unresolved' in out[0]), ([], ['send_failed'], False))

    def test_retry_pressed_while_the_repeat_was_leaving_is_not_a_second_message(self):
        st, *_ = self.fail(BEFORE)
        pressed = base.ask('retry', text='Text one')
        with Session():
            out, calls = base.run(st, [verdict(st, 'one', False), pressed], None)
            self.assertEqual((calls, base.kinds(out, 'retry')), (['Text one'], ['send_blocked']))
            later = base.ask('again', text='Text one', ts=time.time() + 5)
            self.assertEqual(base.run(st, [later], None)[1], ['Text one'])   # the same words on purpose, afterwards

    def test_a_foreign_a_stale_or_a_vague_verdict_sends_nothing(self):
        for more in ({'_author': 'other'}, {'nonce': 'x'}, {'delivered': 'no'}, {'rid': 'unknown'}):
            st, *_ = self.fail(BEFORE)
            with Session():
                self.assertEqual(base.run(st, [{**verdict(st, 'one', False), **more}], None)[1], [])
        st, *_ = self.fail(BEFORE)
        main.delivery_checks.store(st)['one']['at'] = time.time() - 3 * 3600
        with Session():
            self.assertEqual(base.run(st, [verdict(st, 'one', False)], None)[1], [])

    def test_the_triage_draft_and_a_held_reply_are_not_checked(self):
        st = {**base.outside(), 'cfg': {'inbox_guard': True}}
        with Session() as hub:
            base.run(st, [base.ask('auto', automatic=True)], BEFORE)
            base.run(base.outside(), [base.ask('night')], sources.Held('night', 'closed'))
        self.assertEqual(hub.asked, [])

    def test_only_a_session_post_becomes_a_verdict(self):
        body = {'kind': 'delivery_checked', 'rid': 'one', 'nonce': 'n', 'delivered': False}
        choice = main.Choice('/dev/null')
        for channel in ('session', 'plugin', 'web'):
            choice.line(json.dumps({'type': 'ext.post', 'data': {'plugin': main.NAME, 'channel': channel, 'sender': 'inbox',
                                                                 'text': json.dumps(body)}}).encode())
        self.assertEqual([q['_author'] for q in choice.take_sends()], ['inbox'])


class Teams(base.Teams):
    """The guarded route: the claim stays closed until the verdict."""
    def failed(self, fail):
        token = delivery.context(self.st, 'a')
        with Session() as hub:
            out = self.send(self.ask('one', token), fail=fail)
        self.assertEqual((base.kinds(out, 'one'), len(hub.asked)), (['send_uncertain'], 1))
        return token

    def test_not_delivered_goes_once_with_the_clients_own_token(self):
        token = self.failed(RuntimeError('lost'))
        with Session():
            out = self.send(verdict(self.st, 'one', False))
            self.send(verdict(self.st, 'one', False))
        self.assertEqual(self.sent, ['Text one', 'Text one'])   # the lost attempt and the only repeat
        self.assertEqual(next(p for p in out if p['kind'] == 'sent')['submitted_inbox'], token)

    def test_delivered_needs_the_message_id_and_sends_nothing(self):
        token = self.failed(RuntimeError('lost'))
        with Session():
            self.assertEqual(self.send(verdict(self.st, 'one', True))[-1]['kind'], 'delivery_check_rejected')
            out = self.send(verdict(self.st, 'one', True, message_id='own-1'))
        sent = next(p for p in out if p['kind'] == 'sent')
        self.assertEqual((sent['receipt']['id'], sent['submitted_inbox'], len(self.sent)), ('own-1', token, 1))

    def test_the_repeat_goes_after_the_lost_attempt_consumed_the_owners_hold(self):
        self.hold('web-a')
        self.failed(RuntimeError('lost'))
        with Session():
            self.send(verdict(self.st, 'one', False))
        self.assertEqual(self.sent, ['Text one', 'Text one'])

    def test_a_retry_refused_meanwhile_does_not_leave_the_chat_blocked(self):
        self.failed(RuntimeError('lost'))
        with Session():
            self.send(self.ask('two', delivery.context(self.st, 'a')))
            out = self.send(verdict(self.st, 'one', False))
            self.assertEqual((out[-1]['kind'], out[-1]['rid'], len(self.sent)), ('send_failed', 'one', 1))
            self.send(self.ask('three', delivery.context(self.st, 'a')))
        self.assertEqual(self.sent[1:], ['Text three'])

    def test_an_unreadable_chat_is_checked_too(self):
        with Session() as hub:
            rows, self.rows = self.rows, None
            out = self.send(self.ask('one'))
            self.assertEqual((out[-1]['reason'], len(hub.asked)), ('source_unreadable', 1))
            self.rows = rows
            self.send(verdict(self.st, 'one', False))
        self.assertEqual(self.sent, ['Text one'])


for name in [n for n in dir(base.Teams) if n.startswith('test_')]:
    setattr(Teams, name, None)   # inherited cases run in their own module


if __name__ == '__main__':
    unittest.main()
