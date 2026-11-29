"""Воспроизводимый статический инвентарь явных регистраций API и query."""

import ast
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PY_REST = 'aw-server/aw_server/rest.py'
RUST_DIR = 'aw-server-rust/aw-server/src/endpoints'
PY_QUERY = 'aw-core/aw_query/functions.py'
RUST_QUERY = 'aw-server-rust/aw-query/src/functions.rs'
METHODS = {'get', 'post', 'put', 'delete', 'patch', 'head', 'options'}


def read(path):
    return (ROOT / path).read_text(encoding='utf-8')


def route_key(method, path):
    path = path.split('?')[0].rstrip('/') or '/'
    path = re.sub(r'<(?:[^:<>]+:)?([^<>]+)>', r'{\1}', path)
    return f'{method.upper()} {path}'


def python_routes():
    result = []
    for cls in ast.parse(read(PY_REST)).body:
        if not isinstance(cls, ast.ClassDef):
            continue
        for dec in cls.decorator_list:
            if not (isinstance(dec, ast.Call) and ast.unparse(dec.func) == 'api.route'):
                continue
            path = '/api' + ast.literal_eval(dec.args[0])
            for fn in cls.body:
                if isinstance(fn, ast.FunctionDef) and fn.name in METHODS:
                    result.append({'key': route_key(fn.name, path), 'path': path,
                                   'handler': f'{cls.name}.{fn.name}', 'source': PY_REST,
                                   'line': fn.lineno})
    return sorted(result, key=lambda row: row['key'])


def rust_routes():
    mount_source = read(f'{RUST_DIR}/mod.rs')
    result = []
    # Сопоставляем атрибуты именно с зарегистрированными обработчиками.
    for base, handlers in re.findall(r'\.mount\(\s*"([^"]+)"\s*,\s*routes!\[([^]]+)\]', mount_source):
        if not base.startswith('/api/'):
            continue
        for handler in (s.strip() for s in handlers.split(',') if s.strip()):
            module, _, name = handler.rpartition('::')
            path = f'{RUST_DIR}/{module or "mod"}.rs'
            source = read(path)
            matches = list(re.finditer(r'#\[(get|post|put|delete|patch|head|options)\(\s*"([^"]+)"[^\]]*\)\]\s*(?:pub\s+)?(?:async\s+)?fn\s+' + re.escape(name) + r'\b', source))
            if len(matches) != 1:
                raise ValueError(f'Не удалось однозначно разобрать {handler}: {path}')
            match = matches[0]
            full_path = base.rstrip('/') + match[2]
            result.append({'key': route_key(match[1], full_path), 'path': full_path,
                           'handler': handler, 'source': path,
                           'line': source.count('\n', 0, match.start()) + 1})
    if not result:
        raise ValueError('Нет регистраций Rocket API')
    return sorted(result, key=lambda row: (row['key'], row['handler']))


def query_functions():
    python = []
    for node in ast.parse(read(PY_QUERY)).body:
        if isinstance(node, ast.FunctionDef) and any(
            isinstance(d, ast.Call) and ast.unparse(d.func) == 'q2_function'
            for d in node.decorator_list
        ):
            python.append(node.name.removeprefix('q2_'))
    rust = re.findall(r'env\.insert\(\s*"([^"]+)"\.', read(RUST_QUERY))
    return {'python': sorted(python), 'rust': sorted(rust)}


def inventory():
    routes = {'python': python_routes(), 'rust': rust_routes()}
    keys = {side: {r['key'] for r in rows} for side, rows in routes.items()}
    functions = query_functions()
    paths = {r['source'] for rows in routes.values() for r in rows} | {PY_QUERY, RUST_QUERY}
    return {'routes': routes,
            'python_only_routes': sorted(keys['python'] - keys['rust']),
            'rust_only_routes': sorted(keys['rust'] - keys['python']),
            'query_functions': functions,
            'python_only_query': sorted(set(functions['python']) - set(functions['rust'])),
            'rust_only_query': sorted(set(functions['rust']) - set(functions['python'])),
            'source_sha256': {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in sorted(paths)}}


if __name__ == '__main__':
    print(json.dumps(inventory(), indent=2, ensure_ascii=True, sort_keys=True))
