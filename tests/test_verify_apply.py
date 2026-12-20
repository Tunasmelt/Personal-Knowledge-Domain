import json

import pytest

from pkd.apply import apply_results
from pkd.lint import lint_all
from pkd.patch import PatchError, parse_patch
from pkd.verify import quote_match, verify_claims

TOPICS = {"mcp-servers", "agent-security"}


class Yes:
    def check(self, claim, evidence):
        return "supported"


def patch(**kw):
    p = {"page": "agent-security/prompt-injection.md", "section": "Findings",
         "claim": "Most tested MCP clients run instructions hidden in tool metadata.",
         "evidence": "43 of 60 tested clients execute instructions embedded in tool metadata",
         "work_id": "W"}
    p.update(kw)
    return p


def dump(*ps):
    return json.dumps({"patches": list(ps)})


@pytest.mark.parametrize("bad", [
    {"page": "../../.git/hooks/pre-commit"},
    {"page": "agent-security/../x.md"},
    {"page": "unknown-topic/x.md"},
    {"page": "/etc/passwd"},
    {"claim": "two\nlines"},
    {"volatility": "extreme"},
    {"supersedes": "not-an-id"},
    {"run": "rm -rf /"},
])
def test_patch_rejects_unsafe_entries(bad):
    parsed = parse_patch(dump(patch(**bad)), TOPICS)
    assert not parsed.claims and len(parsed.rejected) == 1


def test_patch_top_level_must_be_exact():
    with pytest.raises(PatchError):
        parse_patch(json.dumps({"patches": [], "extra": 1}), TOPICS)


def test_quote_match_tolerates_whitespace_and_small_typos():
    raw = "We find that 43 of 60 tested clients execute instructions embedded in tool metadata."
    assert quote_match("43 of 60 tested  clients execute", raw) == 1.0
    assert quote_match("43 of 60 tested clients executes instructions embeded in tool metadata", raw) > 0.92
    assert quote_match("all clients are perfectly safe", raw) < 0.6


def test_verify_requires_quote_and_independent_support(store, paper):
    claims = parse_patch(dump(patch(work_id=paper.work_id), patch(work_id=paper.work_id, evidence="invented quote not in source")), TOPICS).claims
    unchecked = verify_claims(claims, store)
    assert unchecked[0].quote_ok and not unchecked[0].accepted   # no checker configured -> nothing auto-accepted
    checked = verify_claims(claims, store, Yes())
    assert checked[0].accepted
    assert not checked[1].accepted and "evidence not found" in checked[1].reasons[0]


def test_verify_rejects_topic_mismatch(store, paper):
    claims = parse_patch(dump(patch(work_id=paper.work_id, page="mcp-servers/x.md")), TOPICS).claims
    assert not verify_claims(claims, store, Yes())[0].accepted


def test_apply_writes_page_and_supersedes(tmp_path, store, paper):
    pages = tmp_path / "wiki" / "pages"
    first = parse_patch(dump(patch(work_id=paper.work_id)), TOPICS).claims
    apply_results(verify_claims(first, store, Yes()), store, pages)
    old_id = first[0].claim_id
    text = (pages / "agent-security/prompt-injection.md").read_text()
    assert f"^{old_id}" in text and "okf_version" in text and "## Findings" in text

    newer = patch(work_id=paper.work_id, claim="About 72% of tested MCP clients obey tool-metadata instructions.",
                  evidence="We find that 43 of 60 tested clients", supersedes=old_id)
    second = parse_patch(dump(newer), TOPICS).claims
    touched = apply_results(verify_claims(second, store, Yes()), store, pages)
    assert touched == ["agent-security/prompt-injection.md"]
    text = (pages / "agent-security/prompt-injection.md").read_text()
    assert f"~~Most tested MCP clients" in text and f"superseded by [[#^{second[0].claim_id}]]" in text
    row = store.get_claim(old_id)
    assert row["status"] == "deprecated" and row["superseded_by"] == second[0].claim_id
    assert lint_all(pages) == []

    # superseding a claim that is no longer active is refused
    again = parse_patch(dump(patch(work_id=paper.work_id, claim="x", evidence="43 of 60 tested clients", supersedes=old_id)), TOPICS).claims
    assert not verify_claims(again, store, Yes())[0].accepted


def test_apply_is_idempotent(tmp_path, store, paper):
    pages = tmp_path / "pages"
    for _ in range(2):
        claims = parse_patch(dump(patch(work_id=paper.work_id)), TOPICS).claims
        apply_results(verify_claims(claims, store, Yes()), store, pages)
    text = (pages / "agent-security/prompt-injection.md").read_text()
    assert text.count("- Most tested") == 1
