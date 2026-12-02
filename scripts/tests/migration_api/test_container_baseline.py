"""Offline regression tests для сборки и внешней проверки контейнера G0."""

import copy
import tempfile
import tomllib
import unittest
from pathlib import Path

from container_baseline import ROOT, RUNTIME_OPTIONS, SOURCES, locked_requirements, verify_container, verify_installed_sources


class ContainerBaselineTests(unittest.TestCase):
    def test_requirements_use_historical_lock_and_markers(self):
        lock = tomllib.loads((ROOT / 'aw-server/poetry.lock').read_text(encoding='utf-8'))
        requirements = locked_requirements(lock).splitlines()
        self.assertTrue(any(row.startswith('flask==2.3.3 --hash=sha256:') for row in requirements))
        self.assertTrue(any(row.startswith('colorama==0.4.6 ; platform_system == "Windows" --hash=sha256:') for row in requirements))
        self.assertFalse(any(row.startswith(('aw-client==', 'aw-core==')) for row in requirements))
        self.assertTrue(all('--hash=sha256:' in row for row in requirements))

    def test_requirements_fail_closed_without_artifact_hashes(self):
        with self.assertRaises(ValueError):
            locked_requirements({'package': [{'name': 'dependency', 'version': '1', 'groups': ['main']}]})

    def test_inspection_requires_independent_container(self):
        image_id = 'sha256:' + '1' * 64
        inspection = {
            'Id': 'synthetic', 'Image': image_id, 'Mounts': [],
            'Config': {'Hostname': 'aw-migration', 'User': '10001:10001'},
            'HostConfig': {'NetworkMode': 'none', 'ReadonlyRootfs': True, 'Privileged': False,
                           'CgroupnsMode': 'private', 'IpcMode': 'private', 'Memory': 1024**3,
                           'MemorySwap': 1024**3, 'NanoCpus': 10**9, 'PidsLimit': 64, 'CapDrop': ['ALL'],
                           'Tmpfs': {'/tmp': 'rw,noexec,nosuid,nodev,size=128m,mode=1777'},
                           'SecurityOpt': ['no-new-privileges']},
        }
        self.assertEqual(verify_container(inspection, image_id)['image_id'], image_id)
        bad_host_configs = {'NetworkMode': 'bridge', 'ReadonlyRootfs': False, 'Privileged': True,
                            'CgroupnsMode': 'host', 'IpcMode': 'host', 'PidMode': 'container:other',
                            'UTSMode': 'host', 'MemorySwap': -1, 'NanoCpus': 0, 'PidsLimit': 0,
                            'CapDrop': [], 'CapAdd': ['SYS_ADMIN'], 'Binds': ['/host:/host'],
                            'Mounts': [{'Type': 'bind'}], 'VolumesFrom': ['other'],
                            'PortBindings': {'80/tcp': []}, 'SecurityOpt': [], 'Tmpfs': {'/other': 'rw'}}
        for field, value in bad_host_configs.items():
            with self.subTest(field=field):
                bad = copy.deepcopy(inspection)
                bad['HostConfig'][field] = value
                with self.assertRaises(ValueError):
                    verify_container(bad, image_id)
        for field, value in [('User', 'root'), ('Hostname', 'host')]:
            bad = copy.deepcopy(inspection)
            bad['Config'][field] = value
            with self.assertRaises(ValueError):
                verify_container(bad, image_id)
        bad = copy.deepcopy(inspection)
        bad['Mounts'] = [{'Type': 'volume', 'Destination': '/data'}]
        with self.assertRaises(ValueError):
            verify_container(bad, image_id)
        self.assertNotIn('--volume', RUNTIME_OPTIONS)
        self.assertNotIn('--privileged', RUNTIME_OPTIONS)
        self.assertEqual(len(SOURCES), 4)

    def test_installed_source_bytes_must_match_all_packages(self):
        packages = {'aw-core': ('aw_cli', 'aw_core', 'aw_datastore', 'aw_transform', 'aw_query'),
                    'aw-client': ('aw_client',), 'aw-server': ('aw_server',)}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            purelib = root / 'venv'
            for repository, names in packages.items():
                for name in names:
                    for parent in (root / repository, purelib):
                        file = parent / name / '__init__.py'
                        file.parent.mkdir(parents=True)
                        file.write_bytes(b'')
            self.assertEqual(verify_installed_sources(root, purelib), 7)
            (purelib / 'aw_client/__init__.py').write_bytes(b'changed')
            with self.assertRaises(ValueError):
                verify_installed_sources(root, purelib)


if __name__ == '__main__':
    unittest.main()
