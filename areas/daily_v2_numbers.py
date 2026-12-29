"""Shared hook for the separately implemented morning_numbers package.

Order is fixed: build(evidence) -> verify_payload(payload, numbers) -> only
when that returns no mismatches: write_package(numbers, path).  A missing
module is reported as unavailable so this branch can be tested before the
sibling module lands; a present module is always enforced.
"""
from __future__ import annotations

import hashlib
import importlib
import json
from pathlib import Path


def _package_digest(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def run_hook(evidence: dict, payload: dict, paths, *, module=None) -> dict:
    """Run the morning-numbers hook; write packages only after verification."""
    if module is None:
        try:
            module = importlib.import_module('morning_numbers')
        except ImportError:
            return {'status': 'unavailable', 'reason': 'morning_numbers module not installed'}
    if (not isinstance(evidence, dict) or not isinstance(evidence.get('session'), dict)
            or '^GSPC' not in evidence['session']):
        return {'status': 'skipped', 'reason': 'evidence has no session closes'}
    numbers = module.build(evidence)
    mismatches = module.verify_payload(payload, numbers)
    if mismatches is None:
        mismatches = []
    if not isinstance(mismatches, (list, tuple)):
        raise ValueError('morning_numbers.verify_payload must return a list')
    mismatches = [str(item) for item in mismatches]
    if mismatches:
        return {'status': 'failed', 'mismatches': mismatches}
    if isinstance(paths, (str, Path)):
        paths = [paths]
    written = []
    for path in paths:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        module.write_package(numbers, target)
        written.append({'path': str(target), 'sha256': _package_digest(target)})
    return {'status': 'verified', 'written': written, 'mismatches': []}


def verify_payload_file(evidence_path: Path, payload_path: Path, paths, *, module=None) -> dict:
    evidence = json.loads(Path(evidence_path).read_bytes())
    payload = json.loads(Path(payload_path).read_bytes())
    return run_hook(evidence, payload, paths, module=module)
