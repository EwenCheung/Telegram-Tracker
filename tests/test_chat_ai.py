"""Run: python -m unittest"""
import unittest
from datetime import datetime, timedelta, timezone

from modules.chat_analysis import ai, analysis, guess_me, sources
from modules.chat_analysis.analysis import Msg

T0 = datetime(2026, 3, 2, 9, 0, tzinfo=timezone(timedelta(hours=8)))


def chat():
    lines = [('ewen', 'happy birthday alice!'), ('alice', 'thank you 🥹'), ('ewen', 'dinner sat?'),
             ('alice', 'ok can'), ('ewen', '生日快乐 again'), ('alice', 'haha')]
    return [Msg(i, T0 + timedelta(days=i), s, s.title(), 'text', t, None) for i, (s, t) in enumerate(lines)]


class ToolsTest(unittest.TestCase):

    def setUp(self):
        self.tools = ai.ChatTools(chat(), 'ewen')

    def test_search(self):
        text, label = self.tools.search_messages(['BIRTHDAY', '生日'])
        self.assertIn('2 matching', text)
        self.assertIn('[#0]', text)
        self.assertIn('(me)', text)
        self.assertEqual(label, 'Searched “BIRTHDAY, 生日” · 2 found')
        text, _ = self.tools.search_messages(['birthday', '生日'], sender='me', start_date='2026-03-05')
        self.assertIn('1 matching', text)
        self.assertIn('生日快乐', text)

    def test_period_and_context(self):
        text, label = self.tools.get_messages('2026-03-03', '2026-03-04')
        self.assertIn('2 messages', text)
        self.assertIn('thank you', text)
        self.assertNotIn('happy birthday', text)
        text, _ = self.tools.get_context([0, 5], size=1)
        self.assertEqual(text.count('[#'), 4)
        self.assertIn('…', text)  # gap between the two stretches

    def test_bad_tool_calls_dont_crash(self):
        self.assertIn('Tool error', self.tools.run('nope', '{}')[0])
        self.assertIn('Tool error', self.tools.run('get_messages', '{"start_date": "yesterday"}')[0])
        self.assertIn('Tool error', self.tools.run('search_messages', 'not json')[0])


class InsightHelpersTest(unittest.TestCase):

    def test_parse_json(self):
        self.assertEqual(ai.parse_json('<think>hmm {x}</think>```json\n{"headline": "h"}\n```')['headline'], 'h')
        for bad in ('no json here', '{"headline": ""}', '{broken'):
            with self.assertRaises(ValueError):
                ai.parse_json(bad)

    def test_sample_transcript_fits_budget(self):
        msgs = [Msg(i, T0 + timedelta(minutes=i), 'a', 'A', 'text', f'message number {i} ' + 'x' * 40, None)
                for i in range(5000)]
        text = ai.sample_transcript(msgs, None, 20_000)
        self.assertLess(len(text), 21_000)
        self.assertIn('[#4999]', text)      # most recent kept
        self.assertIn('[#0]', text)         # earliest stretch included
        self.assertIn('most recent messages', text)
        short = ai.sample_transcript(chat(), 'ewen', 20_000)
        self.assertEqual(short.count('\n'), 5)

    def test_prompt_and_stats(self):
        r = analysis.analyse(chat(), True)
        r.update(title='Alice', me='ewen')
        prompt = ai.insight_prompt(r, 'ewen', 'zh')
        self.assertIn('The chat owner is Ewen', prompt)
        self.assertIn('简体中文', prompt)
        self.assertIn('"from": "Ewen", "to": "<other person>"', prompt)
        self.assertIn('Ewen (me): 3 messages', ai.stats_brief(r, 'ewen'))


class StorageTest(unittest.TestCase):

    def test_pack_roundtrip(self):
        msgs = chat()
        back = sources.unpack(sources.pack(msgs))
        self.assertEqual([(m.id, m.time, m.sender, m.text) for m in back], [(m.id, m.time, m.sender, m.text) for m in msgs])

    def test_guess_me_for_imports(self):
        r = analysis.analyse(chat(), True)
        r['title'] = 'Alice'  # a personal-chat export is named after the other person
        self.assertEqual(guess_me(r), 'ewen')
        r['title'] = 'Someone else'
        self.assertIsNone(guess_me(r))



class PersonAnalysisTest(unittest.TestCase):

    def setUp(self):
        self.report = analysis.analyse(chat(), True)
        self.report['title'] = 'Alice'

    def test_notes_about_the_group_stay_small(self):
        r = {'members': []}
        for i in range(12):
            ai.add_note(r, f'p{i}', f'note {i} ' + 'x' * 500)
        self.assertEqual(len(r['group_notes']), ai.MAX_NOTES)  # newest kept
        self.assertEqual(r['group_notes'][-1]['id'], 'p11')
        self.assertTrue(all(len(n['note']) <= ai.NOTE_CHARS for n in r['group_notes']))
        ai.add_note(r, 'p11', 'changed my mind')  # same person: replaced, not added
        self.assertEqual([n['note'] for n in r['group_notes'] if n['id'] == 'p11'], ['changed my mind'])
        ai.add_note(r, 'p10', '')  # nothing new about the group: their old note goes
        self.assertNotIn('p10', [n['id'] for n in r['group_notes']])
        r['people_insights'] = {f'p{i}': {'headline': 'h' * 900, 'role': 'r'} for i in range(20)}
        self.assertLess(len(ai.group_context(r)), 4000)  # capped however many people were analysed

    def test_person_transcript_follows_that_person(self):
        msgs = chat() + [Msg(6, T0 + timedelta(days=7), 'bob', 'Bob', 'text', 'unrelated', None)] * 5
        text = ai.sample_transcript(msgs, 'ewen', 10_000, focus='alice')
        self.assertIn('Alice: haha', text)
        self.assertIn('Ewen (me): dinner sat?', text)  # what she replied to
        self.assertEqual(text.count('unrelated'), 1)  # only the reply right after her, not the rest of the chat

    def test_person_prompt(self):
        other = ai.person_prompt(self.report, 'ewen', 'alice', 'en')
        self.assertIn('Analyse ONE person in depth: Alice', other)
        self.assertIn('"interest"', other)
        self.assertIn('advice for Ewen on dealing with Alice', other)
        mine = ai.person_prompt(self.report, 'ewen', 'ewen', 'zh')
        self.assertIn('honest mirror', mine)
        self.assertIn('"blind_spots"', mine)
        self.assertNotIn('"interest"', mine)
        self.assertIn('简体中文', mine)


if __name__ == '__main__':
    unittest.main()
