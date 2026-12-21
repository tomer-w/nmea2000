"""Pending drafts must not bump source or override a user's valid CalVer choice."""

import copy
import json
import runpy
import subprocess
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
ROOT = SCRIPTS.parents[1]
PROJECT = '[project]\nname = "nmea2000"\nversion = "2026.11.6"\n'


@pytest.fixture(name="drafting")
def fixture_drafting(tmp_path, monkeypatch):
    """Mock GitHub reads/writes; no real release or tag may be mutated by tests."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.syspath_prepend(str(SCRIPTS))
    script = runpy.run_path(str(SCRIPTS / "draft_release.py"))
    api = script["plan"].__globals__
    Path("pyproject.toml").write_text(PROJECT, encoding="utf-8")
    live = [{
        "id": 1, "tag_name": "v2026.12.0", "name": "Decorated release 🌈",
        "draft": False, "prerelease": False, "published_at": "2026-12-21T19:29:31Z",
    }]
    tags = ["v2026.11.6", "v2026.12.0"]
    calls = []

    def git(*args):
        if args == ("tag", "--list"):
            return "\n".join(tags)
        if args == ("ls-remote", "--tags", "origin"):
            return "\n".join(f"tag-sha\trefs/tags/{tag}" for tag in tags)
        if args == ("rev-parse", "HEAD"):
            return "checked-main-sha\n"
        if args == ("rev-list", "--max-parents=0", "HEAD"):
            return "root-sha\n"
        raise AssertionError(f"Drafting must not mutate Git: {args}")

    def write(command, **kwargs):
        payload = json.loads(kwargs["input"])
        calls.append((command, payload))
        if command[3] == "POST":
            live.append({**payload, "id": 2, "published_at": None})
        else:
            release_id = int(command[4].rsplit("/", 1)[1])
            next(item for item in live if item["id"] == release_id).update(payload)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setitem(api, "releases", lambda repository: copy.deepcopy(live))
    monkeypatch.setitem(api, "git", git)
    monkeypatch.setattr(subprocess, "run", write)
    return script, live, tags, calls


def draft(live, version="2027.1.0", name="Manual month selection 🌈"):
    """A deliberate version change lives in the draft tag, not its display title."""
    live.append({
        "id": 2, "tag_name": f"v{version}", "name": name, "body": "Existing notes",
        "draft": True, "prerelease": False, "published_at": None,
    })


def test_patch_only_draft_after_publication_and_retry_without_source_bump(drafting):
    """A bot publication push needs no follow-up push event to create the next draft."""
    script, live, _, calls = drafting
    planned = script["plan"]("owner/repo")
    assert planned["version"] == "2026.12.1"
    assert planned["from"] == "v2026.12.0"
    script["refresh"]("owner/repo", planned, "Merged changes")
    retry = script["plan"]("owner/repo")
    assert retry["version"] == planned["version"]
    script["refresh"]("owner/repo", retry, "Merged changes plus next PR")
    assert [command[3] for command, _ in calls] == ["POST", "PATCH"]
    assert len([item for item in live if item["draft"]]) == 1
    assert live[-1]["target_commitish"] == "main"
    assert Path("pyproject.toml").read_text(encoding="utf-8") == PROJECT
    assert live[0]["name"] == "Decorated release 🌈"


@pytest.mark.parametrize("version", ["2026.12.3", "2027.1.0"])
def test_manual_draft_version_and_title_survive_merge_refresh(drafting, version):
    """Keep the draft's manual tag and display name independent of source version."""
    script, live, _, calls = drafting
    draft(live, version)
    planned = script["plan"]("owner/repo")
    assert planned["version"] == version
    script["refresh"]("owner/repo", planned, "Merged changes")
    assert calls[0][1]["tag_name"] == f"v{version}"
    assert calls[0][1]["name"] == "Manual month selection 🌈"
    assert "draft" not in calls[0][1]
    assert Path("pyproject.toml").read_text(encoding="utf-8") == PROJECT


def test_latest_published_baseline_uses_publication_time_not_api_order(drafting):
    """A historical API entry must not replace the latest published baseline."""
    script, live, _, _ = drafting
    live.insert(0, {**live[0], "id": 3, "tag_name": "v2026.11.6", "published_at": "2026-11-30T15:52:27Z"})
    assert script["plan"]("owner/repo")["from"] == "v2026.12.0"


def test_stale_draft_advances_patch_but_preserves_newer_source_selection(drafting):
    """Refresh stale automatic drafts without suppressing a manual source rollover."""
    script, live, _, _ = drafting
    draft(live, "2026.11.7")
    assert script["plan"]("owner/repo")["version"] == "2026.12.1"
    Path("pyproject.toml").write_text(PROJECT.replace("2026.11.6", "2027.2.0"), encoding="utf-8")
    assert script["plan"]("owner/repo")["version"] == "2027.2.0"


