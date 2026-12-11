"""The fictional calibration examples are versioned, not claimed as results."""
import json
from pathlib import Path

LABELS = ('present', 'absent', 'not_assessable')


def test_frustration_acceptance_corpus_has_independent_labels_and_no_measured_claim():
    data = json.loads(Path('tests/judge/frustration_cases.json').read_text())
    from worker.frustration import VERSION
    assert data['classifier_version'] == VERSION
    assert 'not measured' in data['status']
    assert len(data['cases']) >= 8
    assert len({case['id'] for case in data['cases']}) == len(data['cases'])
    flags = set(data['flags'])
    for case in data['cases']:
        # Every turn is wording a person typed: there is no role to carry,
        # because nothing Copilot said is stored. A turn that arrived as
        # ["response", "..."] would be a case written for the old definition.
        assert case['turns'] and all(isinstance(t, str) and t.strip() for t in case['turns']), case['id']
        for key in ('frustration', 'correction'):
            assert case[key] in LABELS, case['id']
        assert set(case.get('flags') or ()) <= flags, case['id']
        # A single prompt has nothing before it, so "no corrective instruction"
        # is not a finding anybody could have made about it.
        if len(case['turns']) == 1:
            assert case['correction'] == 'not_assessable', case['id']
        if case['correction'] == 'present':
            assert len(case['turns']) >= 2, case['id']
    assert any(c['frustration'] == c['correction'] == 'present' for c in data['cases'])
    # The two findings are independent, and the set has to be able to show it:
    # a repeated request with no complaint in it, and a complaint with no
    # repeated request behind it.
    assert any(c['frustration'] == 'absent' and c['correction'] == 'present' for c in data['cases'])
    assert any(c['frustration'] == 'present' and c['correction'] != 'present' for c in data['cases'])
    # And it has to separate a repeat from a genuinely new requirement, or it
    # would pass a classifier that called every follow-up a correction.
    assert sum(c['correction'] == 'absent' for c in data['cases']) >= 3


def test_firm_corrections_are_not_frustration_but_explicit_complaints_are():
    data = json.loads(Path('tests/judge/frustration_cases.json').read_text())
    cases = {case['id']: case for case in data['cases']}
    for name in ('spelling-correction', 'five-bullets', 'truncated-earlier-request'):
        assert cases[name]['frustration'] == 'absent'
    assert cases['spelling-correction']['correction'] == 'present'
    assert cases['five-bullets']['correction'] == 'present'
    assert cases['truncated-earlier-request']['correction'] == 'not_assessable'
    assert cases['both-signals']['frustration'] == 'present'
    assert cases['both-signals']['correction'] == 'present'


def test_shipping_instructions_match_the_calibrated_boundary_version():
    import hashlib
    from worker.frustration import SYSTEM_PROMPT, VERSION

    assert VERSION == 'frustration-3'
    assert hashlib.sha256(SYSTEM_PROMPT.encode()).hexdigest() == (
        '29533a6e8d135e2cd2b383a4c8378c8c4825ddbdbd98100efea99e677c40f7f8'
    )
