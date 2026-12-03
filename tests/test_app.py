"""Logic regressions with Flask and provider imports mocked; no HTTP or paid calls."""

import importlib.util
import os
from pathlib import Path
import sys
import threading
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from itertools import permutations
from unittest.mock import Mock, patch


flask_stub = types.ModuleType('flask')
flask_stub.Flask = Mock()
flask_stub.Flask.return_value.route.side_effect = lambda *a, **kw: lambda fn: fn
flask_stub.Response = Mock()
flask_stub.request = Mock()
flask_stub.jsonify = lambda data: data
flask_stub.send_from_directory = Mock()
providers_stub = types.ModuleType('llm_providers')
providers_stub.ProviderFactory = Mock()
providers_stub.Message = Mock(side_effect=lambda **kw: types.SimpleNamespace(**kw))

spec = importlib.util.spec_from_file_location('consensus_app_test', Path(__file__).resolve().parents[1] / 'app.py')
app = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {'flask': flask_stub, 'llm_providers': providers_stub}), patch.dict(
    os.environ, {'DEBATE_RATE_LIMIT': '20', 'MAX_CONCURRENT_DEBATES': '2', 'LLM_PROVIDERS_PATH': ''}
):
    spec.loader.exec_module(app)


def vote(stance, model='test/model'):
    return {'model': model, 'vote': {'stance': stance, 'summary': '', 'confidence': 0.7}}


