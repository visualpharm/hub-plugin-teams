"""The owner's own reply after the other person wrote more (send.seen): what was on screen at the press does not hold it
back, what was not is shown first. Synthetic chat and transport only; requests go through the real feed parser."""
import copy
from datetime import datetime
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ['HUB_STATE_DIR'] = tempfile.mkdtemp(prefix='teams-seen-')  # never the live plugin state
os.environ['HUB_EXTENSION'] = 'example:teams'
import main
import inbox_delivery as delivery

AT = '2026-10-15T12:%02d:00.120Z'


def on_screen(*minutes):
    return [round(datetime.fromisoformat((AT % m).replace('Z', '+00:00')).timestamp() * 1000) for m in minutes]


def line(minute, text='More words', **extra):
    return {'id': f'm{minute}', 'messageType': 'message', 'createdDateTime': AT % minute,
            'from': {'user': {'id': 'counterpart', 'displayName': 'Review colleague'}}, 'body': {'content': text}, **extra}


class Chat:
    """The chat as Graph returns it: newest first, `top` at most, filter `createdDateTime lt`."""
    def __init__(self, *rows):
        self.rows, self.reads = list(rows), []
        self.mcp = Mock(); self.mcp.call.side_effect = self.graph

    def close(self):
        pass

    def graph(self, tool, args, **kw):
        if tool == 'get-current-user':
            return {'id': 'me'}
        assert tool == 'list-chat-messages', 'the transport is patched: ' + tool
        self.reads.append(args)
        rows = sorted(self.rows, key=lambda m: m['createdDateTime'], reverse=True)
        if args.get('filter'):
            rows = [m for m in rows if m['createdDateTime'] < args['filter'].split(' lt ')[1]]
        return {'value': copy.deepcopy(rows[:args['top']])}


