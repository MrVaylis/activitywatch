"""Проверки инвентаря и механики replay; без запуска приложений."""

import copy
import base64
import hashlib
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from capture import capture, capture_bounded
from inventory import inventory, route_key
from isolation import (WindowsJob, artifact_hash, check_isolation, check_windows_isolation,
                       contains_reparse_point, file_hash, windows_cpu_rate_limit)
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

    def test_capture_requires_explicit_windows_isolation(self):
        with patch('capture.sys.platform', 'win32'), patch('capture.subprocess.Popen') as spawn:
            with self.assertRaisesRegex(RuntimeError, 'isolated-windows'):
                capture('python', Path('synthetic'), '', {})
            spawn.assert_not_called()

    @unittest.skipUnless(os.name == 'nt', 'Windows capture entrypoint test')
    def test_windows_capture_reaches_executable_validation(self):
        from windows_capture import capture_windows

        with self.assertRaises(FileNotFoundError):
            capture_windows('rust', Path('missing-aw-server.exe'), BASELINE_SHA['rust'], {})

    def test_windows_cpu_rate_is_at_most_one_logical_processor(self):
        self.assertEqual(windows_cpu_rate_limit(1), 10_000)
        self.assertEqual(windows_cpu_rate_limit(16), 625)
        self.assertEqual(windows_cpu_rate_limit(64), 156)
        self.assertEqual(windows_cpu_rate_limit(10_000), 1)
        for count in (0, -1, 10_001):
            with self.assertRaises(ValueError):
                windows_cpu_rate_limit(count)

    @unittest.skipUnless(os.name == 'nt', 'Windows transport integration test')
    def test_windows_transport_enforces_absolute_deadline_for_slow_drip(self):
        from windows_capture import transport_for

        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(('127.0.0.1', 0))
        listener.listen(1)
        port = listener.getsockname()[1]

        def serve_slow_response():
            try:
                connection, _ = listener.accept()
                with connection:
                    connection.recv(4096)
                    connection.sendall(
                        b'HTTP/1.1 200 OK\r\nContent-Length: 20\r\nConnection: close\r\n\r\n'
                    )
                    for _ in range(20):
                        try:
                            connection.sendall(b'x')
                        except OSError:
                            break
                        time.sleep(0.1)
            except OSError:
                pass
            finally:
                listener.close()

        server = threading.Thread(target=serve_slow_response, daemon=True)
        server.start()
        process = SimpleNamespace(pid=123, poll=lambda: None)
        deadline = time.monotonic() + 0.35
        started = time.monotonic()
        with patch('windows_capture.owned_listener', return_value=True):
            with self.assertRaises(TimeoutError):
                transport_for(process, port, deadline)({'method': 'GET', 'path': '/api/0/info'})
        self.assertLess(time.monotonic() - started, 1.0)
        server.join(2)

    @unittest.skipUnless(os.name == 'nt', 'Windows Job Object integration test')
    def test_windows_isolation_requires_existing_paths_and_live_job_evidence(self):
        temp_parent = Path(tempfile.gettempdir()).resolve(strict=True)
        with tempfile.TemporaryDirectory(prefix='aw-isolation-test-', dir=temp_parent) as tmp:
            root = Path(tmp)
            directories = {
                'data': root / 'data', 'config': root / 'config', 'logs': root / 'logs',
                'cache': root / 'cache', 'home': root / 'home', 'local': root / 'local',
                'roaming': root / 'roaming', 'profile': root / 'profile', 'tmp': root / 'tmp',
            }
            for directory in directories.values():
                directory.mkdir()
            paths_file = directories['config'] / 'paths.toml'
            paths_file.write_text('', encoding='utf-8')
            env = {
                'AW_DATA_DIR': str(directories['data']),
                'AW_CONFIG_DIR': str(directories['config']),
                'AW_LOG_DIR': str(directories['logs']),
                'AW_CACHE_DIR': str(directories['cache']),
                'AW_HOME': str(directories['home']),
                'AW_PATHS_FILE': str(paths_file),
                'APPDATA': str(directories['roaming']),
                'LOCALAPPDATA': str(directories['local']),
                'USERPROFILE': str(directories['profile']),
                'TEMP': str(directories['tmp']),
                'TMP': str(directories['tmp']),
                'HOME': str(directories['home']),
                'SystemRoot': os.environ['SystemRoot'],
                'SystemDrive': Path(os.environ['SystemRoot']).drive,
                'AW_PROFILE': 'testing',
                'AW_ALLOW_EMPTY_DATA': '1',
            }
            logical_processors = os.cpu_count() or 1
            job = {
                'job_object': True, 'assigned': True, 'kill_on_close': True, 'cpu_hard_cap': True,
                'memory_bytes': 1024 ** 3, 'process_memory_bytes': 1024 ** 3,
                'max_processes': 64, 'cpu_rate': windows_cpu_rate_limit(logical_processors),
                'logical_processors': logical_processors, 'process_time_100ns': 600_000_000,
                'job_time_100ns': 600_000_000,
                'process_ids': [123, 125],
            }
            evidence = check_windows_isolation(
                root, env, job, 123, 123, '127.0.0.1', '127.0.0.1', temp_parent,
            )
            self.assertFalse(evidence['host_filesystem_restricted'])
            self.assertFalse(evidence['registry_access_restricted'])
            self.assertFalse(evidence['network_egress_restricted'])
            self.assertTrue(check_windows_isolation(
                root, env, job, 123, 125, '127.0.0.1', '127.0.0.1', temp_parent,
            )['loopback_listener_verified'])

            changed = dict(env, AW_DATA_DIR=str(Path.home()))
            with self.assertRaisesRegex(ValueError, 'временн'):
                check_windows_isolation(root, changed, job, 123, 123, '127.0.0.1', '127.0.0.1', temp_parent)
            with self.assertRaisesRegex(ValueError, 'listener'):
                check_windows_isolation(root, env, job, 123, 124, '127.0.0.1', '127.0.0.1', temp_parent)

    @unittest.skipUnless(os.name == 'nt', 'Windows Job Object integration test')
    def test_windows_venv_listener_is_owned_by_capture_job(self):
        import venv

        from windows_capture import (isolated_environment, launch_process, listener_pids,
                                     owned_listener, pin_executable, reserve_port,
                                     temporary_capture_directory, transport_for)

        with temporary_capture_directory(prefix='aw-venv-listener-test-') as tmp:
            root = Path(tmp)
            venv.EnvBuilder(with_pip=False, symlinks=False).create(root / 'venv')
            executable = root / 'venv' / 'Scripts' / 'python.exe'
            env = isolated_environment(root, 'python', executable)
            port = reserve_port()
            code = (
                'from http.server import BaseHTTPRequestHandler, HTTPServer\n'
                'class Handler(BaseHTTPRequestHandler):\n'
                '    def do_GET(self):\n'
                '        body = b\'{"synthetic":true}\'\n'
                '        self.send_response(200)\n'
                '        self.send_header("Content-Type", "application/json")\n'
                '        self.send_header("Content-Length", str(len(body)))\n'
                '        self.end_headers()\n'
                '        self.wfile.write(body)\n'
                f'HTTPServer(("127.0.0.1", {port}), Handler).serve_forever()\n'
            )
            job = WindowsJob(memory_bytes=512 * 1024 * 1024, max_processes=8)
            process = None
            try:
                with open(os.devnull, 'rb', buffering=0) as stdin_file, (root / 'server.log').open('wb', buffering=0) as log_file:
                    with pin_executable(executable, file_hash(executable)):
                        process = launch_process([str(executable), '-I', '-B', '-c', code], executable,
                                                 root, env, stdin_file, log_file, job)
                    deadline = time.monotonic() + 8
                    while not listener_pids(port) and time.monotonic() < deadline and process.poll() is None:
                        time.sleep(0.05)
                    owners = listener_pids(port)
                    self.assertEqual(len(owners), 1)
                    self.assertTrue(owned_listener(process, port),
                                    f'venv launcher PID={process.pid}, listener PID={owners[0]}')
                    records = []
                    response = transport_for(process, port, time.monotonic() + 5, records)(
                        {'method': 'GET', 'path': '/api/0/synthetic'},
                    )
                    self.assertEqual(response['body'], {'synthetic': True})
                    self.assertEqual(len(records), 1)
                    self.assertEqual(base64.b64decode(records[0]['body_base64']), b'{"synthetic":true}')
                    self.assertEqual(response_from_wire(records[0]), response)
                    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as unrelated:
                        unrelated.bind(('127.0.0.1', 0))
                        unrelated.listen(1)
                        self.assertFalse(owned_listener(process, unrelated.getsockname()[1]))
                    job.terminate()
                    process.wait(5)
                    self.assertTrue(job.wait_empty(5))
                    self.assertEqual(job.process_ids(), [])
            finally:
                try:
                    job.terminate()
                    if process is not None:
                        process.wait(5)
                    self.assertTrue(job.wait_empty(5))
                finally:
                    job.close()
                    if process is not None:
                        process.close()
        self.assertFalse(root.exists())

    @unittest.skipUnless(os.name == 'nt', 'Windows temporary profile cleanup test')
    def test_windows_cleanup_retries_only_sharing_violations(self):
        from unittest.mock import Mock

        from windows_capture import temporary_capture_directory

        sharing_error = PermissionError('synthetic sharing violation')
        sharing_error.winerror = 32
        denied_error = PermissionError('synthetic access denied')
        denied_error.winerror = 5
        directory = SimpleNamespace(name='synthetic-profile', cleanup=Mock(side_effect=[sharing_error, None]))
        with patch('windows_capture.tempfile.TemporaryDirectory', return_value=directory):
            with patch('windows_capture.time.sleep') as sleep:
                with temporary_capture_directory(prefix='aw-test-') as name:
                    self.assertEqual(name, 'synthetic-profile')
            sleep.assert_called_once_with(0.05)
        self.assertEqual(directory.cleanup.call_count, 2)

        directory.cleanup = Mock(side_effect=denied_error)
        with patch('windows_capture.tempfile.TemporaryDirectory', return_value=directory):
            with self.assertRaises(PermissionError):
                with temporary_capture_directory(prefix='aw-test-'):
                    pass
        directory.cleanup.assert_called_once()

    @unittest.skipUnless(os.name == 'nt', 'Windows Job Object integration test')
    def test_windows_job_contains_child_processes_and_terminates_tree(self):
        from windows_capture import launch_process

        with tempfile.TemporaryDirectory(prefix='aw-job-test-') as tmp:
            root = Path(tmp)
            system_root = os.environ['SystemRoot']
            env = {'SystemRoot': system_root, 'PATH': str(Path(system_root) / 'System32')}
            command = [
                sys.executable, '-c',
                "import subprocess,sys,time; subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)']); time.sleep(30)",
            ]
            job = WindowsJob(memory_bytes=512 * 1024 * 1024, max_processes=8)
            process = None
            try:
                with open(os.devnull, 'rb', buffering=0) as stdin_file, (root / 'server.log').open('wb', buffering=0) as log_file:
                    process = launch_process(command, Path(sys.executable), root, env, stdin_file, log_file, job)
                    deadline = time.monotonic() + 5
                    while job.evidence()['active_processes'] < 2 and time.monotonic() < deadline:
                        time.sleep(0.05)
                    self.assertGreaterEqual(job.evidence()['active_processes'], 2)
                    job.terminate()
                    process.wait(5)
                    self.assertTrue(job.wait_empty(5))
            finally:
                if process is not None:
                    if process.poll() is None:
                        job.terminate()
                        process.wait(5)
                    job.close()
                    process.close()
                else:
                    job.close()

    @unittest.skipUnless(os.name == 'nt', 'Windows Job Object integration test')
    def test_windows_job_close_terminates_parent_and_child_processes(self):
        import _winapi

        from windows_capture import launch_process

        temp_parent = Path(tempfile.gettempdir()).resolve(strict=True)
        with tempfile.TemporaryDirectory(prefix='aw-job-close-test-', dir=temp_parent) as tmp:
            root = Path(tmp)
            child_pid_file = root / 'child.pid'
            child_code = (
                f"from pathlib import Path; import os,time; "
                f"Path({str(child_pid_file)!r}).write_text(str(os.getpid())); time.sleep(30)"
            )
            parent_code = (
                "import subprocess,sys,time; "
                f"subprocess.Popen([sys.executable,'-c',{child_code!r}]); time.sleep(30)"
            )
            command = [sys.executable, '-c', parent_code]
            env = {'SystemRoot': os.environ['SystemRoot'], 'PATH': str(Path(os.environ['SystemRoot']) / 'System32')}
            job = WindowsJob(memory_bytes=512 * 1024 * 1024, max_processes=8)
            process = None
            child_handle = None
            try:
                with open(os.devnull, 'rb', buffering=0) as stdin_file, (root / 'server.log').open('wb', buffering=0) as log_file:
                    process = launch_process(command, Path(sys.executable), root, env, stdin_file, log_file, job)
                    deadline = time.monotonic() + 5
                    while not child_pid_file.is_file() and time.monotonic() < deadline:
                        if process.poll() is not None:
                            break
                        time.sleep(0.05)
                    self.assertTrue(child_pid_file.is_file())
                    child_pid = int(child_pid_file.read_text(encoding='utf-8'))
                    child_handle = _winapi.OpenProcess(0x00100000, False, child_pid)
                    self.assertEqual(_winapi.WaitForSingleObject(child_handle, 0), 258)
                    job.close()
                    process.wait(5)
                    self.assertEqual(_winapi.WaitForSingleObject(child_handle, 5000), 0)
            finally:
                if child_handle is not None:
                    _winapi.CloseHandle(child_handle)
                if job.handle:
                    job.terminate()
                    job.close()
                if process is not None:
                    if process.poll() is None:
                        process.terminate()
                        process.wait(5)
                    process.close()

    @unittest.skipUnless(os.name == 'nt', 'Windows executable pin test')
    def test_windows_executable_pin_prevents_replacement(self):
        from windows_capture import pin_executable

        temp_parent = Path(tempfile.gettempdir()).resolve(strict=True)
        with tempfile.TemporaryDirectory(prefix='aw-pin-test-', dir=temp_parent) as tmp:
            executable = Path(tmp) / 'server.exe'
            executable.write_bytes(b'verified executable bytes')
            digest = file_hash(executable)
            with pin_executable(executable, digest):
                with self.assertRaises(OSError):
                    executable.write_bytes(b'replacement bytes')
            self.assertEqual(file_hash(executable), digest)

    @unittest.skipUnless(os.name == 'nt', 'Windows reparse point test')
    def test_windows_artifact_and_temp_parent_reject_reparse_ancestors(self):
        temp_parent = Path(tempfile.gettempdir()).resolve(strict=True)
        with tempfile.TemporaryDirectory(prefix='aw-reparse-test-', dir=temp_parent) as tmp:
            root = Path(tmp)
            target = root / 'target'
            target.mkdir()
            executable = target / 'server.exe'
            executable.write_bytes(b'artifact')
            alias = root / 'alias'
            try:
                alias.symlink_to(target, target_is_directory=True)
            except OSError as exc:
                self.skipTest(f'Cannot create a test symlink: {exc}')
            self.assertTrue(contains_reparse_point(alias / 'server.exe'))
            with self.assertRaisesRegex(ValueError, 'Reparse point'):
                artifact_hash('rust', alias / 'server.exe')

    @unittest.skipUnless(os.name == 'nt', 'Windows reparse point test')
    def test_windows_capture_rejects_reparse_temp_parent(self):
        temp_parent = Path(tempfile.gettempdir()).resolve(strict=True)
        with tempfile.TemporaryDirectory(prefix='aw-temp-parent-test-', dir=temp_parent) as tmp:
            target = Path(tmp)
            alias = target.parent / f'{target.name}-alias'
            try:
                alias.symlink_to(target, target_is_directory=True)
            except OSError as exc:
                self.skipTest(f'Cannot create a test symlink: {exc}')
            with self.assertRaisesRegex(ValueError, 'reparse'):
                check_windows_isolation(
                    target, {}, {}, 123, 123, '127.0.0.1', '127.0.0.1', alias,
                )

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

    def test_windows_runtime_provenance_accepts_redacted_characterization(self):
        traces, manifests = [], {}
        for engine, event_id in (('python', 11), ('rust', 73)):
            trace = synthetic_trace(engine, event_id, wire=True)
            info_wire = trace['wire_responses']['info']
            info = json.loads(base64.b64decode(info_wire['body_base64']))
            info['hostname'] = 'aw-migration'
            info['device_id'] = 'synthetic-device'
            info_wire['body_base64'] = base64.b64encode(
                json.dumps(info, separators=(',', ':')).encode('utf-8'),
            ).decode('ascii')
            info_wire['redacted_fields'] = ['hostname', 'device_id']
            info_wire['original_body_sha256'] = 'c' * 64
            trace['responses']['info']['body']['device_id'] = {'$volatile_type': 'str'}

            manifest = {
                'engine': engine,
                'source_label': BASELINE_SHA[engine],
                'source_tree_sha256': inventory()['source_sha256'],
                'executable_sha256': 'a' * 64,
                'artifact_sha256': ('b' if engine == 'python' else 'a') * 64,
            }
            manifests[engine] = manifest
            logical_processors = 16
            trace['provenance'] = {
                **manifest,
                'build_manifest_sha256': hashlib.sha256(canonical(manifest).encode()).hexdigest(),
                'reported_version': 'synthetic',
                'profile': 'testing',
                'owned_loopback_listener': True,
                'isolation': {
                    'platform': 'windows', 'hostname': 'aw-migration',
                    'temporary_user_dirs': True, 'isolated_profile': True,
                    'isolated_storage_roots': True, 'job_object': True, 'job_assigned': True,
                    'job_kill_on_close': True, 'cpu_hard_cap': True,
                    'loopback_listener_verified': True, 'loopback_transport': True,
                    'legacy_import_disabled': True, 'host_filesystem_restricted': False,
                    'registry_access_restricted': False, 'network_egress_restricted': False,
                    'redacted_info_fields': ['hostname', 'device_id'],
                    'memory_bytes': 1024 ** 3, 'process_memory_bytes': 1024 ** 3,
                    'max_processes': 64, 'cpu_rate': windows_cpu_rate_limit(logical_processors),
                    'logical_processors': logical_processors, 'process_time_100ns': 600_000_000,
                    'job_time_100ns': 600_000_000,
                },
            }
            traces.append(trace)

        self.assertEqual(len(compare(*traces, manifests=manifests)), len(load_cases()[0]))
        changed = copy.deepcopy(traces)
        changed[0]['provenance']['isolation']['host_filesystem_restricted'] = True
        with self.assertRaisesRegex(ValueError, 'Windows capture evidence'):
            compare(*changed, manifests=manifests)
        changed = copy.deepcopy(traces)
        changed[0]['wire_responses']['info']['redacted_fields'] = ['device_id']
        with self.assertRaisesRegex(ValueError, 'redaction metadata'):
            compare(*changed, manifests=manifests)
        changed = copy.deepcopy(traces)
        changed[0]['provenance']['isolation']['redacted_info_fields'] = ['hostname']
        with self.assertRaisesRegex(ValueError, 'redaction metadata'):
            compare(*changed, manifests=manifests)
        changed = copy.deepcopy(traces)
        info_wire = changed[0]['wire_responses']['info']
        info = json.loads(base64.b64decode(info_wire['body_base64']))
        info['device_id'] = 'host-device-id-probe'
        info_wire['body_base64'] = base64.b64encode(
            json.dumps(info, separators=(',', ':')).encode('utf-8'),
        ).decode('ascii')
        info_wire['redacted_fields'] = ['hostname']
        with self.assertRaisesRegex(ValueError, 'redaction metadata'):
            validate_wire(changed[0])


if __name__ == '__main__':
    unittest.main()
