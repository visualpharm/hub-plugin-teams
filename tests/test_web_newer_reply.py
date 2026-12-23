"""An answer to a question after which the other person wrote more (the owner's own press; synthetic conversation).
Runs only its own scenarios: the inherited acceptance tests stay in test_web_editor."""
from datetime import datetime, timedelta, timezone
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_web_editor
from test_web_editor import InboxWebAcceptance

STALE = 'Inbox changed; refresh the current item before acting'
NEWER = 'A newer message arrived in the chat; reply not sent. Review it and send again'


class NewerReply(InboxWebAcceptance):
    def at(self, minutes):
        return (self.asked + timedelta(minutes=minutes)).isoformat().replace('+00:00', 'Z')

    def shown(self, *minutes):
        return [round((self.asked + timedelta(minutes=m)).timestamp() * 1000) for m in minutes]

    def setup_question(self, seen=True):
        self.asked = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=3)
        self.seed_inbox(target='synthetic-target', msg={'at': self.at(0)})
        if seen: self.feed({'kind': 'config', 'inbox_protocol': {'version': 1, 'takeover': True}, 'history': 1, 'reply_replay': 1, 'reply_seen': 1})
        self.acknowledge(self.queued('draft_control'))

    def owner(self, q):
        self.ev('ext.post', None, plugin='teams', channel='web', owner=True, text=json.dumps(q))

    def newer(self, *rows, at=(15, 148), **extra):
        items = [{'at': self.at(0), 'from': 'Review colleague', 'me': False, 'text': 'Please check the navigation.', 'id': 'g0', 'source': True}]
        items += [{'at': self.at(m), 'from': 'Review colleague', 'me': False, 'text': t, 'id': f'g{m}'} for m, t in zip(at, rows)]
        self.feed({'kind': 'thread', 'id': 'source-a', 'part': 0, 'of': 1, 'items': items, 'more': False, **extra})

    def send(self, text):
        self.edit(text)
        self.page({'mclick': '.tm-shared-compose button[type=submit]'})
        q = self.queued('send'); self.owner(q)
        return q

    def blocked(self, q, error=NEWER, reason='newer_messages', **extra):
        self.feed({'kind': 'send_blocked', 'id': q['id'], 'rid': q['rid'], 'target': q['target'], 'error': error,
                   **({'reason': reason} if reason else {}), **extra})

    def refused_twice(self, text='Pressed reply', shown=()):
        """The case from the journal: stale version, one resend by itself, then the source has newer lines."""
        q = self.send(text)
        self.token = {**self.token, 'version': 'synthetic-source-B', 'edit_version': self.token['edit_version'] + 2}
        self.blocked(q, STALE, None, inbox=self.token)
        again = self.queued('send'); self.owner(again)
        if shown: self.newer(*shown, newer=True)
        self.blocked(again)
        self.assertTrue(self.page({'until': "!!document.querySelector('.tm-retry-failed')"})[-1]['until'])
        return q, again

    def text(self):
        return self.page({'eval': 'document.body.innerText'})[-1]['eval']

    def sends(self):
        posts = (json.loads(e['data']['text']) for e in self.non_history_actions() if e['type'] == 'ext.post')
        return [p for p in posts if p['kind'] == 'send']

    def rows(self):
        """The conversation from top to bottom: the bubbles' words, then the owner's replies."""
        return self.page({'eval': "[...document.querySelectorAll('.tm-detail .tm-history .tm-line, .tm-detail .tm-history .tm-mine')].map(x=>x.innerText.replace(/\\s+/g,' '))"})[-1]['eval']

    def test_the_case_newer_lines_are_shown_and_the_next_press_answers_them(self):
        self.setup_question(); self.force_lang('ru')
        q, again = self.refused_twice(shown=('One more detail.', 'And the second one.'))
        self.assertEqual((q.get('seen'), again.get('seen')), ([], []))
        rows = self.rows()
        self.assertEqual([next((i for i, r in enumerate(rows) if w in r), None) for w in ('check the navigation', 'One more detail', 'And the second one', 'Pressed reply')], [0, 1, 2, 3], rows)
        self.assertIn('не отправлено: появились новые сообщения', rows[3])
        self.assertNotIn('A newer message', self.text())
        self.assertEqual(self.text().count('оявились новые сообщения'), 1)
        self.shot('newer-lines-refusal')
        self.page({'mclick': '.tm-retry-failed'}, {'sleep': 400})
        [sent] = self.sends()
        self.assertEqual((sent['text'], sent['seen'], sent['target']), ('Pressed reply', self.shown(15, 148), 'synthetic-target'))

    def second_card(self, minute=60, text='A second question.'):
        self.feed({'kind': 'msg', 'id': 'source-b', 'contact': 'synthetic-account/conversation-a', 'src': 'dm', 'from': 'Review colleague', 'text': text,
                   'link': 'https://teams.microsoft.com/l/message/synthetic-source-b', 'at': self.at(minute), 'reply': True, 'target': 'synthetic-target',
                   'inbox': {'v': 1, 'version': 'synthetic-b', 'edit_version': 0, 'held': False, 'holder': None}})
        self.page({'wait': text})

    def test_lines_of_a_conversation_with_two_cards_are_shown_and_answered(self):
        """A line inside another message's words ("check") is drawn too: what is not on screen would refuse for good."""
        self.setup_question()
        self.edit('Pressed reply'); self.second_card()
        q = self.send('Pressed reply')
        self.assertEqual((q['id'], q['seen']), ('source-a', self.shown(60)))
        self.newer('check', 'A second question.', 'thanks', at=(30, 60, 90), newer=True)
        self.blocked(q)
        self.page({'until': "!!document.querySelector('.tm-retry-failed')"})
        rows = self.rows()
        self.assertEqual([r.split(' ')[0] for r in rows[:4]], ['Please', 'check', 'A', 'thanks'], rows)
        self.assertEqual(sum('A second question' in r for r in rows), 1, rows)
        self.page({'mclick': '.tm-retry-failed'}, {'sleep': 400})
        [sent] = self.sends()
        self.assertEqual((sent['text'], sent['seen']), ('Pressed reply', self.shown(30, 60, 90)))

    def talk(self):
        self.setup_question()
        self.page({'viewport': {'width': 390, 'height': 844}})
        self.newer(*(f'Earlier talk {n}. ' + 'Some more words. ' * 8 for n in range(14)), at=range(1, 15))
        self.page({'wait': 'Earlier talk 13'})

    def test_a_line_below_the_visible_edge_is_not_seen(self):
        self.talk()
        self.edit('Pressed reply')
        self.page({'eval': "document.querySelector('.tm-history').scrollTop=0;true"}, {'sleep': 200})
        self.second_card(text='Do not do it any more.')
        q = self.send('Pressed reply')
        self.assertEqual(q['seen'], self.shown(*range(1, 15)))
        self.newer('Do not do it any more.', at=(60,), newer=True); self.blocked(q)
        self.page({'until': "!!document.querySelector('.tm-retry-failed')"}, {'sleep': 300}, {'mclick': '.tm-shared-compose button[type=submit]'}, {'sleep': 600})
        [sent] = self.sends()
        self.assertEqual((sent['text'], sent['seen']), ('Pressed reply', self.shown(*range(1, 15), 60)))

    def test_a_new_message_at_the_bottom_comes_into_view(self):
        self.talk()
        self.edit('Pressed reply')
        self.page({'eval': "(()=>{const h=document.querySelector('.tm-history');h.scrollTop=h.scrollHeight;return true})()"}, {'sleep': 200})
        self.second_card(text='Do not do it any more.')
        gap = self.page({'eval': "document.querySelector('.tm-history').getBoundingClientRect().bottom-[...document.querySelectorAll('.tm-history .tm-line')].at(-1).getBoundingClientRect().bottom"})[-1]['eval']
        self.assertGreaterEqual(gap, -2)
        self.assertEqual(self.send('Pressed reply')['seen'], self.shown(*range(1, 15), 60))

    def test_longer_words_of_the_owner_are_not_taken_for_the_delivered_reply(self):
        self.setup_question()
        q = self.send('Yes'); self.edit('One more thought'); self.page({'sleep': 200}); self.token = {**self.token, 'edit_version': self.token['edit_version'] + 1}
        self.feed({'kind': 'sent', 'id': q['id'], 'rid': q['rid'], 'target': q['target'], 'submitted_inbox': q['inbox'], 'inbox': self.token, 'receipt': {'id': 'o1'}})
        self.assertTrue(self.page({'until': "!!document.querySelector('.tm-mine-ok')"})[-1]['until'])
        rows = [{'at': self.at(m), 'from': 'Owner', 'me': True, 'text': t, 'id': f'o{m}'}
                for m, t in ((170, 'Yes \U0001f916 _Hub, proofread by the owner_'), (175, 'Yes, but after the payment.'))]
        self.feed({'kind': 'thread', 'id': 'source-a', 'part': 0, 'of': 1, 'items': rows, 'more': False, 'newer': True})
        self.page({'wait': 'after the payment'})
        rows = self.rows()
        self.assertEqual(sum('Yes' in r for r in rows), 2, rows)

    def test_the_same_words_from_the_phone_do_not_refuse_for_good(self):
        """The delivered "Yes" stands for them on screen, so the page draws no second one and counts it as seen."""
        self.setup_question()
        q = self.send('Yes'); self.edit('One more thought'); self.page({'sleep': 200}); self.token = {**self.token, 'edit_version': self.token['edit_version'] + 1}
        self.feed({'kind': 'sent', 'id': q['id'], 'rid': q['rid'], 'target': q['target'], 'submitted_inbox': q['inbox'], 'inbox': self.token, 'receipt': {'id': 'o1'}})
        self.page({'until': "!!document.querySelector('.tm-mine-ok')"})
        self.feed({'kind': 'thread', 'id': 'source-a', 'part': 0, 'of': 1, 'more': False, 'newer': True,
                   'items': [{'at': self.at(175), 'from': 'Owner', 'me': True, 'text': 'Yes', 'id': 'o2'}]})
        self.page({'sleep': 500})
        self.assertEqual(self.send('One more thought')['seen'], self.shown(175))

    def test_the_first_new_line_comes_into_view(self):
        self.talk()
        self.page({'eval': "(()=>{const h=document.querySelector('.tm-history');h.scrollTop=h.scrollHeight;return true})()"}, {'sleep': 200},
                  {'eval': "document.querySelector('.tm-history').scrollTop=0;true"})
        q = self.send('Pressed reply'); self.assertEqual(q['seen'], self.shown(*range(1, 15)))
        self.newer(*(f'Unseen {n}. ' + 'Some more words. ' * 8 for n in range(8)), at=range(20, 28), newer=True)
        self.blocked(q)
        self.page({'until': "!!document.querySelector('.tm-retry-failed')"}, {'sleep': 300})
        got = self.page({'eval': "(()=>{const h=document.querySelector('.tm-history').getBoundingClientRect(),r=[...document.querySelectorAll('.tm-history .tm-line')].find(x=>x.innerText.includes('Unseen 0')).getBoundingClientRect();return [r.top-h.top,h.height]})()"})[-1]['eval']
        self.assertTrue(-2 <= got[0] < got[1] / 2, got)

    def test_the_send_button_of_the_field_answers_the_shown_lines_too(self):
        self.setup_question()
        self.refused_twice(shown=('One more detail.', 'And the second one.'))
        self.page({'until': "document.querySelector('.tm-shared-compose textarea').value.includes('Pressed reply')"},
                  {'mclick': '.tm-shared-compose button[type=submit]'}, {'sleep': 600})
        [sent] = self.sends()
        self.assertEqual((sent['text'], sent['seen']), ('Pressed reply', self.shown(15, 148)))

    def test_a_refusal_of_a_reply_sent_from_another_client_is_retried(self):
        self.setup_question(); self.force_lang('ru')
        self.newer('One more detail.', 'And the second one.', newer=True)
        q = {'kind': 'send', 'id': 'source-a', 'rid': 'native-1', 'text': 'From the app', 'inbox': self.token, 'editor': 'mac-1'}
        self.owner(q)
        self.feed({'kind': 'send_blocked', 'id': q['id'], 'rid': q['rid'], 'error': NEWER, 'reason': 'newer_messages'})
        self.page({'until': "!!document.querySelector('.tm-retry-failed')"}, {'mclick': '.tm-retry-failed'}, {'sleep': 700})
        self.assertNotIn('Reopen', self.text())
        [sent] = self.sends()
        self.assertEqual((sent['text'], sent['seen']), ('From the app', self.shown(15, 148)))

    def test_many_lines_on_screen_take_no_room_from_the_reply(self):
        self.setup_question()
        minutes = tuple(range(1, 121))
        self.newer(*(f'Line {n}.' for n in minutes), at=minutes)
        self.page({'wait': 'Line 120.'})
        long = ('A long answer. ' * 100).strip()
        q = self.send(long)
        self.assertEqual((q['text'], q['seen']), (long, self.shown(*minutes)))

    def test_the_refused_reply_is_readable(self):
        self.setup_question()
        self.refused_twice(shown=('One more detail.',))
        self.assertEqual(self.page({'eval': "getComputedStyle(document.querySelector('.tm-mine-fail > .tm-draft-text')).color"})[-1]['eval'], 'rgb(255, 255, 255)')

    def test_a_collector_without_the_field_gets_no_boundary(self):
        self.setup_question(seen=False)
        self.assertNotIn('seen', self.send('Plain reply'))

    def prompt(self, text, submit=True):
        self.page({'eval': "(()=>{const t=document.querySelector('.tm-whole-prompt textarea');t.value=" + json.dumps(text) + ";t.dispatchEvent(new Event('input',{bubbles:true}));"
                   + ("t.closest('form').requestSubmit();" if submit else '') + "return true})()"})

    def field(self):
        return self.page({'eval': "document.querySelector('.tm-whole-prompt textarea').value"})[-1]['eval']

    def open_prompt(self):
        self.seed_inbox(); self.queued('draft_control'); self.force_lang('ru')
        self.page({'eval': "document.querySelector('.tm-close-conversation').click();true"}, {'mclick': '.tm-options summary'})

    def test_an_accepted_instruction_leaves_the_field_and_is_taken_once(self):
        self.open_prompt()
        self.prompt('Review every conversation.')
        q = self.queued('manage')
        self.page({'wait': 'Принято'})
        self.assertEqual(self.field(), '')
        self.prompt('Review every conversation.'); self.page({'sleep': 300})
        again = [json.loads(e['data']['text']) for e in self.non_history_actions() if e['type'] == 'ext.post']
        self.assertEqual([p for p in again if p['kind'] == 'manage'], [])
        self.assertEqual(self.field(), '')
        self.feed({'kind': 'manage_asked', 'rid': q['rid'], 'coverage': {}})
        self.page({'wait': 'Принято, передано на разбор.'})
        self.shot('instruction-accepted')

    def test_a_refused_instruction_comes_back_to_the_field(self):
        self.open_prompt()
        self.prompt('Review every conversation.')
        q = self.queued('manage'); self.page({'wait': 'Принято'})
        self.feed({'kind': 'manage_failed', 'rid': q['rid'], 'error': 'The instruction was refused.'})
        self.page({'wait': 'поручение не принято'.capitalize()})
        self.assertEqual(self.field(), 'Review every conversation.')


def load_tests(loader, tests, pattern):
    own = [n for n in vars(NewerReply) if n.startswith('test_')]
    return unittest.TestSuite(NewerReply(n) for n in own)


if __name__ == '__main__':
    unittest.main()
