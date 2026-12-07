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
                       origin='wearer', text='Make a clock', tool_name='badge_program'):
        events, metrics, prompts = [], [], []
        sess = SimpleNamespace(history=[], caps={'script'}, state={}, script_hash='', _play_until=0)

        async def send(kind, **data):
            events.append((kind, data))

        async def phase(value):
            events.append(('phase', value))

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
            rounds += 1
            if rounds == 1:
                if preamble:
                    on_text(preamble)
                return preamble, [call]
            if repeat and rounds == 2:
                return '', [dict(call, id='retry')]
            answer = 'It failed.' if fail else 'Done.'
            on_text(answer)
            return answer, []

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
             patch.object(turn.grants, 'confirm', return_value=None), \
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

    async def test_silent_tool_ack_audio_finishes_before_generation(self):
        events, metrics, prompts, sess = await self.run_case()
        audio = next(i for i, e in enumerate(events) if e[0] == 'audio')
        end = next(i for i, e in enumerate(events) if e[0] == P.AUDIO_END)
        tool = events.index(('tool', None))
        self.assertLess(audio, end)
        self.assertLess(end, tool)
        self.assertEqual(events[tool - 1], ('phase', 'thinking'))
        self.assertEqual(metrics['reply'], "I'll work on that.Done.")
        self.assertIn('program_ack_ms', metrics)
        self.assertTrue(any(m.get('content') == "I'll work on that." for m in prompts[1]))
        self.assertTrue(any(m.get('content') == "I'll work on that." for m in sess.history))

    async def test_model_ack_is_spoken_once_before_generation(self):
        events, metrics, _, _ = await self.run_case(preamble="I'll make a clock.")
        self.assertEqual(metrics['reply'], "I'll make a clock.Done.")
        self.assertLess(events.index(('audio', b"I'll make a clock.")), events.index(('tool', None)))

    async def test_silent_question_is_announced_before_popup_and_saved_in_history(self):
        events, metrics, prompts, sess = await self.run_case(tool_name='badge_ask')
        ack = 'Please choose on your badge.'
        audio = events.index(('audio', ack.encode()))
        self.assertLess(audio, next(i for i, e in enumerate(events) if e[0] == P.AUDIO_END))
        self.assertLess(audio, events.index(('tool', None)))
        self.assertIn('question_ack_ms', metrics)
        self.assertTrue(any(m.get('content') == ack for m in prompts[1]))
        self.assertTrue(any(m.get('content') == ack for m in sess.history))

    async def test_model_question_is_not_announced_twice(self):
        events, metrics, _, _ = await self.run_case(tool_name='badge_ask', preamble='Which color would you like?')
        self.assertEqual(metrics['reply'], 'Which color would you like?Done.')
        self.assertLess(events.index(('audio', b'Which color would you like?')), events.index(('tool', None)))

    async def test_new_question_round_is_not_silenced_by_previous_speech(self):
        events, metrics, _, _ = await self.run_case(tool_name='badge_ask', repeat=True, preamble='Which color?')
        self.assertEqual(metrics['reply'], 'Which color?Please choose on your badge.Done.')
        tools = [i for i, e in enumerate(events) if e == ('tool', None)]
        fallback = events.index(('audio', b'Please choose on your badge.'))
        self.assertLess(tools[0], fallback)
        self.assertLess(fallback, tools[1])

    async def test_chinese_question_ack(self):
        _, metrics, _, _ = await self.run_case(tool_name='badge_ask', text='做个时钟')
        self.assertEqual(metrics['reply'], '请看一下屏幕，选一下。Done.')

    async def test_question_tts_failure_and_interruption_do_not_silently_open_popup(self):
        with self.assertLogs('jarvis.turn', level='ERROR'):
            events, metrics, _, _ = await self.run_case(tool_name='badge_ask', tts_error=True)
        self.assertEqual(metrics['error'], 'TTS unavailable')
        self.assertNotIn(('tool', None), events)
        _, metrics, _, sess = await self.run_case(tool_name='badge_ask', cancel=True)
        self.assertTrue(metrics['cancelled'])
        self.assertNotIn('Done.', str(sess.history))

    async def test_repeated_failure_does_not_repeat_ack_or_claim_success(self):
        events, metrics, _, _ = await self.run_case(fail=True, repeat=True)
        self.assertEqual(metrics['reply'], "I'll work on that.It failed.")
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

    async def test_chinese_silent_tool_ack(self):
        _, metrics, _, _ = await self.run_case(text='做个时钟')
        self.assertEqual(metrics['reply'], '好，我来试试。Done.')

    async def test_tts_failure_does_not_deadlock_or_start_generation(self):
        with self.assertLogs('jarvis.turn', level='ERROR'):
            events, metrics, _, _ = await self.run_case(tts_error=True)
        self.assertEqual(metrics['error'], 'TTS unavailable')
        self.assertNotIn(('tool', None), events)

    async def test_interruption_after_a_popup_preserves_its_answer(self):
        choice = {"question": "Which unit?", "picked": ["Kelvin"]}
        _, metrics, _, sess = await self.run_case(tool_name="badge_ask", answers=[choice], repeat=True, cancel=True)
        self.assertTrue(metrics["cancelled"])
        self.assertIn("Kelvin", str(sess.history))
        self.assertFalse(any("tool_calls" in m for m in sess.history))

    async def test_interruption_flushes_audio_without_success_reply(self):
        _, metrics, _, sess = await self.run_case(cancel=True)
        self.assertTrue(metrics['cancelled'])
        self.assertEqual(metrics['reply'], "I'll work on that.")
        self.assertNotIn('Done.', str(sess.history))


if __name__ == '__main__':
    unittest.main()
