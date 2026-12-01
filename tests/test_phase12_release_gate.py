"""Phase 12 release-gate test (T-39, final release).

Mirrors the Phase 11 T-39 meta-test
(``tests/test_phase11_performance_security.py::test_t39_...``), which
proves the *Phase 11* acceptance doc. This test proves the *Phase 12*
acceptance doc — the one for the final release — covers T-1..T-39
against the same 125-row v3 traceability matrix. The Phase 11 test
is left as-is: it remains a true statement about Phase 11's doc.
"""

import os
import re

import pytest

MATRIX_PATH = os.path.expanduser(
    "~/workspace/goals/unique-ai-project-completion/files/"
    "master-plan-2-v3-traceability-matrix.md"
)
VERIFY_DIR = os.path.expanduser("~/workspace/.tmp-phase12-verify")


def test_t39_phase12_acceptance_doc_covers_t1_t39_and_matrix_has_125_rows():
    if not os.path.isfile(MATRIX_PATH):
        pytest.skip("v3 traceability matrix file not present in this workspace")
    text = open(MATRIX_PATH, encoding="utf-8").read()
    rows = [line for line in text.splitlines() if re.match(r"\| [A-Z][0-9A-Za-z]*-", line)]
    assert len(rows) == 125, f"matrix has {len(rows)} data rows, expected 125"
    doc_path = os.path.join(VERIFY_DIR, "phase12-acceptance-T1-T39.md")
    assert os.path.isfile(doc_path), "Phase 12 acceptance doc must exist before T-39 can pass"
    doc = open(doc_path, encoding="utf-8").read()
    for n in range(1, 40):
        assert f"## T-{n} " in doc or f"## T-{n}\n" in doc, f"T-{n} missing from Phase 12 acceptance doc"
