"""A generation turn waits for the on-badge choice and carries it to the next model round."""
import asyncio
import copy
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from jarvis import config, protocol as P, scripts, turn


class Clarification(unittest.IsolatedAsyncioTestCase):
    async def run_case(self, cancel=False):
        shown = asyncio.Event()
        generated, results, events, metrics = [], [], [], []
        sess = SimpleNamespace(history=[], caps={'script'}, state={}, script_hash='',
                               files={'shell': 'test'}, widget=None, asking=None, _play_until=0)

        async def send(kind, **data):
            events.append((kind, data))
            if kind == P.SHELL_MSG and data['data']['widget']['kind'] == 'ask':
                shown.set()

        sess.send = send
        sess.set_phase = AsyncMock()
        async def audio(chunk):
            events.append(('audio', chunk))
        sess.send_audio = audio
        sess.flush_audio = AsyncMock()
        sess.audio_left = lambda: 0

        def call(name, args):
            return {'id': name, 'name': name, 'arguments': json.dumps(args)}

        async def stream(messages, schemas, on_text, stats):
            last = messages[-1]
            if last['role'] == 'user':
                return '', [call('badge_ask', {'questions': [
                    {'question': 'How many seconds?', 'options': ['10', '20', '30']}],
                    'words': {'cancel': 'Cancel', 'sent': 'Answer sent', 'failed': 'Not sent. Tap again'}})]
            result = json.loads(last['content'])
            if last['tool_call_id'] == 'badge_ask':
                results.append(result)
                if result.get('cancelled'):
                    return 'Cancelled.', []
                selected = result['answers'][0]['picked'][0]
                return '', [call('badge_program', {'request': f'A {selected} second countdown'})]
            return 'Ready.', []

        async def execute(hv, name, args):
            if name == 'badge_ask':
                return await scripts.ask(hv, json.loads(args))
            self.assertEqual(name, 'badge_program')
            generated.append(json.loads(args)['request'])
            return {'ok': True}

        async def synth(text):
            yield text.encode()

        ctx = {'cfg': copy.deepcopy(config.DEFAULTS), 'asr': None,
               'llm': SimpleNamespace(stream=stream), 'tts': SimpleNamespace(synth=synth),
               'log_turn': lambda s, m: metrics.append(m)}
        with patch.object(turn, 'live_status', return_value='status'), \
             patch.object(turn.grants, 'turn_started', return_value=None), \
             patch.object(scripts.runtime, 'command_schemas', return_value=[]), \
             patch.object(scripts.widgets, '_shell_ready', new_callable=AsyncMock), \
             patch.object(turn.tools, 'execute', side_effect=execute):
            task = asyncio.create_task(turn.run_turn(sess, ctx, text='Make a countdown'))
            try:
                await asyncio.wait_for(shown.wait(), 1)
                self.assertFalse(task.done())
                self.assertEqual(generated, [])
                self.assertTrue(any(e[0] == P.SHELL_MSG for e in events))     # the popup is up (nothing canned is said)
                a = sess.asking
                # An old popup's tap must not unblock the current generation.
                with self.assertLogs('jarvis.scripts', level='WARNING'):
                    a.tapped({'id': a.widget_id - 1, 'picked': ['10']})
                self.assertTrue(a.came.empty())
                if cancel:
                    scripts.handle(sess, ctx, {'type': 'script_event', 'name': 'widget_closed',
                                   'data': {'id': a.widget_id, 'why': 'cancel'}})
                else:
                    a.tapped({'id': a.widget_id, 'picked': ['20']})
                await asyncio.wait_for(task, 1)
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
        self.assertNotIn('error', metrics[-1])
        self.assertIsNone(sess.asking)
        self.assertIsNone(sess.widget)
        clears = [data for kind, data in events if kind == P.SHELL_MSG
                  and data['data']['widget']['kind'] == 'clear']
        # Cancel is reported after the badge has already closed its widget.
        self.assertEqual(len(clears), 0 if cancel else 1)
        return generated, results

    async def test_waits_then_passes_selected_answer_to_generation(self):
        generated, results = await self.run_case()
        self.assertEqual(generated, ['A 20 second countdown'])
        self.assertEqual(results[0]['answers'], [{'question': 'How many seconds?', 'picked': ['20']}])

    async def test_cancel_reaches_model_without_an_answer(self):
        generated, results = await self.run_case(cancel=True)
        self.assertEqual(generated, [])
        self.assertTrue(results[0]['cancelled'])
        self.assertEqual(results[0]['answers'], [])


if __name__ == '__main__':
    unittest.main()