class SeenBoundary(unittest.TestCase):
    def setUp(self):
        self.ref = {'chat': 'chat-a', 'msg': 'm0'}
        self.st = {'me': {'id': 'me'}, 'cfg': {'inbox_guard': True}, 'refs': {}, 'open': {},
                   'hours': {'from': '00:00', 'to': '24:00', 'weekends': True}}
        self.incoming('a', 0, 'The question')
        self.chat = Chat(line(0, 'The question'))
        self.sent, self.n = [], 0

    def incoming(self, key, minute, text):
        ref = {'chat': 'chat-a', 'msg': f'm{minute}'}
        delivery.observe(self.st, {'key': key, 'text': text, 'at': AT % minute, 'src': 'dm', 'box': 'chat-a', 'ref': ref,
                                   'from': 'Review colleague', 'contact': 'chat-a'})
        self.st['refs'][key] = ref; self.st['open'][key] = ['chat-a', AT % minute]

    def wrote(self, *minutes):
        for m in minutes:
            self.incoming(f'k{m}', m, 'More words'); self.chat.rows.append(line(m))

    def token(self):
        return delivery.context(self.st, 'a')

    def press(self, channel='web', owner=True, sender=None, **fields):
        """One request as a client posts it, read by the collector's own parser."""
        self.n += 1
        q = {'kind': 'send', 'id': 'a', 'rid': f'r{self.n}', 'text': 'The answer', 'inbox': self.token(), 'editor': 'web-1', **fields}
        event = {'seq': self.n, 'type': 'ext.post', 'data': {'plugin': main.NAME, 'channel': channel, 'owner': owner,
                 **({'sender': sender} if sender else {}), 'text': json.dumps(q)}}
        choice = main.Choice.__new__(main.Choice); choice.sends, choice.recent, choice.ids, choice.before = [], [], None, None
        choice.line(json.dumps(event).encode())
        out = []
        def transport(st, reader, ref, text, **kw):
            self.sent.append(text); return {'id': f'own{len(self.sent)}', 'chatId': 'chat-a'}
        with patch.object(main, 'save'), patch.object(main, 'deliver', side_effect=transport):
            main.send_replies(self.st, self.chat, choice.sends, out.append)
        return q, out

    def kinds(self, out):
        return [p['kind'] for p in out]

    def test_the_case_a_question_two_newer_lines_a_stale_press_and_its_resend(self):
        old = self.token()
        self.wrote(15, 48)
        q, out = self.press(inbox=old, seen=on_screen(15, 48))
        self.assertEqual(self.kinds(out), ['send_blocked']); self.assertIn('Inbox changed', out[0]['error'])
        _, out = self.press(inbox=out[0]['inbox'], seen=on_screen(15, 48), replaces=q['rid'])
        self.assertEqual(self.kinds(out), ['sent', 'answered'], out)
        self.assertEqual(self.sent, ['The answer'])

    def test_an_unseen_line_is_shown_and_the_next_press_sends(self):
        self.wrote(15, 48)
        q, out = self.press(seen=on_screen(15))
        self.assertEqual(self.kinds(out), ['thread', 'send_blocked'], out)
        self.assertEqual(out[1]['reason'], 'newer_messages')
        self.assertTrue(out[0]['newer'])
        self.assertEqual([i['at'] for i in out[0]['items']], [AT % 0, AT % 15, AT % 48])
        self.assertEqual(self.sent, [])
        _, out = self.press(seen=on_screen(15, 48))
        self.assertEqual(self.kinds(out), ['sent', 'answered'], out)
        self.assertEqual(self.sent, ['The answer'])

    def test_a_line_missing_on_screen_between_the_shown_ones_is_shown_first(self):
        self.chat.rows.append(line(5, 'Never mind, solved'))   # no card for it: the page has not drawn it
        self.wrote(10)
        _, out = self.press(seen=on_screen(10))
        self.assertEqual(self.kinds(out), ['thread', 'send_blocked'], out)
        self.assertIn('Never mind, solved', [i['text'] for i in out[0]['items']])
        self.assertEqual(self.kinds(self.press(seen=on_screen(5, 10))[1]), ['sent', 'answered'])

    def test_one_delivery_for_a_repeated_request_and_for_a_second_press(self):
        self.wrote(15)
        q, _ = self.press(seen=on_screen(15))
        for again in (q, {**q, 'rid': 'other'}):   # the same request again; another tab with the same token
            self.press(**{k: v for k, v in again.items() if k != 'kind'})
        self.assertEqual(self.sent, ['The answer'])

    def test_one_refused_reply_is_replaced_once(self):
        old = self.token(); self.wrote(15)
        q, out = self.press(inbox=old, seen=on_screen(15))
        self.press(inbox=out[0]['inbox'], seen=on_screen(15), replaces=q['rid'])
        _, out = self.press(seen=on_screen(15), replaces=q['rid'])
        self.assertEqual(self.kinds(out), ['send_blocked'])
        self.assertEqual(self.sent, ['The answer'])

    def test_without_the_field_and_for_an_automatic_reply_the_check_is_as_strict_as_before(self):
        self.wrote(15)
        for fields in ({}, {'seen': AT % 59}, {'seen': 5}, {'seen': [AT % 15]}, {'seen': on_screen(15) * 201}):
            _, out = self.press(**fields)
            self.assertEqual(self.kinds(out), ['send_blocked'], fields)
            self.assertEqual(out[0]['reason'], 'newer_messages')
        with patch.object(main, 'triage_plugin', return_value='triage'):
            _, out = self.press(channel='plugin', owner=False, sender='ext:triage', editor=None, seen=on_screen(15))
        self.assertEqual((self.kinds(out), out[0].get('reason')), (['send_blocked'], 'newer_messages'))
        self.assertEqual(self.sent, [])

    def test_system_deleted_and_own_delivered_lines_do_not_hold_the_reply(self):
        self.press(seen=[]); self.assertEqual(len(self.sent), 1)
        self.chat.rows += [line(20, id='own1', **{'from': {'user': {'id': 'me'}}}), line(21, messageType='systemEventMessage', **{'from': None}),
                           line(22, deletedDateTime=AT % 23)]
        self.incoming('b', 25, 'Another question'); self.chat.rows.append(line(25, 'Another question'))
        self.chat.rows += [line(26, messageType='systemEventMessage', **{'from': None}), line(27, deletedDateTime=AT % 28)]
        _, out = self.press(id='b', inbox=delivery.context(self.st, 'b'), seen=on_screen(25))
        self.assertEqual(self.kinds(out), ['sent', 'answered'], out)

    def test_a_delivered_reply_after_the_source_does_not_hold_the_next_question(self):
        """Two questions in one chat: the first is answered after the second was written, then the second is answered."""
        self.wrote(15)
        self.press(seen=on_screen(15)); self.assertEqual(len(self.sent), 1)
        self.chat.rows.append(line(20, 'The answer', id='own1', **{'from': {'user': {'id': 'me', 'displayName': 'Owner'}}}))
        _, strict = self.press(id='k15', inbox=delivery.context(self.st, 'k15'))
        self.assertEqual((self.kinds(strict), strict[0].get('reason')), (['send_blocked'], 'newer_messages'))
        _, out = self.press(id='k15', inbox=delivery.context(self.st, 'k15'), seen=[])
        self.assertEqual(self.kinds(out), ['sent', 'answered'], out)
        self.assertEqual(len(self.sent), 2)

    def test_two_hundred_lines_on_screen_and_a_long_reply(self):
        rows = [line(0, id=f'n{n}') | {'createdDateTime': f'2026-10-15T{12 + n // 60}:{n % 60:02d}:30.120Z'} for n in range(200)]
        self.chat.rows += rows
        seen = [round(datetime.fromisoformat(r['createdDateTime'].replace('Z', '+00:00')).timestamp() * 1000) for r in rows]
        _, out = self.press(text='A long answer. ' * 100, seen=seen)
        self.assertEqual(self.kinds(out), ['sent', 'answered'], out)
        self.assertEqual(self.sent, ['A long answer. ' * 100])

    def test_own_words_from_another_app_are_shown_first(self):
        self.chat.rows.append(line(20, 'Answered from the phone', **{'from': {'user': {'id': 'me', 'displayName': 'Owner'}}}))
        _, out = self.press(seen=[])
        self.assertEqual(self.kinds(out), ['thread', 'send_blocked'])
        self.assertTrue(out[0]['items'][-1]['me'])

    def test_a_line_without_words_is_visible(self):
        self.chat.rows.append(line(20, '', attachments=[{'name': 'plan.png', 'contentType': 'image/png'}]))
        self.chat.rows.append(line(21, '<img src="x">', **{'from': {'application': {'id': 'app', 'displayName': 'Build bot'}}}))
        _, out = self.press(seen=[])
        self.assertEqual([(i['from'], i['text']) for i in out[0]['items'][1:]], [('Review colleague', '📎 plan.png'), ('Build bot', '📎')])
        self.assertEqual(self.kinds(self.press(seen=on_screen(20, 21))[1]), ['sent', 'answered'])

    def test_a_question_far_above_is_still_found(self):
        self.wrote(*range(1, 56))
        _, out = self.press(seen=on_screen(*range(1, 56)))
        self.assertEqual(self.kinds(out), ['sent', 'answered'], out)
        self.assertEqual([r['top'] for r in self.chat.reads], [50, 50])

    def test_an_unseen_line_above_the_newest_page_is_found(self):
        self.wrote(*range(1, 56))
        _, out = self.press(seen=on_screen(1, *range(3, 56)))
        self.assertEqual(self.kinds(out)[-1], 'send_blocked'); self.assertEqual(out[-1]['reason'], 'newer_messages')
        self.assertIn(AT % 2, [i['at'] for p in out[:-1] for i in p['items']])

    def test_a_further_reply_after_newer_lines_is_not_a_dead_end(self):
        self.press(seen=[])
        self.chat.rows.append(line(20, id='own1', **{'from': {'user': {'id': 'me'}}}))
        followup = self.token(); self.assertTrue(followup['manual_followup'])
        _, out = self.press(seen=on_screen(20)); self.assertEqual(self.kinds(out), ['sent', 'answered'], out)
        self.assertEqual(len(self.sent), 2)

    def test_a_reply_set_for_later_keeps_its_boundary(self):
        self.wrote(15)
        _, out = self.press(seen=on_screen(15), at='2099-01-01T00:00:00Z')
        self.assertEqual(self.kinds(out), ['scheduled'])
        self.assertEqual(self.st['later']['r1']['seen'], on_screen(15))


if __name__ == '__main__':
    unittest.main()
