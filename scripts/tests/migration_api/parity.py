"""Replay синтетических HTTP cases и строгое сравнение записанных ответов.

Самостоятельно не подключается к существующим серверам. Capture доступен через
явно заданные исполняемые файлы в одноразовом Linux-окружении (capture.py).
"""

import argparse
import base64
import binascii
import csv
import hashlib
import io
import json
import re
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / 'cases.json'
BASELINE_SHA = {'python': '511c173c0c4ab64d20317e414941d77bcd2a0596',
                'rust': '8a9ae4d3b206d58fbead1808a9fa613c764b05a8'}
MAX_RESPONSE = 1024 * 1024
SELECTED_HEADERS = {'content-disposition', 'access-control-allow-origin',
                    'access-control-allow-methods', 'access-control-allow-headers',
                    'access-control-allow-credentials', 'access-control-expose-headers',
                    'location', 'allow', 'vary'}


def load_cases():
    raw = FIXTURE.read_bytes()
    cases = json.loads(raw)
    ids = [case['id'] for case in cases]
    if not ids or len(set(ids)) != len(ids):
        raise ValueError('Пустой fixture или повторяющиеся case ID')
    return cases, hashlib.sha256(raw).hexdigest()


def pointer(value, path):
    for key in path:
        value = value[key]
    return value


def resolve(value, variables):
    if isinstance(value, dict):
        if set(value) == {'$ref'}:
            return variables[value['$ref']]
        return {k: resolve(v, variables) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve(v, variables) for v in value]
    return value


def project(response, case):
    # Вся форма ответа сравнивается по умолчанию; только перечисленные поля
    # разрешено заменить. Порядок списков и типы JSON сохраняются.
    response = json.loads(json.dumps(response, allow_nan=False))
    for path in case.get('volatile', []):
        try:
            parent = pointer(response, path[:-1])
            value = parent[path[-1]]
        except (KeyError, IndexError, TypeError):
            continue
        if value is not None:
            parent[path[-1]] = {'$volatile_type': type(value).__name__}
    return response


def replay(transport, engine, trace_kind='synthetic'):
    cases, fixture_hash = load_cases()
    variables = {}
    responses = {}
    for case in cases:
        request = resolve(case['request'], variables)
        request['path'] = request['path'].format(**variables)
        response = transport(request)
        if trace_kind == 'runtime' and case['id'] == 'empty-buckets':
            if response['status'] != 200 or response['body'] != {}:
                raise ValueError('Runtime profile не пуст: остановка до первой мутации')
        # При сбое prerequisite не генерируем ложный полный trace.
        for name, path in case.get('bind', {}).items():
            if not 200 <= response['status'] < 300:
                raise ValueError(f'{case["id"]}: prerequisite HTTP {response["status"]}')
            value = pointer(response, path)
            if type(value) is not int or value < 0:
                raise ValueError(f'{case["id"]}: invalid event ID')
            variables[name] = value
        responses[case['id']] = project(response, case)
    return {'engine': engine, 'trace_kind': trace_kind, 'fixture_sha256': fixture_hash, 'responses': responses}


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(',', ':'))


def reject_nonfinite_json(value):
    raise ValueError(f'Недопустимая JSON-константа: {value}')


