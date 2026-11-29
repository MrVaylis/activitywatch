"""Проверки инвентаря и механики replay; без запуска приложений."""

import copy
import unittest

from inventory import inventory, route_key
from parity import compare, load_cases, replay


def synthetic_trace(engine, event_id):
    cases, _ = load_cases()
    iterator = iter(cases)

    def transport(request):
        case = next(iterator)
        expected = case.get('expect', {}).get(engine, case.get('expect', {}).get('both', {}))
        response = {'status': 200, 'body': None, 'headers': {}, 'content_type': 'application/json'}
        if case.get('reject'):
            response['status'] = 400
        response.update(expected)
        if case['id'] == 'insert-single':
            response['body'] = [{'id': event_id, 'data': {'marker': 'synthetic'}}]
        if case['id'] == 'get-single':
            assert request['path'].endswith(f'/{event_id}')
            response['body'] = {'id': event_id, 'timestamp': '2025-01-01T00:00:00Z', 'duration': 1.5, 'data': {'marker': 'synthetic', 'nested': {'values': [1, True, None]}, 'label': 'тест'}}
        if case['id'] == 'bulk-delete-unknown':
            assert request['body']['ids'] == [event_id, event_id]
        return response

    return replay(transport, engine)


class OfflineTests(unittest.TestCase):
    def test_inventory(self):
        result = inventory()
        self.assertEqual(len(result['routes']['python']), 23)
        self.assertEqual(len(result['routes']['rust']), 22)
        self.assertEqual(result['python_only_routes'], ['GET /api/0/log', 'POST /api/0/settings', 'PUT /api/0/buckets/{bucket_id}'])
        self.assertEqual(result['rust_only_routes'], ['DELETE /api/0/settings/{key}'])
        self.assertEqual(result['python_only_query'], ['nop', 'query_bucket_eventcount', 'simplify_window_titles'])
        self.assertEqual(result['rust_only_query'], ['contains', 'print', 'query_bucket_names'])

    def test_route_key_preserves_actual_path_in_inventory(self):
        self.assertEqual(route_key('get', '/api/0/buckets/<string:bucket_id>/'), 'GET /api/0/buckets/{bucket_id}')
        self.assertEqual(route_key('get', '/api/0/buckets/<bucket_id>?<limit>'), 'GET /api/0/buckets/{bucket_id}')

    def test_replay_and_differences(self):
        a, b = synthetic_trace('python', 11), synthetic_trace('rust', 73)
        rows = {r['id']: r for r in compare(a, b)}
        self.assertEqual(rows['insert-single']['status'], 'MATCH')
        self.assertEqual(rows['settings-set']['status'], 'DIFFERENT')
        self.assertIn('status', rows['settings-set']['differences'])
        self.assertEqual(rows['count-three']['status'], 'MATCH')
        b['responses']['count-three']['body'] = 4
        self.assertEqual(next(r for r in compare(a, b) if r['id'] == 'count-three')['expectation_failures'], ['rust.body'])

    def test_equal_but_wrong_is_failure(self):
        a, b = synthetic_trace('python', 1), synthetic_trace('rust', 2)
        for trace in (a, b):
            trace['responses']['count-three']['body'] = False
        row = next(r for r in compare(a, b) if r['id'] == 'count-three')
        self.assertEqual(row['status'], 'EXPECTATION_MISMATCH')
        self.assertEqual(row['differences'], [])

    def test_missing_and_stale_trace_rejected(self):
        a, b = synthetic_trace('python', 1), synthetic_trace('rust', 2)
        stale = copy.deepcopy(b)
        stale['fixture_sha256'] = '0' * 64
        with self.assertRaises(ValueError):
            compare(a, stale)
        del b['responses']['info']
        with self.assertRaises(ValueError):
            compare(a, b)

    def test_prerequisite_failure_stops_replay(self):
        with self.assertRaises(ValueError):
            replay(lambda _: {'status': 500, 'body': None, 'headers': {}, 'content_type': ''}, 'python')

    def test_forged_runtime_trace_requires_independent_manifest(self):
        a, b = synthetic_trace('python', 1), synthetic_trace('rust', 2)
        a['trace_kind'] = b['trace_kind'] = 'runtime'
        with self.assertRaisesRegex(ValueError, 'manifest'):
            compare(a, b)

    def test_equal_null_bodies_are_not_matches(self):
        a, b = synthetic_trace('python', 1), synthetic_trace('rust', 2)
        ids = ['get-single', 'limit-one', 'heartbeat-merge', 'query-counted-duration', 'export-bucket', 'export-all', 'export-csv']
        for trace in (a, b):
            for case_id in ids:
                trace['responses'][case_id]['body'] = None
        rows = {row['id']: row for row in compare(a, b)}
        self.assertTrue(all(rows[case_id]['status'] == 'EXPECTATION_MISMATCH' for case_id in ids))

    def test_unasserted_equal_case_is_not_match(self):
        a, b = synthetic_trace('python', 1), synthetic_trace('rust', 2)
        rows = {row['id']: row for row in compare(a, b)}
        self.assertEqual(rows['heartbeat-negative-pulse']['status'], 'UNASSERTED')


if __name__ == '__main__':
    unittest.main()
