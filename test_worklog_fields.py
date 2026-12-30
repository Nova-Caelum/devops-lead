"""Every worklog entry this repository writes carries the fields the ops server requires (rule of 2026-12-22).

The rule went live while three scripts here still sent the old shape. The server refused each entry for eight days.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import stale_sweep as sweep
from test_deferred_checks import FakeGh, FakeOps, Tests as Deferred, entry
from test_review_failures import run_block

ROOT = Path(__file__).parent


def problems(args):
    """What the server would refuse. Same limits as ops-server worklog_rules.py."""
    out = []
    words = args.get('bluf', '').split()
    if not 1 <= len(words) <= 7 or not all(re.fullmatch(r"[A-Za-z]+(?:['-][A-Za-z]+)*", w.strip('.,')) for w in words):
        out.append('bluf')
    if not args.get('tasks') or not all(t == 'N/A' or re.fullmatch(r'[A-Z]{3}-\d+', t) for t in args['tasks']):
        out.append('tasks')
    if args.get('entry_kind') != 'bot-receipt':
        out.append('entry_kind')
    if len(args['summary']) > 280:
        out.append('summary')
    return out


def review_step(outcome, facts, ran=True, answer='{"id": "12345678-1234-1234-1234-123456789abc"}'):
    """Run the real workflow step with fake gh and curl. Returns (entry sent, what it wrote to GITHUB_ENV)."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        (root / 'gh').write_text(f"#!/bin/sh\ncase \"$*\" in *mergedAt*) echo '{facts}';; esac\n")
        (root / 'response.json').write_text(json.dumps({'result': {'content': [{'text': answer}]}}))
        (root / 'curl').write_text('#!/bin/sh\nwhile [ $# -gt 0 ]; do [ "$1" = -d ] && printf %s "$2" > "$ROOT/sent.json"; '
                                   'shift; done\ncat "$ROOT/response.json"\n')
        (root / 'sleep').write_text('#!/bin/sh\n')
        for name in ('gh', 'curl', 'sleep'):
            (root / name).chmod(0o755)
        if ran:
            (root / 'claude-execution-output.json').write_text('{}')
        values = {'github.event.pull_request.number': '42', 'github.event.repository.name': 'test-repo',
                  'github.run_id': '1', 'steps.review.outcome': outcome, 'inputs.worklog_project': 'test-project'}
        block = re.sub(r'\$\{\{\s*(.*?)\s*\}\}', lambda m: values[m[1]], run_block('Record review outcome'))
        env = dict(os.environ, PATH=f"{root}{os.pathsep}{os.environ['PATH']}", RUNNER_TEMP=str(root), ROOT=str(root),
                   GITHUB_ENV=str(root / 'env'), OPS_SERVER_TOKEN='offline-test')
        done = subprocess.run(['bash', '-c', block], env=env, capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        sent = json.loads((root / 'sent.json').read_text())['params']['arguments']
        return sent, (root / 'env').read_text() if (root / 'env').exists() else ''


class WorklogFields(unittest.TestCase):
    def test_review_step_says_what_happened(self):
        cases = [
            ('success', 'state=MERGED merged=yes labels=none', True, 'DevOps lead merged a pull request'),
            ('success', 'state=OPEN merged=no labels=escalate-daniel', True, 'DevOps lead escalated a pull request'),
            ('success', 'state=OPEN merged=no labels=none', True, 'DevOps lead reviewed a pull request'),
            ('success', 'state=OPEN merged=no labels=none', False, 'Pull request review skipped, Daniel reviews it'),
            ('failure', 'state=OPEN merged=no labels=none', False, 'Pull request review failed to run'),
        ]
        for outcome, facts, ran, bluf in cases:
            with self.subTest(bluf):
                sent, env = review_step(outcome, facts, ran)
                self.assertEqual((sent['bluf'], problems(sent), env), (bluf, [], ''))

    def test_refused_review_entry_is_flagged_for_telegram(self):
        _, env = review_step('success', 'state=MERGED merged=yes labels=none', answer='bluf is required')
        self.assertIn('WORKLOG_NOT_SAVED=1', env)
        self.assertIn('WORKLOG_NOT_SAVED', run_block('Telegram notify'))

    def test_stale_sweep(self):
        with patch.object(sweep, 'rpc', return_value={'id': '12345678-1234-1234-1234-123456789abc'}) as rpc:
            sweep.post_report({'counts': {}, 'coverage_gaps': [], 'findings': []}, 'fake')
        self.assertEqual(problems(rpc.call_args.args[1]), [])

    def test_deferred_checks_verdict_and_alarm(self):
        ops = FakeOps([])  # no heartbeat raises an alarm; no matching run gives a fail verdict
        Deferred().go([entry()], FakeGh([]), ops)
        self.assertGreaterEqual(len(ops.appended), 2)
        for sent in ops.appended:
            self.assertEqual(problems(sent), [], sent['summary'])

    def test_no_new_writer_without_the_fields(self):
        for path in [*ROOT.glob('scripts/*.py'), *ROOT.glob('.github/workflows/*.yml')]:
            for call in re.finditer(r"""(?:rpc\('append_worklog'|name:"append_worklog")""", path.read_text()):
                payload = path.read_text()[call.start():call.start() + 900]
                for field in ('bluf', 'tasks', 'entry_kind'):
                    self.assertIn(field, payload, f'{path.name}: append_worklog without {field}')


if __name__ == '__main__':
    unittest.main()