def response_from_wire(record):
    """Восстанавливает сравниваемый ответ из сохранённых HTTP entity bytes."""
    required = {'request', 'status', 'reason', 'http_version', 'headers', 'body_base64'}
    optional = {'redacted_fields', 'original_body_sha256'}
    if (not isinstance(record, dict) or not required.issubset(record)
            or set(record) - required - optional
            or (('redacted_fields' in record) != ('original_body_sha256' in record))):
        raise ValueError('Неверная форма wire record')
    if type(record['status']) is not int or not 100 <= record['status'] <= 599:
        raise ValueError('Неверный HTTP status')
    if not isinstance(record['reason'], str) or record['http_version'] not in (10, 11):
        raise ValueError('Неверная HTTP status line')
    headers = record['headers']
    if not isinstance(headers, list) or any(not isinstance(h, list) or len(h) != 2 or
                                           any(not isinstance(v, str) for v in h) for h in headers):
        raise ValueError('Неверная форма HTTP headers')
    try:
        if len(record['body_base64']) > 4 * ((MAX_RESPONSE + 2) // 3):
            raise ValueError('Превышен лимит wire body')
        raw = base64.b64decode(record['body_base64'], validate=True)
    except (TypeError, binascii.Error) as exc:
        raise ValueError('Неверный base64 wire body') from exc
    if len(raw) > MAX_RESPONSE:
        raise ValueError('Превышен лимит wire body')
    content_type = ', '.join(v for k, v in headers if k.lower() == 'content-type')
    try:
        body = raw.decode('utf-8')
    except UnicodeDecodeError:
        body = {'$non_utf8_base64': record['body_base64']}
    if isinstance(body, str) and body and content_type.split(';')[0].strip().lower() == 'application/json':
        try:
            body = json.loads(body, parse_constant=reject_nonfinite_json)
            # Например, 1e999 формально число, но Python декодирует его как inf.
            canonical(body)
        except ValueError:
            body = raw.decode('utf-8')  # Сохраняем ошибочный JSON как полученный текст.
    return {'status': record['status'], 'content_type': content_type,
            'headers': {k.lower(): v for k, v in headers if k.lower() in SELECTED_HEADERS}, 'body': body}


def validate_wire(trace):
    cases, _ = load_cases()
    records = trace.get('wire_responses')
    if not isinstance(records, dict) or set(records) != {case['id'] for case in cases}:
        raise ValueError('Неполный набор wire records')
    iterator = iter(cases)

    def transport(request):
        case = next(iterator)
        record = records[case['id']]
        if canonical(record.get('request')) != canonical(request):
            raise ValueError(f'{case["id"]}: wire request mismatch')
        if 'redacted_fields' in record or 'original_body_sha256' in record:
            fields = record.get('redacted_fields')
            digest = record.get('original_body_sha256')
            body = response_from_wire(record)['body']
            expected_fields = ['hostname']
            if isinstance(body, dict) and body.get('device_id') is not None:
                if not isinstance(body['device_id'], str):
                    raise ValueError('Некорректный тип info device_id в wire record')
                expected_fields.append('device_id')
            if (case['id'] != 'info' or fields != expected_fields
                    or not isinstance(digest, str)
                    or not re.fullmatch('[0-9a-f]{64}', digest)):
                raise ValueError('Некорректная redaction metadata в wire record')
            if (not isinstance(body, dict) or body.get('hostname') != 'aw-migration'
                    or ('device_id' in expected_fields and body.get('device_id') != 'synthetic-device')):
                raise ValueError('Wire record содержит некорректные redacted info fields')
        return response_from_wire(record)

    rebuilt = replay(transport, trace['engine'], 'runtime')
    if canonical(rebuilt['responses']) != canonical(trace['responses']):
        raise ValueError('Wire records не соответствуют projected trace')


def validate_provenance(trace, engine, manifest):
    from inventory import inventory

    provenance = trace.get('provenance', {})
    if not isinstance(manifest, dict) or manifest.get('engine') != engine or manifest.get('source_label') != BASELINE_SHA[engine]:
        raise ValueError(f'{engine}: отсутствует manifest точного baseline build')
    if (provenance.get('source_label') != BASELINE_SHA[engine]
            or provenance.get('source_tree_sha256') != inventory()['source_sha256']
            or manifest.get('source_tree_sha256') != provenance.get('source_tree_sha256')):
        raise ValueError(f'{engine}: source provenance mismatch')
    if provenance.get('build_manifest_sha256') != hashlib.sha256(canonical(manifest).encode()).hexdigest():
        raise ValueError(f'{engine}: build manifest hash mismatch')
    for field in ('executable_sha256', 'artifact_sha256'):
        value = manifest.get(field, '')
        if not isinstance(value, str) or not re.fullmatch('[0-9a-f]{64}', value) or provenance.get(field) != value:
            raise ValueError(f'{engine}: invalid {field}')
    if not isinstance(provenance.get('reported_version'), str) or not provenance['reported_version']:
        raise ValueError(f'{engine}: reported version missing')
    if engine == 'rust' and provenance['artifact_sha256'] != provenance['executable_sha256']:
        raise ValueError('rust: artifact и executable должны совпадать')
    isolation = provenance.get('isolation', {})
    platform = isolation.get('platform', 'linux') if isinstance(isolation, dict) else None
    if platform == 'linux':
        required = ('non_root', 'capabilities_dropped', 'no_new_privs', 'private_cgroup_v2',
                    'readonly_rootfs', 'tmpfs', 'mount_allowlist')
        if (any(isolation.get(k) is not True for k in required)
                or isolation.get('interfaces') != ['lo'] or isolation.get('hostname') != 'aw-migration'
                or provenance.get('profile') != 'testing' or provenance.get('owned_loopback_listener') is not True):
            raise ValueError(f'{engine}: isolation evidence missing')
        limits = ('memory_bytes', 'swap_bytes', 'pids', 'cpu_quota', 'cpu_period')
        if (any(type(isolation.get(k)) is not int for k in limits)
                or not 0 < isolation['memory_bytes'] <= 1024 ** 3 or isolation['swap_bytes'] != 0
                or not 0 < isolation['pids'] <= 64 or not 0 < isolation['cpu_quota'] <= isolation['cpu_period']):
            raise ValueError(f'{engine}: isolation resource limits invalid')
    elif platform == 'windows':
        required = ('temporary_user_dirs', 'isolated_profile', 'isolated_storage_roots',
                    'job_object', 'job_assigned', 'job_kill_on_close', 'cpu_hard_cap',
                    'loopback_listener_verified', 'loopback_transport', 'legacy_import_disabled')
        if (any(isolation.get(k) is not True for k in required)
                or isolation.get('hostname') != 'aw-migration'
                or isolation.get('host_filesystem_restricted') is not False
                or isolation.get('registry_access_restricted') is not False
                or isolation.get('network_egress_restricted') is not False
                or provenance.get('profile') != 'testing'
                or provenance.get('owned_loopback_listener') is not True):
            raise ValueError(f'{engine}: Windows capture evidence missing')
        limits = ('memory_bytes', 'process_memory_bytes', 'max_processes', 'cpu_rate',
                  'logical_processors', 'process_time_100ns', 'job_time_100ns')
        if any(type(isolation.get(k)) is not int for k in limits):
            raise ValueError(f'{engine}: Windows Job Object limits missing')
        from isolation import windows_cpu_rate_limit

        try:
            cpu_rate_limit = windows_cpu_rate_limit(isolation['logical_processors'])
        except ValueError:
            cpu_rate_limit = 0
        if (not 0 < isolation['memory_bytes'] <= 1024 ** 3
                or not 0 < isolation['process_memory_bytes'] <= 1024 ** 3
                or not 0 < isolation['max_processes'] <= 64
                or not 0 < isolation['cpu_rate'] <= cpu_rate_limit
                or not 0 < isolation['process_time_100ns'] <= 60 * 10_000_000
                or not 0 < isolation['job_time_100ns'] <= 60 * 10_000_000):
            raise ValueError(f'{engine}: Windows Job Object limits invalid')
    else:
        raise ValueError(f'{engine}: unsupported runtime isolation platform')
    validate_wire(trace)
    info_wire = trace['wire_responses']['info']
    info = response_from_wire(info_wire)['body']
    if (not isinstance(info, dict) or info.get('testing') is not True or info.get('profile') != 'testing'
            or info.get('hostname') != isolation['hostname'] or info.get('version') != provenance['reported_version']):
        raise ValueError(f'{engine}: runtime info mismatch')
    if platform == 'windows':
        redacted_fields = info_wire.get('redacted_fields')
        if (not isinstance(redacted_fields, list)
                or isolation.get('redacted_info_fields') != redacted_fields):
            raise ValueError(f'{engine}: Windows info redaction metadata mismatch')


def check_body(response, check):
    try:
        value = pointer(response['body'], check.get('path', []))
        if 'type' in check and type(value).__name__ != check['type']:
            return False
        if 'length' in check and len(value) != check['length']:
            return False
        if 'equals' in check and canonical(value) != canonical(check['equals']):
            return False
        if 'timestamp' in check and datetime.fromisoformat(value.replace('Z', '+00:00')) != datetime.fromisoformat(check['timestamp'].replace('Z', '+00:00')):
            return False
        if 'csv_rows' in check:
            rows = list(csv.DictReader(io.StringIO(value)))
            if len(rows) != check['csv_rows'] or not {'timestamp', 'duration'}.issubset(rows[0]):
                return False
        return True
    except (KeyError, IndexError, TypeError, ValueError, AttributeError, csv.Error):
        return False


def compare(python, rust, manifests=None):
    cases, digest = load_cases()
    expected_ids = {case['id'] for case in cases}
    if python['trace_kind'] != rust['trace_kind'] or python['trace_kind'] not in ('synthetic', 'runtime'):
        raise ValueError('Несопоставимые типы evidence')
    for engine, trace in [('python', python), ('rust', rust)]:
        if trace['engine'] != engine or trace['fixture_sha256'] != digest:
            raise ValueError(f'{engine}: неверный engine/fixture hash')
        if trace['trace_kind'] == 'runtime':
            validate_provenance(trace, engine, (manifests or {}).get(engine))
        if set(trace['responses']) != expected_ids:
            raise ValueError(f'{engine}: неполный или лишний набор cases')
    rows = []
    for case in cases:
        case_id = case['id']
        a, b = (trace['responses'][case_id] for trace in (python, rust))
        for response in (a, b):
            if set(response) != {'status', 'content_type', 'headers', 'body'}:
                raise ValueError(f'{case_id}: неверная форма ответа')
        errors = []
        for engine, response in [('python', a), ('rust', b)]:
            expected = case.get('expect', {}).get(engine, case.get('expect', {}).get('both', {}))
            for field, value in expected.items():
                if canonical(response[field]) != canonical(value):
                    errors.append(f'{engine}.{field}')
            if case.get('reject') and not 400 <= response['status'] < 500:
                errors.append(f'{engine}.reject')
            for index, check in enumerate(case.get('body_checks', [])):
                if not check_body(response, check):
                    errors.append(f'{engine}.body_checks[{index}]')
        differences = [key for key in a if canonical(a[key]) != canonical(b[key])]
        # Совпадение legacy traces является наблюдением, а не gate PASS.
        status = 'EXPECTATION_MISMATCH' if errors else 'DIFFERENT' if differences else 'MATCH'
        if not case.get('expect') and not case.get('reject') and not case.get('body_checks') and not differences:
            status = 'UNASSERTED'
        rows.append({'id': case_id, 'status': status,
                     'differences': differences, 'expectation_failures': errors,
                     'classification': case.get('classification', 'unclassified')})
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('python_trace', type=Path)
    parser.add_argument('rust_trace', type=Path)
    parser.add_argument('--python-manifest', type=Path)
    parser.add_argument('--rust-manifest', type=Path)
    args = parser.parse_args()
    traces = [json.loads(path.read_text(encoding='utf-8')) for path in (args.python_trace, args.rust_trace)]
    manifests = {engine: json.loads(path.read_text(encoding='utf-8')) for engine, path in [('python', args.python_manifest), ('rust', args.rust_manifest)] if path}
    rows = compare(*traces, manifests=manifests)
    print(json.dumps({'trace_kind': traces[0]['trace_kind'], 'evidence_kind': 'characterization', 'gate_status': 'NOT_RUN', 'cases': rows}, indent=2, ensure_ascii=True))
    return int(any(row['status'] != 'MATCH' for row in rows))


if __name__ == '__main__':
    raise SystemExit(main())
