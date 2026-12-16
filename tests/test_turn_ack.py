"""Speech must reach the badge before a slow app tool, not after its retries."""
import asyncio
import copy
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from jarvis import config, protocol as P, turn


class TurnAcknowledgement(unittest.IsolatedAsyncioTestCase):
    async def test_synthesis_runs_ahead_of_paced_audio_but_delivery_stays_ordered(self):
        queue = asyncio.Queue()
        for sentence in ('First.', 'Second.'):
            queue.put_nowait(sentence)
        second_started = asyncio.Event()
        release_audio = asyncio.Event()
        played, delivered = [], []

        async def synth(sentence):
            if sentence == 'Second.':
                second_started.set()
            yield sentence.encode()

        async def audio(chunk):
            await release_audio.wait()
            played.append(chunk)

        sess = SimpleNamespace(send=AsyncMock(), set_phase=AsyncMock(), send_audio=audio)
        speaker = asyncio.create_task(turn._speak(queue, SimpleNamespace(synth=synth), sess,
                                                 delivered, lambda _: None))
        try:
            await asyncio.wait_for(second_started.wait(), 1)
            self.assertEqual(delivered, ['First.'])
            self.assertFalse(played)
            release_audio.set()
            await asyncio.wait_for(queue.join(), 1)
            self.assertEqual(played, [b'First.', b'Second.'])
            self.assertEqual(delivered, ['First.', 'Second.'])
            queue.put_nowait(None)
            await asyncio.wait_for(speaker, 1)
            await asyncio.wait_for(queue.join(), 1)
            self.assertEqual(sess.send.await_args.args, (P.AUDIO_END,))
        finally:
            speaker.cancel()
            await asyncio.gather(speaker, return_exceptions=True)

    async def test_cancellation_stops_in_flight_synthesis_and_paced_audio(self):
        queue = asyncio.Queue()
        queue.put_nowait('First.')
        queue.put_nowait('Second.')
        sending, synthesizing, stopped = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def synth(sentence):
            if sentence == 'Second.':
                synthesizing.set()
                try:
                    await asyncio.Future()
                finally:
                    stopped.set()
            yield sentence.encode()

        async def audio(chunk):
            sending.set()
            await asyncio.Future()

        sess = SimpleNamespace(send=AsyncMock(), send_audio=audio, set_phase=AsyncMock())
        speaker = asyncio.create_task(turn._speak(queue, SimpleNamespace(synth=synth), sess,
                                                 [], lambda _: None))
        try:
            await asyncio.wait_for(asyncio.gather(sending.wait(), synthesizing.wait()), 1)
        finally:
            speaker.cancel()
            await asyncio.gather(speaker, return_exceptions=True)
        self.assertTrue(stopped.is_set())
        sess.send.assert_awaited_once_with(P.REPLY, text='First.')

    async def run_case(self, *, preamble='', request='a clock', reset=False,
                       fail=False, repeat=False, tts_error=False, cancel=False, answers=None,
                       origin='wearer', text='Make a clock', tool_name='badge_program', llm_error=False,
                       answer=None):
        events, metrics, prompts = [], [], []
        sess = SimpleNamespace(history=[], caps={'script'}, state={}, script_hash='', _play_until=0)

        async def send(kind, **data):
            events.append((kind, data))

        async def phase(value, listen=False):
            events.append(('phase', value, 'listen') if listen else ('phase', value))

        async def audio(chunk):
            events.append(('audio', chunk))

        sess.send, sess.set_phase, sess.send_audio = send, phase, audio
        sess.audio_left = lambda: 0
        sess.flush_audio = AsyncMock()
        call = {'id': 'p', 'name': tool_name,
                'arguments': json.dumps({'request': request, 'reset': reset})}
        rounds = 0

        async def stream(messages, schemas, on_text, stats):
            nonlocal rounds
            prompts.append(copy.deepcopy(messages))
            if llm_error:
                raise RuntimeError('model unavailable')
            rounds += 1
            if rounds == 1:
                if preamble:
                    on_text(preamble)
                return preamble, [call]
            if repeat and rounds == 2:
                return '', [dict(call, id='retry')]
            said = answer or ('It failed.' if fail else 'Done.')
            on_text(said)
            return said, []

        async def synth(sentence):
            events.append(('synth', sentence))
            await asyncio.sleep(0)
            if tts_error:
                raise RuntimeError('TTS unavailable')
            yield sentence.encode()

        async def execute(*args):
            events.append(('tool', None))
            if answers and events.count(('tool', None)) == 1:
                return {"ok": True, "answers": answers}
            if cancel:
                raise asyncio.CancelledError
            await asyncio.sleep(0)
            return {'ok': not fail}

        ctx = {'cfg': copy.deepcopy(config.DEFAULTS), 'asr': None,
               'llm': SimpleNamespace(stream=stream), 'tts': SimpleNamespace(synth=synth),
               'log_turn': lambda s, m: metrics.append(m)}
        with patch.object(turn, 'live_status', return_value='status'), \
             patch.object(turn.grants, 'turn_started', return_value=None), \
             patch.object(turn.scripts, 'command_schemas', return_value=[]), \
             patch.object(turn.tools, 'execute', side_effect=execute):
            task = turn.run_turn(sess, ctx, text=text, origin=origin)
            if cancel:
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(task, 1)
                sess.flush_audio.assert_awaited_once()
            else:
                await asyncio.wait_for(task, 1)
        await asyncio.sleep(0)
        return events, metrics[-1], prompts, sess

    def test_large_tool_result_preserves_the_user_topic(self):
        history = [{"role": "user", "content": "Chinese chess"},
                   {"role": "assistant", "content": "", "tool_calls": []},
                   {"role": "tool", "content": "x" * 8000}, {"role": "assistant", "content": "Done"}]
        self.assertEqual(turn._trim(history, tokens=128), history[:1])

    async def test_a_silent_program_call_says_nothing_canned_and_shows_thinking_first(self):
        # Jarvis's words are the model's: no "I'll work on that." of its own (the badge captions the work).
        events, metrics, prompts, sess = await self.run_case()
        tool = events.index(('tool', None))
        self.assertEqual(events[tool - 1], ('phase', 'thinking'))
        self.assertEqual(metrics['reply'], 'Done.')
        self.assertLess(tool, next(i for i, e in enumerate(events) if e[0] == 'audio'))
        self.assertFalse(any("I'll work on that" in str(m.get('content')) for m in sess.history))

    async def test_model_ack_is_spoken_once_before_generation(self):
        events, metrics, _, _ = await self.run_case(preamble="I'll make a clock.")
        self.assertEqual(metrics['reply'], "I'll make a clock.Done.")
        self.assertLess(events.index(('audio', b"I'll make a clock.")), events.index(('tool', None)))

    async def test_a_reply_tagged_listen_leaves_the_badge_listening_and_the_tag_unspoken(self):
        events, metrics, _, sess = await self.run_case(tool_name='badge_show', answer='Which city? [listen]')
        self.assertEqual([e for e in events if e[0] == 'phase'][-1], ('phase', 'idle', 'listen'))
        self.assertTrue(metrics['listen'])
        self.assertEqual(metrics['reply'], 'Which city?')
        self.assertFalse(any('listen' in str(e[1]) for e in events if e[0] in ('synth', P.REPLY)))
        self.assertIn('[listen]', sess.history[-1]['content'])     # (the model sees what it wrote)

    async def test_a_mood_tag_reaches_the_face_before_the_words_and_is_never_spoken(self):
        events, metrics, _, _ = await self.run_case(tool_name='badge_show', answer='[Happy] Great news! You did it.')
        mood = events.index((P.SHELL_MSG, {'data': {'mood': 'happy'}}))
        first = next(i for i, e in enumerate(events) if e[0] == P.REPLY)
        self.assertLess(mood, first)
        self.assertEqual(metrics['mood'], 'happy')
        self.assertEqual(metrics['reply'], 'Great news!You did it.')
        self.assertFalse(any('appy]' in str(e[1]) for e in events if e[0] in ('synth', P.REPLY)))

    async def test_only_a_tagged_reply_and_never_a_programs_turn_leaves_it_listening(self):
        for kw in ({'answer': 'It is 3 pm.'}, {'answer': 'Which city? [listen]', 'origin': 'program'}):
            with self.subTest(**kw):
                events, metrics, _, _ = await self.run_case(tool_name='badge_show', **kw)
                self.assertEqual([e for e in events if e[0] == 'phase'][-1], ('phase', 'idle'))
                self.assertFalse(metrics['listen'])

    async def test_a_silent_question_opens_its_popup_without_a_canned_line(self):
        events, metrics, _, _ = await self.run_case(tool_name='badge_ask')
        self.assertIn(('tool', None), events)
        self.assertEqual(metrics['reply'], 'Done.')
        self.assertNotIn(('audio', b'Please choose on your badge.'), events)

    async def test_model_question_is_not_announced_twice(self):
        events, metrics, _, _ = await self.run_case(tool_name='badge_ask', preamble='Which color would you like?')
        self.assertEqual(metrics['reply'], 'Which color would you like?Done.')
        self.assertLess(events.index(('audio', b'Which color would you like?')), events.index(('tool', None)))

    async def test_an_interrupted_question_claims_nothing(self):
        _, metrics, _, sess = await self.run_case(tool_name='badge_ask', cancel=True)
        self.assertTrue(metrics['cancelled'])
        self.assertNotIn('Done.', str(sess.history))

    async def test_repeated_failure_is_not_retried_or_called_success(self):
        events, metrics, _, _ = await self.run_case(fail=True, repeat=True)
        self.assertEqual(metrics['reply'], 'It failed.')
        self.assertEqual(events.count(('tool', None)), 1)
        self.assertEqual(len(metrics['tools']), 2)

    async def test_resets_and_other_tools_do_not_get_generation_ack(self):
        for kwargs in ({'reset': True},
                       {'tool_name': 'badge_show'}, {'request': ''}, {'origin': 'standing'}):
            with self.subTest(kwargs=kwargs):
                events, metrics, _, _ = await self.run_case(**kwargs)
                self.assertEqual(metrics['reply'], 'Done.')
                self.assertNotIn('program_ack_ms', metrics)
                self.assertLess(events.index(('tool', None)), next(i for i, e in enumerate(events) if e[0] == 'audio'))

    async def test_tts_failure_does_not_deadlock(self):
        with self.assertLogs('jarvis.turn', level='ERROR'):
            _, metrics, _, _ = await self.run_case(tts_error=True)
        self.assertEqual(metrics['error'], 'TTS unavailable')

    async def test_a_failed_turn_says_so_in_the_wearers_language(self):
        for text, said in (('做一个时钟', '抱歉，我这边出了点问题。'), ('Make a clock', 'Sorry, something went wrong on my end.')):
            with self.subTest(text=text), self.assertLogs('jarvis.turn', level='ERROR'):
                events, metrics, _, _ = await self.run_case(text=text, llm_error=True)
                self.assertEqual(metrics['error'], 'model unavailable')
                self.assertIn(('synth', said), events)
                self.assertEqual(metrics['status'], 'status')             # (kept for a draft check case)

    async def test_interruption_after_a_popup_preserves_its_answer(self):
        choice = {"question": "Which unit?", "picked": ["Kelvin"]}
        _, metrics, _, sess = await self.run_case(tool_name="badge_ask", answers=[choice], repeat=True, cancel=True)
        self.assertTrue(metrics["cancelled"])
        self.assertIn("Kelvin", str(sess.history))
        self.assertFalse(any("tool_calls" in m for m in sess.history))

    async def test_interruption_flushes_audio_without_success_reply(self):
        _, metrics, _, sess = await self.run_case(cancel=True)
        self.assertTrue(metrics['cancelled'])
        self.assertEqual(metrics['reply'], '')
        self.assertNotIn('Done.', str(sess.history))

if __name__ == '__main__':
    unittest.main()
