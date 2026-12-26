"""Run the shell step of repo-tests.yml against small throwaway repositories, with npm and pip stubbed."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

WORKFLOW = Path(__file__).parent / '.github/workflows/repo-tests.yml'

# `python3 -m venv DIR` makes a stub venv; every stubbed call is written to the log.
FAKE_NPM = '#!/bin/bash\necho "npm $*" >> "$LOG"\n[ "$1" != test ] || exit "${TEST_RC:-0}"\n'
FAKE_PYTHON = '''#!/bin/bash
mkdir -p "$3/bin"
printf '#!/bin/bash\\necho "pip $*" >> "$LOG"\\n' > "$3/bin/pip"
printf '#!/bin/bash\\necho "python $*" >> "$LOG"\\nexit "${TEST_RC:-0}"\\n' > "$3/bin/python"
chmod +x "$3/bin/pip" "$3/bin/python"
'''


def step_script():
    body = WORKFLOW.read_text().split('- name: Full test suite\n', 1)[1].split('run: |\n', 1)[1]
    return '\n'.join(line[10:] for line in body.splitlines()) + '\n'


class RepoTests(unittest.TestCase):
    def run_step(self, files, test_rc=0):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo, stubs = root / 'repo', root / 'stubs'
            repo.mkdir()
            stubs.mkdir()
            for name, text in {'npm': FAKE_NPM, 'python3': FAKE_PYTHON}.items():
                (stubs / name).write_text(text)
                (stubs / name).chmod(0o755)
            for name, text in files.items():
                (repo / name).parent.mkdir(parents=True, exist_ok=True)
                (repo / name).write_text(text)
            subprocess.run(['git', 'init', '-q', '.'], cwd=repo, check=True)
            subprocess.run(['git', 'add', '-A'], cwd=repo, check=True)
            log = root / 'log'
            log.touch()
            env = dict(os.environ, PATH=f'{stubs}{os.pathsep}{os.environ["PATH"]}', LOG=str(log),
                       RUNNER_TEMP=str(root), TEST_RC=str(test_rc))
            result = subprocess.run(['bash', '-c', step_script()], cwd=repo, env=env, capture_output=True,
                                    text=True, timeout=60)
            return result.returncode, result.stdout, log.read_text()

    def test_no_test_files_passes_and_says_so(self):
        rc, out, log = self.run_step({'README.md': 'x'})
        self.assertEqual((rc, log), (0, ''), out)
        self.assertIn('nothing to run', out)

    def test_the_repos_own_script_is_the_whole_answer(self):
        rc, out, log = self.run_step({'scripts/test.sh': 'echo own >> "$LOG"', 'tests/test_a.py': ''})
        self.assertEqual((rc, log), (0, 'own\n'), out)

    def test_a_failing_own_script_fails(self):
        self.assertEqual(self.run_step({'scripts/test.sh': 'exit 3'})[0], 3)

    def test_node_with_a_lock_file(self):
        rc, out, log = self.run_step({'package.json': '{"scripts":{"test":"x"}}', 'package-lock.json': '{}',
                                      'tests/a.test.mjs': ''})
        self.assertEqual((rc, log), (0, 'npm ci --no-audit --no-fund\nnpm test\n'), out)

    def test_a_failing_npm_test_fails(self):
        self.assertNotEqual(self.run_step({'package.json': '{"scripts":{"test":"x"}}', 'a.test.ts': ''}, test_rc=1)[0], 0)

    def test_node_test_files_that_nothing_runs_fail(self):
        for manifest in ({}, {'package.json': '{}'}):
            rc, out, log = self.run_step({'tests/a.test.mjs': '', **manifest})
            self.assertEqual((rc, log), (1, ''), out)
            self.assertIn('no test script', out)

    def test_python_without_a_manifest(self):
        rc, out, log = self.run_step({'tests/test_a.py': ''})
        self.assertEqual((rc, log), (0, 'pip install -q pytest\npython -m pytest\n'), out)

    def test_an_installable_python_project_is_installed(self):
        rc, out, log = self.run_step({'tests/test_a.py': '', 'pyproject.toml': '[build-system]\n'})
        self.assertEqual(rc, 0, out)
        self.assertIn('pip install -q -e .[dev]\n', log)

    def test_a_failing_pytest_fails(self):
        self.assertNotEqual(self.run_step({'tests/test_a.py': ''}, test_rc=1)[0], 0)

    def test_both_stacks_run(self):
        rc, out, log = self.run_step({'package.json': '{"scripts":{"test":"x"}}', 'a.test.js': '', 'test_a.py': ''})
        self.assertEqual(rc, 0, out)
        self.assertIn('npm test\n', log)
        self.assertIn('python -m pytest\n', log)


if __name__ == '__main__':
    unittest.main()
