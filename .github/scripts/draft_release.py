"""Plan and refresh one pending draft without changing package versions or tags."""

import argparse
import json
import os
import subprocess
from pathlib import Path

from published_release import releases
from set_release_version import calver, git, next_version, project_version


def tag_version(tag: str) -> str:
    """Drafts and published baselines must use canonical vYYYY.M.PATCH tags."""
    version = tag.removeprefix("v")
    calver(version)
    if tag != f"v{version}":
        raise ValueError("Expected a canonical vYYYY.M.PATCH release tag")
    return version


def snapshot(items: list[dict]) -> list[dict]:
    """Detect intervening publications, draft edits and ownership changes."""
    return sorted(items, key=lambda item: item["id"])


def plan(repository: str) -> dict:
    """Preserve valid manual draft versions; automatically advance only the patch."""
    items = releases(repository)
    drafts = [item for item in items if item["draft"] and not item["prerelease"]]
    if len(drafts) > 1:
        raise ValueError("Multiple pending stable drafts; reconcile them before refreshing")
    published = [item for item in items if not item["draft"] and not item["prerelease"]]
    latest = max(published, key=lambda item: item["published_at"]) if published else None
    if latest:
        tag_version(latest["tag_name"])
    draft = drafts[0] if drafts else None
    tags = git("tag", "--list").splitlines()
    remote_refs = git("ls-remote", "--tags", "origin")
    tags.extend(
        line.split()[1].removeprefix("refs/tags/")
        for line in remote_refs.splitlines() if not line.endswith("^{}")
    )
    reserved = tags + [item["tag_name"] for item in items if item is not draft]
    current = project_version(Path("pyproject.toml").read_text(encoding="utf-8"))
    requested = ""
    if draft:
        selected = tag_version(draft["tag_name"])
        # A stale generated draft can follow publication; an ahead-of-baseline
        # selection (including a manual month/year rollover) belongs to the user.
        if not latest or calver(selected) > calver(tag_version(latest["tag_name"])):
            requested = selected
    version = next_version(current, reserved, requested)
    return {
        "version": version,
        "tag": f"v{version}",
        "name": draft["name"] if draft and requested else f"v{version}",
        "draft_id": draft["id"] if draft else None,
        "from": latest["tag_name"] if latest else git("rev-list", "--max-parents=0", "HEAD").splitlines()[0],
        "sha": git("rev-parse", "HEAD").strip(),
        "snapshot": snapshot(items),
        "remote_refs": remote_refs,
    }


def refresh(repository: str, planned: dict, notes: str) -> None:
    """Recheck the plan before writing only its existing draft or creating one."""
    if not notes.strip():
        raise ValueError("Release Drafter returned empty notes")
    if snapshot(releases(repository)) != planned["snapshot"]:
        raise ValueError("Releases or draft edits changed during drafting; retry on current main")
    if git("ls-remote", "--tags", "origin") != planned["remote_refs"]:
        raise ValueError("Tags changed during drafting; retry on current main")
    # Target the moving main branch so publishing a reviewed draft never selects
    # a stale preparation SHA. The notes themselves were computed at planned.sha.
    payload = {
        "tag_name": planned["tag"], "name": planned["name"], "body": notes,
        "target_commitish": "main",
    }
    release_id = planned["draft_id"]
    if release_id is None:
        payload.update(draft=True, prerelease=False)
    endpoint = f"repos/{repository}/releases"
    if release_id is not None:
        endpoint += f"/{release_id}"
    subprocess.run(
        ["gh", "api", "--method", "POST" if release_id is None else "PATCH", endpoint, "--input", "-"],
        input=json.dumps(payload), text=True, encoding="utf-8", check=True,
    )


def main() -> None:
    """Keep shell inputs fixed and transport user-authored content through JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("plan", "refresh"))
    args = parser.parse_args()
    repository = os.environ["GITHUB_REPOSITORY"]
    path = Path(os.environ["RUNNER_TEMP"]) / "release-draft-plan.json"
    try:
        if args.phase == "plan":
            planned = plan(repository)
            path.write_text(json.dumps(planned), encoding="utf-8")
            with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
                for key in ("version", "tag", "from", "sha"):
                    print(f"{key}={planned[key]}", file=output)
        else:
            refresh(repository, json.loads(path.read_text(encoding="utf-8")), os.environ["DRAFT_NOTES"])
    except ValueError as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
