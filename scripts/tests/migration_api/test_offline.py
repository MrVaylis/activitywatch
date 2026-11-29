"""Проверки инвентаря и механики replay; без запуска приложений."""

import copy
import base64
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from capture import capture, capture_bounded
from inventory import inventory, route_key
from isolation import artifact_hash, check_isolation, file_hash
from parity import BASELINE_SHA, canonical, compare, load_cases, replay, response_from_wire, validate_wire


def synthetic_trace(engine, event_id, wire=False):
    cases, _ = load_cases()
    iterator = iter(cases)
    records = {}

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
        if wire:
            if case['id'] == 'info':
                response['body'] = {'hostname': 'aw-migration', 'version': 'synthetic', 'testing': True, 'profile': 'testing'}
            record = {'request': request, 'status': response['status'], 'reason': 'Synthetic',
                      'http_version': 11, 'headers': [['Content-Type', response['content_type']]],
                      'body_base64': base64.b64encode(json.dumps(response['body']).encode()).decode()}
            records[case['id']] = record
            return response_from_wire(record)
        return response

    trace = replay(transport, engine, 'runtime' if wire else 'synthetic')
    if wire:
        trace['wire_responses'] = records
    return trace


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

    def test_nonempty_runtime_stops_before_writes(self):
        requests = []

        def transport(request):
            requests.append(request)
            return {'status': 200, 'body': {'unexpected': {}}, 'headers': {}, 'content_type': 'application/json'}

        with self.assertRaisesRegex(ValueError, 'Runtime profile'):
            replay(transport, 'python', 'runtime')
        self.assertEqual([r['method'] for r in requests], ['GET', 'GET'])

    def test_common_insert_uses_array_and_object_case_is_separate(self):
        cases, _ = load_cases()
        by_id = {case['id']: case for case in cases}
        self.assertIsInstance(by_id['insert-single']['request']['body'], list)
        self.assertIsInstance(by_id['object-insert']['request']['body'], dict)
        self.assertNotIn('bind', by_id['object-insert'])
        self.assertEqual(by_id['object-insert-readback']['expect']['rust']['body'], 0)

    def test_wire_replay_rejects_tampered_request_and_projection(self):
        trace = synthetic_trace('rust', 73, wire=True)
        validate_wire(trace)
        changed = copy.deepcopy(trace)
        changed['wire_responses']['get-single']['request']['path'] = '/api/0/buckets/migration-api/events/99'
        with self.assertRaisesRegex(ValueError, 'wire request mismatch'):
            validate_wire(changed)
        changed = copy.deepcopy(trace)
        changed['responses']['count-three']['body'] = 9
        with self.assertRaisesRegex(ValueError, 'projected trace'):
            validate_wire(changed)
        changed = copy.deepcopy(trace)
        del changed['wire_responses']['info']
        with self.assertRaisesRegex(ValueError, 'wire records'):
            validate_wire(changed)

    def test_wire_preserves_empty_null_invalid_json_and_non_utf8(self):
        record = {'request': {}, 'status': 200, 'reason': 'Synthetic', 'http_version': 11,
                  'headers': [['Content-Type', 'application/json'], ['X-Synthetic', 'a'], ['X-Synthetic', 'b']]}
        for body, expected in ((b'', ''), (b'null', None), (b'{', '{'), (b'NaN', 'NaN'),
                               (b'1e999', '1e999'), (b'\xff', {'$non_utf8_base64': '/w=='})):
            with self.subTest(body=body):
                record['body_base64'] = base64.b64encode(body).decode()
                self.assertEqual(response_from_wire(record)['body'], expected)
        record['body_base64'] = '?!'
        with self.assertRaisesRegex(ValueError, 'base64'):
            response_from_wire(record)

    def test_isolation_preflight_rejects_unsafe_inputs(self):
        inputs = {'status': {'CapEff': '0000000000000000', 'CapBnd': '0000000000000000', 'NoNewPrivs': '1'},
                  'cgroup': '0::/\n', 'interfaces': ['lo'], 'mounts': {'/': (['ro'], 'overlay'),
                  '/tmp': (['rw'], 'tmpfs'), '/proc': (['rw'], 'proc')},
                  'limits': {'memory_bytes': 1024 ** 3, 'swap_bytes': 0, 'pids': 64, 'cpu_quota': 100000, 'cpu_period': 100000},
                  'uid': 65534, 'hostname': 'aw-migration'}
        self.assertTrue(check_isolation(**inputs)['mount_allowlist'])
        for changes in ({'uid': 0}, {'hostname': 'host'}, {'interfaces': ['lo', 'eth0']}, {'cgroup': '0::/host'},
                        {'status': {**inputs['status'], 'NoNewPrivs': '0'}},
                        {'mounts': {**inputs['mounts'], '/home': (['ro'], 'ext4')}},
                        {'mounts': {**inputs['mounts'], '/': (['rw'], 'overlay')}},
                        {'limits': {**inputs['limits'], 'memory_bytes': 2 * 1024 ** 3}},
                        {'limits': {**inputs['limits'], 'swap_bytes': 1}},
                        {'limits': {**inputs['limits'], 'cpu_quota': 200000}},
                        {'limits': {**inputs['limits'], 'pids': 65}}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                check_isolation(**(inputs | changes))

    def test_artifact_digest_changes_with_package_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'bin').mkdir()
            executable = root / 'bin' / 'python'
            executable.write_bytes(b'synthetic executable')
            (root / 'pyvenv.cfg').write_text('include-system-site-packages = false\n')
            package = root / 'package.py'
            package.write_bytes(b'first')
            digest = artifact_hash('python', executable)
            self.assertEqual(digest, artifact_hash('python', executable))
            self.assertEqual(artifact_hash('rust', executable), file_hash(executable))
            package.write_bytes(b'changed')
            self.assertNotEqual(digest, artifact_hash('python', executable))
            (root / 'pyvenv.cfg').write_text('include-system-site-packages = true\n')
            with self.assertRaisesRegex(ValueError, 'system-site-packages'):
                artifact_hash('python', executable)

    def test_capture_refuses_windows_before_launch(self):
        with patch('capture.sys.platform', 'win32'), patch('capture.subprocess.Popen') as spawn:
            with self.assertRaisesRegex(RuntimeError, 'Linux'):
                capture('python', Path('synthetic'), '', {})
            spawn.assert_not_called()

    def test_capture_refuses_mismatched_artifact_and_source_before_launch(self):
        with tempfile.TemporaryDirectory() as tmp, patch('capture.subprocess.Popen') as spawn:
            executable = Path(tmp) / 'synthetic-rust'
            executable.write_bytes(b'artifact')
            manifest = {'engine': 'rust', 'source_label': BASELINE_SHA['rust'],
                        'executable_sha256': file_hash(executable), 'artifact_sha256': '0' * 64}
            with self.assertRaisesRegex(ValueError, 'артефакта'):
                capture_bounded('rust', executable, BASELINE_SHA['rust'], manifest, {})
            manifest['artifact_sha256'] = file_hash(executable)
            with self.assertRaisesRegex(ValueError, 'исходникам'):
                capture_bounded('rust', executable, BASELINE_SHA['rust'], manifest, {})
            spawn.assert_not_called()

    def test_artifact_rejects_editable_and_external_pth(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'venv'
            (root / 'bin').mkdir(parents=True)
            executable = root / 'bin' / 'python'
            executable.write_bytes(b'synthetic executable')
            (root / 'pyvenv.cfg').write_text('include-system-site-packages = false\n')
            pth = root / 'package.pth'
            pth.write_text(str(root.parent / 'external') + '\n')
            with self.assertRaisesRegex(ValueError, 'import path'):
                artifact_hash('python', executable)
            pth.unlink()
            (root / 'direct_url.json').write_text('{"dir_info":{"editable":true}}')
            with self.assertRaisesRegex(ValueError, 'Editable install'):
                artifact_hash('python', executable)

    def test_runtime_comparator_requires_consistent_provenance_and_wire(self):
        # Исключительно unit fixture: не является evidence изоляции или запуска.
        traces, manifests = [], {}
        for engine, event_id in (('python', 11), ('rust', 73)):
            trace = synthetic_trace(engine, event_id, wire=True)
            manifest = {'engine': engine, 'source_label': BASELINE_SHA[engine],
                        'source_tree_sha256': inventory()['source_sha256'], 'executable_sha256': 'a' * 64,
                        'artifact_sha256': ('b' if engine == 'python' else 'a') * 64}
            manifests[engine] = manifest
            trace['provenance'] = {**manifest, 'build_manifest_sha256': hashlib.sha256(canonical(manifest).encode()).hexdigest(),
                                   'reported_version': 'synthetic', 'profile': 'testing', 'owned_loopback_listener': True,
                                   'isolation': {'hostname': 'aw-migration', 'interfaces': ['lo'], 'non_root': True,
                                                 'capabilities_dropped': True, 'no_new_privs': True, 'private_cgroup_v2': True,
                                                 'readonly_rootfs': True, 'tmpfs': True, 'mount_allowlist': True,
                                                 'memory_bytes': 1024 ** 3, 'swap_bytes': 0, 'pids': 64,
                                                 'cpu_quota': 100000, 'cpu_period': 100000}}
            traces.append(trace)
        self.assertEqual(len(compare(*traces, manifests=manifests)), len(load_cases()[0]))
        changed = copy.deepcopy(traces)
        changed[0]['provenance']['isolation']['interfaces'] = ['lo', 'eth0']
        with self.assertRaisesRegex(ValueError, 'isolation evidence'):
            compare(*changed, manifests=manifests)
        changed = copy.deepcopy(traces)
        changed[0]['provenance']['isolation']['memory_bytes'] = 2 * 1024 ** 3
        with self.assertRaisesRegex(ValueError, 'resource limits'):
            compare(*changed, manifests=manifests)
        changed = copy.deepcopy(traces)
        changed[0]['provenance']['artifact_sha256'] = 'c' * 64
        with self.assertRaisesRegex(ValueError, 'artifact_sha256'):
            compare(*changed, manifests=manifests)
        changed = copy.deepcopy(traces)
        del changed[0]['wire_responses']
        with self.assertRaisesRegex(ValueError, 'wire records'):
            compare(*changed, manifests=manifests)


if __name__ == '__main__':
    unittest.main()
