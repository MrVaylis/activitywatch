"""Проверка отсутствия workflow-файлов в root и рекурсивных сабмодулях."""

import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], timeout=30)


class NoGithubActionsTest(unittest.TestCase):
    def test_root_and_recursive_submodules_have_no_workflows(self):
        pending = [ROOT]
        findings = []
        while pending:
            repo = pending.pop()
            relative = repo.relative_to(ROOT).as_posix()
            actual_root = Path(git(repo, "rev-parse", "--show-toplevel").decode("utf-8").strip())
            self.assertEqual(actual_root.resolve(), repo.resolve(), f"Не инициализирован: {relative}")
            indexed = git(repo, "ls-files", "-z", "--", ".github/workflows")
            for name in indexed.split(b"\0"):
                if name:
                    findings.append(f"{relative}/{name.decode('utf-8')}")
            directory = repo / ".github" / "workflows"
            findings.extend(str(path.relative_to(ROOT)) for path in directory.rglob("*") if path.is_file())
            for record in git(repo, "ls-files", "--stage", "-z").split(b"\0"):
                if record.startswith(b"160000 "):
                    pending.append(repo / record.split(b"\t", 1)[1].decode("utf-8"))
        self.assertFalse(findings, "Найдены workflow-файлы:\n" + "\n".join(sorted(set(findings))))