@pytest.mark.parametrize("change", ["edit", "publish", "new-release", "tag"])
def test_intervening_edit_or_publication_fails_before_writing(drafting, change):
    """A stale plan never writes over a newly published release or manual edit."""
    script, live, tags, calls = drafting
    draft(live)
    planned = script["plan"]("owner/repo")
    if change == "edit":
        live[-1]["name"] = "User editing"
    elif change == "publish":
        live[-1].update(draft=False, published_at="2027-01-01T10:00:00Z")
    elif change == "new-release":
        live.append({**live[0], "id": 3, "tag_name": "v2027.1.0"})
    else:
        tags.append("v2027.1.0")
    with pytest.raises(ValueError, match="changed"):
        script["refresh"]("owner/repo", planned, "Generated notes")
    assert not calls


def test_duplicate_drafts_and_invalid_manual_version_fail_closed(drafting):
    """Ambiguous draft ownership and malformed versions require manual resolution."""
    script, live, _, calls = drafting
    draft(live, "2027.01.0")
    with pytest.raises(ValueError, match="canonical"):
        script["plan"]("owner/repo")
    live[-1]["tag_name"] = "v2027.1.0"
    live.append({**live[-1], "id": 3})
    with pytest.raises(ValueError, match="Multiple"):
        script["plan"]("owner/repo")
    assert not calls


def test_empty_notes_and_api_failure_are_not_success(drafting, monkeypatch):
    """Neither note generation nor release-list failure may produce a write."""
    script, _, _, calls = drafting
    planned = script["plan"]("owner/repo")
    with pytest.raises(ValueError, match="empty"):
        script["refresh"]("owner/repo", planned, "")
    assert not calls

    def unavailable(repository):
        raise RuntimeError("API unavailable")

    monkeypatch.setitem(script["plan"].__globals__, "releases", unavailable)
    with pytest.raises(RuntimeError, match="unavailable"):
        script["plan"]("owner/repo")
    with pytest.raises(RuntimeError, match="unavailable"):
        script["refresh"]("owner/repo", planned, "Generated notes")
    assert not calls


def test_draft_write_failure_propagates(drafting, monkeypatch):
    """Permission and API errors must fail the workflow instead of claiming success."""
    script, _, _, _ = drafting
    planned = script["plan"]("owner/repo")

    def denied(command, **kwargs):
        assert kwargs["check"] is True
        raise subprocess.CalledProcessError(403, command)

    monkeypatch.setattr(subprocess, "run", denied)
    with pytest.raises(subprocess.CalledProcessError):
        script["refresh"]("owner/repo", planned, "Generated notes")


def test_manual_draft_cannot_reuse_a_real_tag(drafting):
    """Reserve remote tag names even when they have no published release."""
    script, live, tags, _ = drafting
    draft(live, "2027.1.0")
    tags.append("v2027.1.0")
    with pytest.raises(ValueError, match="reuse"):
        script["plan"]("owner/repo")


def test_bootstrap_without_published_release(drafting):
    """The first pending draft reuses an unpublished source version without bumping."""
    script, live, tags, calls = drafting
    live.clear()
    tags.clear()
    planned = script["plan"]("owner/repo")
    assert planned["version"] == "2026.11.6"
    assert planned["from"] == "root-sha"
    script["refresh"]("owner/repo", planned, "Initial release")
    assert calls[0][1]["draft"] is True


def test_source_and_publication_share_serial_drafting_without_package_writes():
    """Bot pushes are suppressed, so publication explicitly calls the same workflow."""
    workflow = (ROOT / ".github" / "workflows" / "release-drafter.yml").read_text(encoding="utf-8")
    assert "push:" in workflow and "branches: [main]" in workflow
    assert "workflow_call:" in workflow
    assert "group: calver-pending-draft" in workflow and "cancel-in-progress: false" in workflow
    assert "dry-run: true" in workflow
    assert "from: ${{ steps.candidate.outputs.from }}" in workflow
    assert "version: ${{ steps.candidate.outputs.version }}" in workflow
    assert "tag: ${{ steps.candidate.outputs.tag }}" in workflow
    assert "git push" not in workflow and "published_release.py prepare" not in workflow
    publish = (ROOT / ".github" / "workflows" / "python-publish.yml").read_text(encoding="utf-8")
    assert "uses: ./.github/workflows/release-drafter.yml" in publish
    assert "if: always()" in publish
    assert "needs: [prepare, pypi-publish]" in publish
