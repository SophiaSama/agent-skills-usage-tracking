"""Reversible archiving, deletion, and restoration for personal and project skill copies."""

from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from tracker import inventory, report, store
from tracker.inventory import SkillCopy

REMOVABLE_SOURCES = frozenset({"personal", "project"})
_SAFE_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")


class BlockedSourceError(ValueError):
    """Raised when attempting to remove a skill copy from a protected source."""


class AmbiguousArchiveError(ValueError):
    """Raised when a restore target matches multiple archived entries."""


@dataclass(frozen=True)
class ArchiveEntry:
    archive_id: str
    skill: str
    original_path: str
    skill_md_path: str
    source: str
    agents: tuple[str, ...]
    archived_at: str
    reason: str
    digest: str | None
    is_symlink: bool
    symlink_target: str | None

    def to_dict(self) -> dict:
        return {
            "archive_id": self.archive_id,
            "skill": self.skill,
            "original_path": self.original_path,
            "skill_md_path": self.skill_md_path,
            "source": self.source,
            "agents": list(self.agents),
            "archived_at": self.archived_at,
            "reason": self.reason,
            "digest": self.digest,
            "is_symlink": self.is_symlink,
            "symlink_target": self.symlink_target,
        }

    @classmethod
    def from_dict(cls, data: dict) -> ArchiveEntry:
        raw_agents = data.get("agents")
        agents = tuple(str(a) for a in raw_agents) if isinstance(raw_agents, list) else ("copilot",)
        return cls(
            archive_id=str(data["archive_id"]),
            skill=str(data["skill"]),
            original_path=str(data["original_path"]),
            skill_md_path=str(data.get("skill_md_path") or ""),
            source=str(data.get("source") or ""),
            agents=agents,
            archived_at=str(data.get("archived_at") or ""),
            reason=str(data.get("reason") or ""),
            digest=data.get("digest") if isinstance(data.get("digest"), str) else None,
            is_symlink=bool(data.get("is_symlink", False)),
            symlink_target=data.get("symlink_target") if isinstance(data.get("symlink_target"), str) else None,
        )


@dataclass(frozen=True)
class RemovalAction:
    skill: str
    copy: SkillCopy
    mode: str
    reasons: tuple[str, ...]
    is_symlink: bool
    symlink_target: str | None


def is_removable_source(source: str) -> bool:
    return source in REMOVABLE_SOURCES


def is_removable_copy(copy: SkillCopy) -> bool:
    return is_removable_source(getattr(copy, "source", ""))


def skill_copy_dir(copy: SkillCopy) -> Path:
    return Path(copy.path).parent


def is_fresh_low_benefit(row: report.Row) -> bool:
    ev = row.eval_summary
    if ev is None:
        return False
    u = row.usefulness_score
    if u is not None:
        if getattr(u, "stale", False) or getattr(u, "eval_status", "") != "evaluated":
            return False
    delta = ev.get("benefit_delta")
    rate = ev.get("with_skill_rate")
    if delta is not None:
        return float(delta) <= 0.0
    if rate is not None:
        return float(rate) < 0.5
    return False


def cleanup_reasons(row: report.Row, enough: bool, low_followthrough: bool = False) -> list[str]:
    reasons: list[str] = []
    if row.total == 0 and bool(row.copies) and enough:
        reasons.append("review-candidate")
    if is_fresh_low_benefit(row):
        reasons.append("low-benefit")
    if low_followthrough:
        reasons.append("low-followthrough")
    return reasons


def is_cleanup_candidate(row: report.Row, enough: bool, low_followthrough: bool = False) -> bool:
    return bool(cleanup_reasons(row, enough, low_followthrough=low_followthrough)) and any(
        is_removable_copy(c) for c in row.copies
    )


def _validate_removable_dir(copy: SkillCopy) -> Path:
    if not is_removable_copy(copy):
        raise BlockedSourceError(
            f"Cannot remove '{copy.name}' from protected source '{copy.source}'; "
            "uninstall via its owning agent or plugin."
        )
    skill_dir = skill_copy_dir(copy)
    is_link = skill_dir.is_symlink()
    if not is_link and not skill_dir.exists():
        raise FileNotFoundError(f"Skill directory does not exist: {skill_dir}")
    if skill_dir == skill_dir.parent or skill_dir.name.lower() == "skills":
        raise ValueError(f"Refusing to remove unsafe directory path: {skill_dir}")
    if not is_link and not (skill_dir / "SKILL.md").is_file():
        raise FileNotFoundError(f"Expected SKILL.md inside {skill_dir}")
    return skill_dir


def _unique_archive_id(base_archive: Path, skill_name: str, stamp: datetime) -> str:
    ts_slug = stamp.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    safe_name = _SAFE_SLUG_RE.sub("-", skill_name.strip()).strip("-") or "skill"
    candidate = f"{ts_slug}-{safe_name}"
    if not (base_archive / candidate).exists():
        return candidate
    suffix = 2
    while (base_archive / f"{candidate}-{suffix}").exists():
        suffix += 1
    return f"{candidate}-{suffix}"


