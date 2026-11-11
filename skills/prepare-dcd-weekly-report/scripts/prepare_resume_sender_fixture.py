"""Independent QA fixture only; original run and archived evidence are read-only."""
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ARCHIVE = Path(os.environ.get('WEEKLY_REPLAY_FIXTURE', str(Path(__file__).parent / 'private-replay-not-bundled')))
ROOT = Path(os.environ.get('WEEKLY_QA_OUTPUT_DIR', tempfile.gettempdir()))

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def save(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')

root = Path(tempfile.mkdtemp(prefix='cli-fixture-', dir=ROOT))
state = root / 'execution-state.json'
shutil.copy2(ARCHIVE / state.name, state)
shutil.copy2(ARCHIVE / (state.name + '.runtime.json'), str(state) + '.runtime.json')
original = json.loads(state.read_text())
identity = original['run_identity']
binding = {'actor_id': 'independent-qa-simulated-controller', 'session_id': 'qa-fixture-session',
           'tab_id': 'qa-fixture-tab', 'document_url': identity['report_url']}
target = json.loads((ARCHIVE / 'final-reloaded-w3-dom.json').read_text())
source = json.loads((ARCHIVE / 'source-w2-complete-dom.json').read_text())
for block in source:
    block['id'] = str(int(block['id']) + 10000)
    block['html'] = re.sub(r'(data-(?:block|zone)-id=")(\d+)(")',
        lambda m: m[1] + str(int(m[2]) + 10000) + m[3], block['html'])
snapshot_path = root / 'simulated-fresh-snapshot.json'
snapshot = {'schema': 'weekly-browser-snapshot.v1', **binding, 'owner': identity['owner'],
            'observed_at': datetime.now(timezone.utc).isoformat(),
            'evidence_ref': 'fixture://independent-QA-archived-DOM-not-live',
            'complete_document': True, 'blocks': target + source}
save(snapshot_path, snapshot)
continuation = root / 'continuation.json'
save(continuation, {'identity': {'owner': identity['owner'], 'report_url': identity['report_url'],
                               'period': identity['target_period']},
                    'workflow_authorized': True, 'authorization_ref': 'fixture://QA-only', 'issues': []})
desc = lambda p: {'path': str(p), 'sha256': sha(p)}
review = {'schema': 'weekly-binding-rebase.v1', 'expected_state_sha256': sha(state),
          'previous_transition_sha256': None, 'decision_ref': 'fixture://independent-QA-review',
          'audit_ref': 'fixture://saved-old-audit', 'baseline_provenance_ref': 'fixture://archived-copy',
          'baseline_target': desc(ARCHIVE / 'copied-w3-dom.json'),
          'baseline_source': desc(ARCHIVE / 'source-w2-complete-dom.json'),
          'fresh_snapshot': desc(snapshot_path), 'from_binding': None, 'to_binding': binding,
          'settlement': {'write_call_settled': True, 'write_outcome_audited': True,
                         'additional_write_performed': False, 'old_controller_quiesced': True,
                         'ownership_conflict': False, 'evidence_ref': 'fixture://settled-old-calls'}}
save(root / 'review.json', review)
print(json.dumps({'root': str(root), 'statePath': str(state), 'continuationPath': str(continuation),
                  'snapshotPath': str(snapshot_path), 'reviewPath': str(root / 'review.json'),
                  'archive_state_sha256': sha(ARCHIVE / state.name)}, ensure_ascii=False))
