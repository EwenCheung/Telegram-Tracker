"""Run: python -m unittest"""
import unittest
from datetime import datetime, timedelta, timezone

import json

from modules.chat_analysis import analysis, parse_export, sources, summary_text
from modules.chat_analysis.analysis import Msg

T0 = datetime(2026, 3, 2, 9, 0, tzinfo=timezone(timedelta(hours=8)))  # a Monday, SGT


def msg(i, minutes, sender, text='hi', kind='text', reply_to=None):
    return Msg(i, T0 + timedelta(minutes=minutes), sender, sender.title(), kind, text, reply_to)


class PrivateChatTest(unittest.TestCase):

    def setUp(self):
        day = 24 * 60
        self.r = analysis.analyse([
            msg(1, 0, 'a', 'morning!'), msg(2, 5, 'b', 'morning'),          # b replies after 5 min
            msg(3, 45, 'b', 'you there?'),                                # b follows up after 40 min, no reply
            msg(4, 2 * day, 'b', 'hello again'), msg(5, 2 * day + 1, 'a', 'hey', 'sticker'),  # b breaks 2-day silence
        ], private=True)

    def test_conversations_and_relationship(self):
        o, m = self.r['overview'], {x['id']: x for x in self.r['members']}
        self.assertEqual(o['messages'], 5)
        self.assertEqual(o['conversations'], 2)
        self.assertEqual((m['a']['started'], m['b']['started']), (1, 1))
        self.assertEqual((m['a']['ended'], m['b']['ended']), (1, 1))
        self.assertEqual(m['b']['ice_breaks'], 1)
        self.assertEqual(m['b']['follow_ups'], 1)
        self.assertEqual(m['b']['reply_median'], 300)
        self.assertEqual(m['a']['reply_median'], 60)
        self.assertEqual(m['a']['stickers'], 1)
        self.assertEqual(o['span_days'], 3)
        self.assertEqual(o['active_days'], 2)
        self.assertEqual(self.r['monthly'][0]['by'], {'a': 2, 'b': 3})

    def test_bot_summary(self):
        text = summary_text({**self.r, 'title': 'Alice', 'capped': False, 'ai_summary': None, 'ai_error': None})
        self.assertIn('5 messages over 3 days', text)
        self.assertIn('Replies faster: A', text)


class GroupChatTest(unittest.TestCase):

    def test_rankings_repeats_and_replies(self):
        r = analysis.analyse([
            msg(1, 0, 'a', 'lunch?'), msg(2, 1, 'b', 'ok', reply_to=1), msg(3, 2, 'c', 'ok'), msg(4, 3, 'd', 'ok'),
            msg(5, 4, 'a', '吃饭了吗 吃饭'), msg(6, 60 * 15, 'c', 'night', reply_to=1),  # 00:00 next day
        ], private=False)
        self.assertEqual(r['repeats'][0]['text'], 'ok')
        self.assertEqual(r['repeats'][0]['people'], 3)
        self.assertEqual(r['interactions'][0], ['B', 'A', 1])
        self.assertEqual(len(r['interactions']), 2)
        self.assertNotIn('by', r['monthly'][0])
        self.assertIn('吃饭', dict(r['words']))
        self.assertEqual({x['id']: x['night'] for x in r['members']}['c'], 1)

    def test_streak_and_empty(self):
        d = datetime(2026, 1, 1).date()
        self.assertEqual(analysis.streak({d, d + timedelta(1), d + timedelta(2), d + timedelta(5)}), 3)
        with self.assertRaises(ValueError):
            analysis.analyse([], private=False)


class ExportTest(unittest.TestCase):

    def test_telegram_desktop_json(self):
        title, private, chat_id, msgs = sources.from_export({
            'name': 'Alice', 'type': 'personal_chat', 'id': 42, 'messages': [
                {'id': 1, 'type': 'message', 'date': '2026-03-02T09:00:00', 'date_unixtime': '1772413200',
                 'from': 'Alice', 'from_id': 'user1', 'text': ['see ', {'type': 'link', 'text': 'this'}]},
                {'id': 2, 'type': 'service', 'date': '2026-03-02T09:01:00', 'action': 'pin_message'},
                {'id': 3, 'type': 'message', 'date': '2026-03-02T09:02:00', 'from': 'Bob', 'from_id': 'user2',
                 'text': '', 'media_type': 'sticker', 'reply_to_message_id': 1},
            ]})
        self.assertEqual((title, private, chat_id, len(msgs)), ('Alice', True, 42, 2))
        self.assertEqual(msgs[0].text, 'see this')
        self.assertEqual(msgs[0].time, datetime(2026, 3, 2, 1, 0, tzinfo=timezone.utc))
        self.assertEqual((msgs[1].kind, msgs[1].reply_to, msgs[1].sender), ('sticker', 1, 'user2'))

    def test_rejects_full_account_export(self):
        with self.assertRaises(ValueError):
            sources.from_export({'chats': {'list': []}})

    def test_parse_export_bytes(self):
        raw = json.dumps({'name': 'G', 'type': 'private_group', 'id': 9, 'messages': [
            {'id': 1, 'type': 'message', 'date': '2026-03-02T09:00:00', 'from': 'A', 'from_id': 'user1', 'text': 'hi'}]})
        key, title, private, msgs, capped = parse_export(raw.encode())
        self.assertEqual((key, title, private, len(msgs), capped), ('file:9', 'G', False, 1, False))
        for bad in (b'not json', b'{"messages": []}', '{"messages": "x"}'.encode()):
            with self.assertRaises(ValueError):
                parse_export(bad)


if __name__ == '__main__':
    unittest.main()