class VotingTests(unittest.TestCase):
    def test_provider_ties_are_order_independent(self):
        for stances in [('AGREE', 'DISAGREE'), ('AGREE', 'DISAGREE', 'PARTIAL')]:
            for ordered in permutations(stances):
                self.assertEqual(app._majority_stance([vote(s) for s in ordered]), 'TIE')

    def test_majority_ignores_errors_and_unclear_votes(self):
        self.assertEqual(app._majority_stance([vote(s) for s in ('ERROR', 'UNCLEAR')]), 'UNCLEAR')
        self.assertEqual(app._majority_stance([vote(s) for s in ('AGREE', 'AGREE', 'PARTIAL', 'ERROR')]), 'AGREE')

    def test_weighted_tie_has_no_winner(self):
        result = app.tally_votes({'anthropic': [vote('AGREE')], 'gemini': [vote('DISAGREE')]})
        self.assertEqual(result['consensus'], 'TIE')
        self.assertEqual(result['confidence'], 0)

    def test_three_way_weighted_tie(self):
        result = app.tally_votes({'anthropic': [vote(s) for s in ('AGREE', 'DISAGREE', 'PARTIAL')]})
        self.assertEqual(result['consensus'], 'TIE')

    def test_weight_is_per_model_and_errors_do_not_vote(self):
        result = app.tally_votes({
            'anthropic': [vote('AGREE'), vote('ERROR')],
            'groq': [vote('DISAGREE'), vote('DISAGREE')],
        })
        self.assertEqual(result['consensus'], 'AGREE')
        self.assertEqual(result['confidence'], 60)
        self.assertEqual(result['totals']['ERROR'], 3)

    def test_no_valid_votes(self):
        for results in ({}, {'openai': [vote('ERROR'), vote('UNCLEAR')]}):
            self.assertEqual(app.tally_votes(results)['consensus'], 'NO_QUORUM')

    def test_empty_selection_does_not_query_any_model(self):
        with patch.object(app, 'query_model') as query, patch.object(app, 'emit_event') as emit:
            app.run_debate('test', 'question', [])
        query.assert_not_called()
        self.assertEqual(emit.call_args.args[2]['consensus'], 'NO_QUORUM')

    def test_response_parsing(self):
        result = app.parse_vote('High confidence.\nVOTE: DISAGREE - different conclusion')
        self.assertEqual(result['stance'], 'DISAGREE')
        self.assertEqual(result['confidence'], 0.85)

    def test_model_call_with_mock_provider(self):
        provider = types.SimpleNamespace(complete=Mock(return_value=types.SimpleNamespace(
            content='Confidence: low\nVOTE: PARTIAL - limited evidence')))
        with patch.object(app.ProviderFactory, 'get_provider', return_value=provider), patch.object(app, 'emit_event'):
            result = app.query_model('openai', {'id': 'test-model'}, 'question', 'test')
        self.assertEqual(result['vote']['stance'], 'PARTIAL')
        self.assertEqual(result['vote']['confidence'], 0.4)
        provider.complete.assert_called_once()


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        app._debate_starts.clear()
        app._sessions.clear()
        app._debate_slots = threading.BoundedSemaphore(2)

    def test_rate_window_and_expiry(self):
        with patch.object(app, 'DEBATE_RATE_LIMIT', 1), patch.object(app.time, 'monotonic', side_effect=[10, 69, 70]):
            self.assertIsNone(app._admit_debate())
            app._debate_slots.release()
            self.assertEqual(app._admit_debate(), 'Debate rate limit exceeded')
            self.assertIsNone(app._admit_debate())
            app._debate_slots.release()

    def test_zero_rate_fails_closed(self):
        with patch.object(app, 'DEBATE_RATE_LIMIT', 0):
            self.assertEqual(app._admit_debate(), 'Debate rate limit exceeded')

    def test_concurrent_admission_is_bounded(self):
        with ThreadPoolExecutor(max_workers=16) as pool:
            outcomes = list(pool.map(lambda _: app._admit_debate(), range(32)))
        self.assertEqual(outcomes.count(None), 2)
        self.assertEqual(len(app._debate_starts), 2)

    def test_invalid_requests_never_start_work(self):
        bodies = [None, [], 'question', {}, {'question': 123}, {'question': []},
                  {'question': ' '}, {'question': 'x' * 4001}]
        bodies += [{'question': 'q', 'providers': providers} for providers in
                   ([], None, 'openai', {}, [123], [{}], ['unknown'])]
        with patch.object(app.threading, 'Thread') as worker:
            for body in bodies:
                app.request.get_json.return_value = body
                self.assertEqual(app.start_debate()[1], 400, body)
        worker.assert_not_called()
        self.assertEqual(len(app._debate_starts), 0)

    def test_valid_selection_is_deduplicated(self):
        app.request.get_json.return_value = {'question': ' q ', 'providers': ['openai', 'openai']}
        with patch.object(app.threading, 'Thread') as worker:
            response = app.start_debate()
        self.assertIn('session_id', response)
        self.assertEqual(worker.call_args.kwargs['args'][1:], ('q', ['openai']))

    def test_rejected_admission_never_starts_work(self):
        app.request.get_json.return_value = {'question': 'q', 'providers': ['openai']}
        with patch.object(app, 'DEBATE_RATE_LIMIT', 0), patch.object(app.threading, 'Thread') as worker:
            self.assertEqual(app.start_debate()[1], 429)
        worker.assert_not_called()
        self.assertEqual(app._sessions, {})

    def test_omitted_selection_uses_all_providers(self):
        app.request.get_json.return_value = {'question': 'q'}
        with patch.object(app.threading, 'Thread') as worker:
            app.start_debate()
        self.assertEqual(worker.call_args.kwargs['args'][2], list(app.PROVIDERS))

    def test_thread_start_failure_releases_slot_and_session(self):
        app.request.get_json.return_value = {'question': 'q', 'providers': ['openai']}
        with patch.object(app.threading, 'Thread') as worker:
            worker.return_value.start.side_effect = RuntimeError('cannot start')
            with self.assertRaises(RuntimeError):
                app.start_debate()
        self.assertEqual(app._sessions, {})
        self.assertTrue(app._debate_slots.acquire(blocking=False))
        self.assertTrue(app._debate_slots.acquire(blocking=False))

    def test_worker_exception_releases_slot(self):
        app._debate_slots = threading.BoundedSemaphore(1)
        self.assertIsNone(app._admit_debate())
        with patch.object(app, 'run_debate', side_effect=RuntimeError('failed')):
            with self.assertRaises(RuntimeError):
                app._run_admitted_debate('test', 'q', ['openai'])
        self.assertTrue(app._debate_slots.acquire(blocking=False))

    def test_timeout_keeps_slot_until_running_calls_finish(self):
        app._debate_slots = threading.BoundedSemaphore(1)
        self.assertIsNone(app._admit_debate())
        finish_call = threading.Event()
        result_ready = threading.Event()

        def blocked_query(*args):
            finish_call.wait(3)
            return vote('AGREE')

        def record_event(session, kind, data):
            if kind == 'debate_end':
                result_ready.set()

        with patch.object(app, 'query_model', side_effect=blocked_query), patch.object(
            app, 'emit_event', side_effect=record_event
        ), patch.object(app, 'DEBATE_TIMEOUT', 0.01):
            worker = threading.Thread(target=app._run_admitted_debate, args=('test', 'q', ['openai']))
            worker.start()
            try:
                self.assertTrue(result_ready.wait(2))
                self.assertEqual(app._admit_debate(), 'Too many active debates')
            finally:
                finish_call.set()
                worker.join(2)
            self.assertFalse(worker.is_alive())
        self.assertIsNone(app._admit_debate())
        app._debate_slots.release()


if __name__ == '__main__':
    unittest.main()