def archive_copy(
    copy: SkillCopy,
    archive_dir: Path | None = None,
    *,
    reason: str = "",
    now: datetime | None = None,
) -> ArchiveEntry:
    skill_dir = _validate_removable_dir(copy)
    base_archive = archive_dir or store.default_archive_dir()
    stamp = now or datetime.now(timezone.utc)
    is_link = skill_dir.is_symlink()
    symlink_target = os.readlink(skill_dir) if is_link else None
    digest = inventory.copy_content_digest(copy)

    base_archive.mkdir(parents=True, exist_ok=True)
    archive_id = _unique_archive_id(base_archive, copy.name, stamp)
    entry_dir = base_archive / archive_id
    entry_dir.mkdir(parents=True, exist_ok=True)

    if is_link:
        skill_dir.unlink()
    else:
        shutil.move(str(skill_dir), str(entry_dir / "skill"))

    entry = ArchiveEntry(
        archive_id=archive_id,
        skill=copy.name,
        original_path=os.path.normpath(str(skill_dir)),
        skill_md_path=os.path.normpath(str(copy.path)),
        source=copy.source,
        agents=tuple(getattr(copy, "agents", ("copilot",))),
        archived_at=stamp.astimezone(timezone.utc).isoformat(),
        reason=reason,
        digest=digest,
        is_symlink=is_link,
        symlink_target=symlink_target,
    )
    (entry_dir / "manifest.json").write_text(
        json.dumps(entry.to_dict(), indent=2) + "\n",
        encoding="utf-8",
    )
    return entry


def delete_copy(copy: SkillCopy) -> dict:
    skill_dir = _validate_removable_dir(copy)
    is_link = skill_dir.is_symlink()
    if is_link:
        skill_dir.unlink()
    else:
        shutil.rmtree(skill_dir)
    return {
        "skill": copy.name,
        "path": os.path.normpath(str(skill_dir)),
        "source": copy.source,
        "is_symlink": is_link,
    }


def list_archives(archive_dir: Path | None = None) -> list[ArchiveEntry]:
    base_archive = archive_dir or store.default_archive_dir()
    if not base_archive.is_dir():
        return []
    entries: list[ArchiveEntry] = []
    for entry_dir in sorted(base_archive.iterdir()):
        manifest = entry_dir / "manifest.json"
        if not entry_dir.is_dir() or not manifest.is_file():
            continue
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or "archive_id" not in data or "original_path" not in data:
            continue
        entries.append(ArchiveEntry.from_dict(data))
    entries.sort(key=lambda e: (e.archived_at, e.archive_id), reverse=True)
    return entries


def restore_archive(target: str, archive_dir: Path | None = None, *, force: bool = False) -> ArchiveEntry:
    base_archive = archive_dir or store.default_archive_dir()
    entries = list_archives(base_archive)
    exact = [e for e in entries if e.archive_id == target]
    if len(exact) == 1:
        entry = exact[0]
    else:
        matches = [e for e in entries if e.skill.lower() == target.lower()]
        if not matches:
            raise FileNotFoundError(f"No archived skill copy matches '{target}'.")
        if len(matches) > 1:
            ids = ", ".join(m.archive_id for m in matches)
            raise AmbiguousArchiveError(
                f"Multiple archived entries match '{target}' ({ids}); specify an archive ID."
            )
        entry = matches[0]

    entry_dir = base_archive / entry.archive_id
    dest = Path(entry.original_path)
    if dest.is_symlink() or dest.exists():
        if not force:
            raise FileExistsError(f"Destination already exists: {dest} (pass --force to overwrite)")
        if dest.is_symlink() or dest.is_file():
            dest.unlink()
        else:
            shutil.rmtree(dest)

    dest.parent.mkdir(parents=True, exist_ok=True)
    if entry.is_symlink:
        if not entry.symlink_target:
            raise ValueError(f"Archived symlink entry '{entry.archive_id}' is missing symlink_target.")
        os.symlink(entry.symlink_target, dest)
    else:
        payload_dir = entry_dir / "skill"
        if not payload_dir.exists():
            raise FileNotFoundError(f"Archived payload directory is missing: {payload_dir}")
        shutil.move(str(payload_dir), str(dest))

    shutil.rmtree(entry_dir)
    return entry


def resolve_skill_copies(
    skill_names: list[str],
    copies: list[SkillCopy],
    *,
    source_filter: str | None = None,
) -> tuple[dict[str, list[SkillCopy]], dict[str, list[SkillCopy]], list[str]]:
    """Partition requested skill names into eligible copies, blocked copies, and missing names."""
    eligible_by_skill: dict[str, list[SkillCopy]] = {}
    blocked_by_skill: dict[str, list[SkillCopy]] = {}
    missing_skills: list[str] = []

    seen: set[str] = set()
    for raw_name in skill_names:
        key = raw_name.lower()
        if key in seen:
            continue
        seen.add(key)
        matching = [c for c in copies if c.name.lower() == key]
        if not matching:
            missing_skills.append(raw_name)
            continue
        canonical = matching[0].name
        removable = [c for c in matching if is_removable_copy(c)]
        blocked = [c for c in matching if not is_removable_copy(c)]
        if source_filter is not None:
            removable = [c for c in removable if c.source == source_filter]
        if removable:
            eligible_by_skill[canonical] = removable
        if blocked:
            blocked_by_skill[canonical] = blocked
        if not removable and not blocked:
            missing_skills.append(raw_name)
    return eligible_by_skill, blocked_by_skill, missing_skills
