from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import time
from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from tracker import store
from tracker.inventory import SkillCopy

_FRONTMATTER_RE = re.compile(r"\A---\s*\r?\n(.*?)\r?\n---(?:\r?\n|\Z)", re.DOTALL)
_MD_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#\s]+)(?:#[^)]*)?\)")
_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*\r?\n(.*?)\r?\n```", re.DOTALL)

RunnerFn = Callable[[str, Path, str | None], str]
JudgeFn = Callable[[str, list[str], str], tuple[bool, str]]

RIGOR_POINTS = 30.0
RIGOR_STEP = 10.0
EFFICACY_POINTS = 50.0
EFFICACY_PASS_POINTS = 30.0
EFFICACY_LIFT_POINTS = 20.0
LIFT_FULL_DELTA = 0.25
USAGE_POINTS = 20.0
USAGE_FULL_SESSIONS = 10
USAGE_DAYS = 30
TIERS = (
    (90.0, "S"),
    (75.0, "A"),
    (50.0, "B"),
    (25.0, "C"),
    (0.0, "D"),
)
NUDGE_MISSING = "add evals/evals.json"
NUDGE_NOT_RUN = "run eval to unlock score"
NUDGE_STALE = "re-run eval (evals changed)"
NUDGE_INVALID = "fix evals.json validation errors"

VALID_ASSERTION_TYPES = frozenset(
    {
        "contains",
        "not_contains",
        "regex",
        "file_exists",
        "file_contains",
        "json_valid",
        "command",
    }
)

DEFAULT_CLI_RUNNERS: dict[str, list[str]] = {
    "claude": ["claude", "-p", "{prompt}"],
    "codex": ["codex", "exec", "{prompt}"],
    "copilot": ["copilot", "-p", "{prompt}"],
    "antigravity": ["gemini", "-p", "{prompt}"],
    "gemini": ["gemini", "-p", "{prompt}"],
    "pi": ["pi", "-p", "{prompt}"],
    "hermes": ["hermes", "-p", "{prompt}"],
}


@dataclass
class LintResult:
    skill: str
    path: str
    ok: bool
    issues: list[str] = field(default_factory=list)
    has_provider_evals: bool = False
    eval_issues: list[str] = field(default_factory=list)


@dataclass
class EvalCase:
    case_id: str
    prompt: str
    expected_output: str = ""
    assertions: list[dict] = field(default_factory=list)
    expectations: list[str] = field(default_factory=list)
    files: dict[str, str] = field(default_factory=dict)
    should_trigger: bool | None = None


@dataclass
class ArmOutcome:
    passed: bool
    checks_passed: int
    checks_total: int
    details: list[str] = field(default_factory=list)


@dataclass
class CaseResult:
    case_id: str
    with_skill: ArmOutcome | None = None
    baseline: ArmOutcome | None = None


@dataclass
class EvalRunResult:
    skill: str
    eval_source: str
    eval_path: str
    agent: str
    runner: str
    ts: str
    cases_total: int
    with_skill_passed: int
    with_skill_rate: float | None
    baseline_passed: int | None
    baseline_rate: float | None
    benefit_delta: float | None
    lint: LintResult | None = None
    duration_ms: int = 0
    case_results: list[CaseResult] = field(default_factory=list)
    dry_run: bool = False
    evals_digest: str | None = None
    trigger_passed: int | None = None
    trigger_total: int = 0
    trigger_rate: float | None = None


@dataclass(frozen=True)
class UsefulnessScore:
    score: float
    tier: str
    rigor: float
    efficacy: float
    usage: float
    eval_status: str
    has_evals: bool
    stale: bool
    nudge: str
    validation_errors: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {
            "score": self.score,
            "tier": self.tier,
            "rigor": self.rigor,
            "efficacy": self.efficacy,
            "usage": self.usage,
            "evalStatus": self.eval_status,
            "hasEvals": self.has_evals,
            "stale": self.stale,
            "nudge": self.nudge,
            "validationErrors": list(self.validation_errors),
        }


def _parse_frontmatter(text: str) -> dict[str, str]:
    match = _FRONTMATTER_RE.match(text)
    if not match:
        return {}
    meta: dict[str, str] = {}
    current_key: str | None = None
    for raw_line in match.group(1).splitlines():
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        if raw_line[0].isspace() and current_key is not None:
            meta[current_key] = (meta[current_key] + " " + raw_line.strip()).strip()
            continue
        if ":" not in raw_line:
            continue
        key, val = raw_line.split(":", 1)
        current_key = key.strip()
        cleaned = val.strip().strip("\"'")
        if cleaned in (">", "|", ">-", "|-"):
            cleaned = ""
        meta[current_key] = cleaned
    return meta


def eval_file_digest(path: Path) -> str | None:
    """Return the SHA-256 hex digest of an eval suite file, or None on OSError."""
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def _extract_raw_cases(data) -> tuple[list | None, str | None]:
    if isinstance(data, dict):
        if "evals" in data:
            raw = data["evals"]
        elif "cases" in data:
            raw = data["cases"]
        else:
            return None, "eval suite must contain an 'evals' or 'cases' list"
    elif isinstance(data, list):
        raw = data
    else:
        return None, "eval suite must be a JSON object or list of cases"
    if not isinstance(raw, list):
        return None, "eval cases must be a list"
    return raw, None


def validate_eval_suite(path_or_data: Path | dict | list) -> list[str]:
    """Validate an eval suite file or parsed structure, returning a list of errors."""
    if isinstance(path_or_data, (Path, os.PathLike)):
        try:
            text = Path(path_or_data).read_text(encoding="utf-8")
        except OSError:
            return ["unreadable eval file"]
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            return [f"invalid JSON at line {exc.lineno} col {exc.colno}"]
    else:
        data = path_or_data

    raw_cases, top_err = _extract_raw_cases(data)
    if top_err is not None:
        return [top_err]
    if not raw_cases:
        return ["eval suite must contain at least one case"]

    errors: list[str] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_cases, start=1):
        if not isinstance(item, dict):
            errors.append(f"case #{idx}: must be a JSON object")
            continue

        raw_id = item.get("id")
        label = f"#{idx}"
        if isinstance(raw_id, bool) or not isinstance(raw_id, (str, int)):
            errors.append(f"case #{idx}: 'id' must be a non-empty string or integer")
        else:
            cid = str(raw_id).strip()
            if not cid:
                errors.append(f"case #{idx}: 'id' must not be empty")
            elif cid in seen_ids:
                errors.append(f"case #{idx}: duplicate id {cid!r}")
                label = repr(cid)
            else:
                seen_ids.add(cid)
                label = repr(cid)

        prompt = item.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            errors.append(f"case {label}: 'prompt' must be a non-empty string")
        elif prompt.lstrip().startswith("-"):
            errors.append(f"case {label}: 'prompt' must not start with '-'")

        if "should_trigger" in item and not isinstance(item["should_trigger"], bool):
            errors.append(f"case {label}: 'should_trigger' must be a boolean")

        if "expectations" in item and item["expectations"] is not None:
            if not isinstance(item["expectations"], list):
                errors.append(f"case {label}: 'expectations' must be a list")

        if "assertions" in item and item["assertions"] is not None:
            raw_assertions = item["assertions"]
            if not isinstance(raw_assertions, list):
                errors.append(f"case {label}: 'assertions' must be a list")
            else:
                for aidx, assertion in enumerate(raw_assertions, start=1):
                    if isinstance(assertion, str):
                        if not assertion.strip():
                            errors.append(
                                f"case {label} assertion #{aidx}: string assertion must not be empty"
                            )
                        continue
                    if not isinstance(assertion, dict):
                        errors.append(f"case {label} assertion #{aidx}: must be an object")
                        continue
                    atype = assertion.get("type")
                    if atype not in VALID_ASSERTION_TYPES:
                        errors.append(
                            f"case {label} assertion #{aidx}: invalid assertion type {atype!r}"
                        )
                        continue
                    if atype in ("contains", "not_contains"):
                        val = assertion.get("value")
                        if not isinstance(val, str) or not val.strip():
                            errors.append(
                                f"case {label} assertion #{aidx}: {atype} requires non-empty non-whitespace string 'value'"
                            )
                    elif atype == "regex":
                        pat = (
                            assertion.get("pattern")
                            if assertion.get("pattern") is not None
                            else assertion.get("value")
                        )
                        if not isinstance(pat, str) or not pat.strip():
                            errors.append(
                                f"case {label} assertion #{aidx}: regex requires non-empty non-whitespace 'pattern'"
                            )
                        else:
                            try:
                                compiled = re.compile(pat, re.MULTILINE)
                            except re.error as exc:
                                errors.append(
                                    f"case {label} assertion #{aidx}: invalid regex {pat!r}: {exc}"
                                )
                            else:
                                if compiled.search("") is not None:
                                    errors.append(
                                        f"case {label} assertion #{aidx}: regex {pat!r} matches empty string"
                                    )
                    elif atype == "file_exists":
                        rel = assertion.get("path")
                        if not isinstance(rel, str) or not rel.strip():
                            errors.append(
                                f"case {label} assertion #{aidx}: file_exists requires non-empty 'path'"
                            )
                    elif atype == "file_contains":
                        rel = assertion.get("path")
                        val = assertion.get("value")
                        if not isinstance(rel, str) or not rel.strip():
                            errors.append(
                                f"case {label} assertion #{aidx}: file_contains requires non-empty 'path'"
                            )
                        if not isinstance(val, str) or not val.strip():
                            errors.append(
                                f"case {label} assertion #{aidx}: file_contains requires non-empty 'value'"
                            )
                    elif atype == "command":
                        cmd = assertion.get("cmd")
                        if not isinstance(cmd, str) or not cmd.strip():
                            errors.append(
                                f"case {label} assertion #{aidx}: command requires non-empty 'cmd'"
                            )

    return errors


def scaffold_eval_suite(skill_name: str) -> dict:
    """Return a starter eval suite dict with positive and negative trigger controls."""
    return {
        "skill_name": skill_name,
        "evals": [
            {
                "id": "trigger-1",
                "prompt": "TODO: a realistic request that should trigger this skill",
                "should_trigger": True,
                "assertions": [{"type": "contains", "value": "TODO"}],
            },
            {
                "id": "no-trigger-1",
                "prompt": "TODO: an unrelated request that should not trigger this skill",
                "should_trigger": False,
            },
        ],
    }


def init_eval_file(
    skill_name: str,
    copies: list[SkillCopy],
    *,
    output: Path | None = None,
    force: bool = False,
) -> Path:
    """Create a starter evals/evals.json file for a skill."""
    matching = [c for c in copies if c.name.lower() == skill_name.lower()]
    canonical_name = matching[0].name if matching else skill_name

    if output is not None:
        target = Path(output)
    else:
        if not matching:
            raise FileNotFoundError(f"Skill {skill_name!r} not found")
        chosen = matching[0]
        for copy in matching:
            skill_dir = Path(copy.path).parent
            if not (skill_dir / "evals" / "evals.json").is_file() and not (skill_dir / "evals.json").is_file():
                chosen = copy
                break
        target = Path(chosen.path).parent / "evals" / "evals.json"

    if target.exists() and not force:
        raise FileExistsError(f"Eval file already exists: {target}")

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(scaffold_eval_suite(canonical_name), indent=2) + "\n", encoding="utf-8")
    return target


def lint_skill(copy: SkillCopy) -> LintResult:
    """Run static health checks on a skill copy without invoking any LLM."""
    skill_md = Path(copy.path)
    issues: list[str] = []
    if not skill_md.is_file():
        return LintResult(copy.name, copy.path, False, ["SKILL.md file not found"], False)

    try:
        text = skill_md.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return LintResult(copy.name, copy.path, False, [f"unreadable SKILL.md: {exc}"], False)

    meta = _parse_frontmatter(text)
    if not meta:
        issues.append("missing YAML frontmatter")
    else:
        if not meta.get("name"):
            issues.append("frontmatter missing 'name'")
        desc = meta.get("description", "")
        if not desc:
            issues.append("frontmatter missing 'description'")
        elif len(desc) < 20:
            issues.append("frontmatter 'description' is very short (<20 chars); may under-trigger")

    skill_dir = skill_md.parent
    for target in _MD_LINK_RE.findall(text):
        if "://" in target or target.startswith(("mailto:", "/")):
            continue
        if not (skill_dir / target).exists():
            issues.append(f"broken relative link: {target}")

    eval_candidate = None
    for candidate in (skill_dir / "evals" / "evals.json", skill_dir / "evals.json"):
        if candidate.is_file():
            eval_candidate = candidate
            break
    has_evals = eval_candidate is not None
    eval_issues = validate_eval_suite(eval_candidate) if eval_candidate is not None else []
    return LintResult(copy.name, copy.path, len(issues) == 0, issues, has_evals, eval_issues)


def discover_eval_file(
    skill_name: str,
    copies: list[SkillCopy],
    evals_dir: Path | None = None,
    eval_file: Path | None = None,
) -> tuple[Path | None, str | None]:
    """Find the eval suite for a skill: explicit file -> user evals dir -> provider bundle."""
    if eval_file is not None:
        return (eval_file, "user") if eval_file.is_file() else (None, None)

    if evals_dir is not None and evals_dir.is_dir():
        for candidate in (evals_dir / f"{skill_name}.json", evals_dir / skill_name / "evals.json"):
            if candidate.is_file():
                return candidate, "user"
        lower_target = f"{skill_name.lower()}.json"
        for entry in sorted(evals_dir.iterdir()):
            if entry.is_file() and entry.name.lower() == lower_target:
                return entry, "user"

    for copy in copies:
        if copy.name.lower() != skill_name.lower():
            continue
        skill_dir = Path(copy.path).parent
        for candidate in (skill_dir / "evals" / "evals.json", skill_dir / "evals.json"):
            if candidate.is_file():
                return candidate, "provider"

    return None, None


def _normalize_assertions(raw_assertions) -> list[dict]:
    normalized: list[dict] = []
    if not isinstance(raw_assertions, list):
        return normalized
    for item in raw_assertions:
        if isinstance(item, dict) and item.get("type"):
            normalized.append(dict(item))
        elif isinstance(item, str) and item.strip():
            normalized.append({"type": "contains", "value": item})
    return normalized


def load_eval_suite(path: Path) -> list[EvalCase]:
    """Load eval cases from a JSON file (supports {'evals': [...]}, {'cases': [...]}, or [...])."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        if "evals" in data:
            raw_cases = data["evals"]
        elif "cases" in data:
            raw_cases = data["cases"]
        else:
            raw_cases = []
    else:
        raw_cases = data
    if not isinstance(raw_cases, list):
        raise ValueError(f"Invalid eval suite format in {path}")
    cases: list[EvalCase] = []
    for idx, item in enumerate(raw_cases, start=1):
        if not isinstance(item, dict):
            continue
        prompt = item.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            continue
        case_id = str(item.get("id", idx))
        expected_output = str(item.get("expected_output", "") or "")
        assertions = _normalize_assertions(item.get("assertions"))
        raw_exp = item.get("expectations", [])
        expectations = [str(x) for x in raw_exp if isinstance(x, str) and x.strip()] if isinstance(raw_exp, list) else []
        raw_files = item.get("files", {})
        files = {str(k): str(v) for k, v in raw_files.items()} if isinstance(raw_files, dict) else {}
        raw_trigger = item.get("should_trigger")
        should_trigger = raw_trigger if isinstance(raw_trigger, bool) else None
        cases.append(
            EvalCase(
                case_id=case_id,
                prompt=prompt,
                expected_output=expected_output,
                assertions=assertions,
                expectations=expectations,
                files=files,
                should_trigger=should_trigger,
            )
        )
    return cases


def _extract_json(text: str):
    try:
        return json.loads(text)
    except ValueError:
        pass
    match = _JSON_BLOCK_RE.search(text)
    if match:
        return json.loads(match.group(1))
    raise ValueError("not valid JSON")


def grade_assertions(output: str, workdir: Path, assertions: list[dict]) -> tuple[int, int, list[str]]:
    """Evaluate deterministic assertions against output and workspace."""
    passed = 0
    details: list[str] = []
    for idx, assertion in enumerate(assertions, start=1):
        atype = assertion.get("type")
        ok = False
        reason = ""
        if atype == "contains":
            val = str(assertion.get("value", ""))
            case_sensitive = assertion.get("case_sensitive", True)
            haystack = output if case_sensitive else output.lower()
            needle = val if case_sensitive else val.lower()
            ok = needle in haystack
            reason = f"contains({val!r})"
        elif atype == "not_contains":
            val = str(assertion.get("value", ""))
            case_sensitive = assertion.get("case_sensitive", True)
            haystack = output if case_sensitive else output.lower()
            needle = val if case_sensitive else val.lower()
            ok = needle not in haystack
            reason = f"not_contains({val!r})"
        elif atype == "regex":
            pattern = str(
                assertion.get("pattern")
                if assertion.get("pattern") is not None
                else assertion.get("value", "")
            )
            ok = bool(re.search(pattern, output, re.MULTILINE))
            reason = f"regex({pattern!r})"
        elif atype == "file_exists":
            rel = str(assertion.get("path", ""))
            ok = bool(rel) and (workdir / rel).is_file()
            reason = f"file_exists({rel!r})"
        elif atype == "file_contains":
            rel = str(assertion.get("path", ""))
            val = str(assertion.get("value", ""))
            target = workdir / rel
            ok = target.is_file() and val in target.read_text(encoding="utf-8", errors="replace")
            reason = f"file_contains({rel!r})"
        elif atype == "json_valid":
            try:
                _extract_json(output)
                ok = True
            except ValueError:
                ok = False
            reason = "json_valid"
        elif atype == "command":
            cmd = str(assertion.get("cmd", ""))
            env = dict(os.environ)
            env["EVAL_OUTPUT"] = output
            proc = subprocess.run(cmd, shell=True, cwd=workdir, env=env, capture_output=True, text=True)
            ok = proc.returncode == 0
            reason = f"command({cmd!r}) -> exit {proc.returncode}"
        else:
            reason = f"unknown assertion type {atype!r}"
        if ok:
            passed += 1
        details.append(f"{'PASS' if ok else 'FAIL'} #{idx}: {reason}")
    return passed, len(assertions), details


def _format_cmd_template(template: list[str], prompt: str, workdir: Path, skill_dir: Path | None, mode: str) -> list[str]:
    replacements = {
        "{prompt}": prompt,
        "{workdir}": str(workdir),
        "{skill_dir}": str(skill_dir) if skill_dir else "",
        "{mode}": mode,
    }
    cmd: list[str] = []
    for token in template:
        val = token
        for key, rep in replacements.items():
            val = val.replace(key, rep)
        cmd.append(val)
    return cmd


def build_cli_runner(
    runner_name: str | None = None,
    runner_cmd: str | None = None,
    skill_dir: Path | None = None,
    timeout: int = 120,
) -> tuple[RunnerFn, str]:
    """Create a runner callable backed by a local agent CLI or custom command template."""
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
        raise ValueError(f"timeout must be > 0, got {timeout!r}")

    if runner_cmd:
        template = shlex.split(runner_cmd)
        label = template[0] if template else "custom"
    else:
        chosen = runner_name
        if not chosen or chosen == "all":
            for candidate, tmpl in DEFAULT_CLI_RUNNERS.items():
                if shutil.which(tmpl[0]):
                    chosen = candidate
                    break
        if not chosen or chosen not in DEFAULT_CLI_RUNNERS:
            raise RuntimeError("No supported agent CLI found on PATH; pass --runner-cmd or --runner")
        template = DEFAULT_CLI_RUNNERS[chosen]
        if not shutil.which(template[0]):
            raise RuntimeError(f"Agent CLI {template[0]!r} not found on PATH")
        label = chosen

    def _run(prompt: str, workdir: Path, skill_text: str | None) -> str:
        mode = "with-skill" if skill_text is not None else "baseline"
        full_prompt = prompt
        if skill_text is not None:
            full_prompt = (
                "Follow these skill instructions while completing the task:\n\n"
                f"<skill_instructions>\n{skill_text}\n</skill_instructions>\n\n"
                f"Task:\n{prompt}"
            )
        cmd = _format_cmd_template(template, full_prompt, workdir, skill_dir, mode)
        popen_kwargs: dict = {
            "cwd": workdir,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
        }
        if os.name != "nt":
            popen_kwargs["start_new_session"] = True
        proc = subprocess.Popen(cmd, **popen_kwargs)
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            if os.name != "nt" and hasattr(os, "killpg"):
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                proc.kill()
            proc.wait()
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
            raise
        if proc.returncode != 0 and not stdout.strip():
            raise RuntimeError(f"Runner {label!r} exited {proc.returncode}: {stderr.strip()}")
        return stdout

    return _run, label


def build_judge(judge_cmd: str, timeout: int = 90) -> JudgeFn:
    """Create an LLM-as-judge callable from a command template containing {prompt}."""
    template = shlex.split(judge_cmd)

    def _judge(output: str, expectations: list[str], expected_output: str) -> tuple[bool, str]:
        criteria = "\n".join(f"- {item}" for item in expectations) if expectations else f"- {expected_output}"
        prompt = (
            "Grade whether the following assistant output satisfies ALL criteria.\n"
            "Respond ONLY with JSON: {\"passed\": true/false, \"reason\": \"...\"}\n\n"
            f"Criteria:\n{criteria}\n\nOutput:\n{output}"
        )
        cmd = _format_cmd_template(template, prompt, Path.cwd(), None, "judge")
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        try:
            parsed = _extract_json(proc.stdout)
            return bool(parsed.get("passed")), str(parsed.get("reason", ""))
        except Exception:
            lowered = proc.stdout.strip().lower()
            return lowered.startswith("pass") or '"passed": true' in lowered, proc.stdout.strip()[:120]

    return _judge


def _write_case_files(workdir: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        target = workdir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def _evaluate_arm(
    case: EvalCase,
    runner: RunnerFn,
    skill_text: str | None,
    judge: JudgeFn | None,
) -> ArmOutcome:
    with tempfile.TemporaryDirectory(prefix=store.EVAL_WORKSPACE_PREFIX) as tmp:
        workdir = Path(tmp)
        _write_case_files(workdir, case.files)

        output = runner(case.prompt, workdir, skill_text)

        if case.assertions:
            passed_cnt, total_cnt, details = grade_assertions(output, workdir, case.assertions)
            return ArmOutcome(passed=(passed_cnt == total_cnt), checks_passed=passed_cnt, checks_total=total_cnt, details=details)

        if (case.expectations or case.expected_output) and judge is not None:
            ok, reason = judge(output, case.expectations, case.expected_output)
            return ArmOutcome(passed=ok, checks_passed=1 if ok else 0, checks_total=1, details=[reason or ("PASS" if ok else "FAIL")])

        # Fallback: non-empty output check when no assertions/judge are configured
        ok = bool(output and output.strip())
        return ArmOutcome(passed=ok, checks_passed=1 if ok else 0, checks_total=1, details=["non-empty output" if ok else "empty output"])


def run_skill_eval(
    skill_name: str,
    copies: list[SkillCopy],
    *,
    runner: RunnerFn | None = None,
    judge: JudgeFn | None = None,
    eval_file: Path | None = None,
    evals_dir: Path | None = None,
    run_baseline: bool = True,
    dry_run: bool = False,
    agent: str = "all",
    runner_label: str = "custom",
    now: datetime | None = None,
    data_dir: Path | None = None,
    sync_fn: Callable[[list[Path]], None] | None = None,
) -> EvalRunResult:
    """Run an A/B and/or trigger-accuracy evaluation for a skill and return structured results."""
    matching = [c for c in copies if c.name.lower() == skill_name.lower()]
    canonical_name = matching[0].name if matching else skill_name
    lint = lint_skill(matching[0]) if matching else None
    skill_text = ""
    if matching and Path(matching[0].path).is_file():
        skill_text = Path(matching[0].path).read_text(encoding="utf-8", errors="replace")

    found_path, eval_source = discover_eval_file(canonical_name, copies, evals_dir=evals_dir, eval_file=eval_file)
    if found_path is None or eval_source is None:
        raise FileNotFoundError(f"No eval suite found for skill {canonical_name!r}")

    evals_digest = eval_file_digest(found_path)
    cases = load_eval_suite(found_path)
    stamp = (now or datetime.now(timezone.utc)).isoformat()
    trigger_total = sum(1 for c in cases if c.should_trigger is not None)
    if dry_run:
        return EvalRunResult(
            skill=canonical_name,
            eval_source=eval_source,
            eval_path=str(found_path),
            agent=agent,
            runner=runner_label,
            ts=stamp,
            cases_total=len(cases),
            with_skill_passed=0,
            with_skill_rate=None,
            baseline_passed=None,
            baseline_rate=None,
            benefit_delta=None,
            lint=lint,
            dry_run=True,
            evals_digest=evals_digest,
            trigger_passed=None,
            trigger_total=trigger_total,
            trigger_rate=None,
        )

    if runner is None:
        raise ValueError("A runner callable is required when dry_run is False")

    t0 = time.monotonic()
    ordered_results: list[CaseResult | None] = [None] * len(cases)
    with_passed = 0
    ab_with_passed = 0
    base_passed = 0
    base_total = 0
    trigger_passed = 0

    with ExitStack() as stack:
        pending_triggers: list[tuple[int, EvalCase, Path, str]] = []
        trigger_workdirs: list[Path] = []

        for idx, case in enumerate(cases):
            if case.should_trigger is None:
                w_out = _evaluate_arm(case, runner, skill_text, judge)
                if w_out.passed:
                    with_passed += 1
                    ab_with_passed += 1
                b_out = None
                if run_baseline:
                    b_out = _evaluate_arm(case, runner, None, judge)
                    base_total += 1
                    if b_out.passed:
                        base_passed += 1
                ordered_results[idx] = CaseResult(case_id=case.case_id, with_skill=w_out, baseline=b_out)
            else:
                tmp = stack.enter_context(tempfile.TemporaryDirectory(prefix=store.EVAL_WORKSPACE_PREFIX))
                workdir = Path(tmp)
                _write_case_files(workdir, case.files)
                output = runner(case.prompt, workdir, None)
                pending_triggers.append((idx, case, workdir, output))
                trigger_workdirs.append(workdir)

        if pending_triggers:
            if sync_fn is not None:
                sync_fn(trigger_workdirs)
            all_events = store.read_events(data_dir, exclude_eval=False)
            for idx, case, workdir, output in pending_triggers:
                ws_events = [ev for ev in all_events if str(ev.get("workspace") or "") == workdir.name]
                if not ws_events:
                    trigger_ok = False
                    trigger_detail = "FAIL trigger: no session observed"
                else:
                    loaded = any(
                        ev.get("type") == "load"
                        and isinstance(ev.get("skill"), str)
                        and ev["skill"].lower() == canonical_name.lower()
                        for ev in ws_events
                    )
                    if case.should_trigger:
                        trigger_ok = loaded
                        trigger_detail = (
                            f"PASS trigger: skill {canonical_name!r} loaded"
                            if loaded
                            else f"FAIL trigger: expected skill {canonical_name!r} to load"
                        )
                    else:
                        trigger_ok = not loaded
                        trigger_detail = (
                            f"PASS trigger: skill {canonical_name!r} not loaded"
                            if not loaded
                            else f"FAIL trigger: skill {canonical_name!r} unexpectedly loaded"
                        )

                if trigger_ok:
                    trigger_passed += 1

                details = [trigger_detail]
                checks_passed = 1 if trigger_ok else 0
                checks_total = 1
                case_passed = trigger_ok

                if case.should_trigger is True:
                    if case.assertions:
                        a_passed, a_total, a_details = grade_assertions(output, workdir, case.assertions)
                        checks_passed += a_passed
                        checks_total += a_total
                        details.extend(a_details)
                        case_passed = trigger_ok and (a_passed == a_total)
                    elif (case.expectations or case.expected_output) and judge is not None:
                        j_ok, j_reason = judge(output, case.expectations, case.expected_output)
                        checks_passed += 1 if j_ok else 0
                        checks_total += 1
                        details.append(j_reason or ("PASS" if j_ok else "FAIL"))
                        case_passed = trigger_ok and j_ok

                if case_passed:
                    with_passed += 1

                w_out = ArmOutcome(
                    passed=case_passed,
                    checks_passed=checks_passed,
                    checks_total=checks_total,
                    details=details,
                )
                ordered_results[idx] = CaseResult(case_id=case.case_id, with_skill=w_out, baseline=None)

    case_results = [r for r in ordered_results if r is not None]
    elapsed_ms = int((time.monotonic() - t0) * 1000)
    total = len(cases)
    w_rate = round(with_passed / total, 4) if total else 0.0
    if run_baseline and base_total > 0:
        b_rate = round(base_passed / base_total, 4)
        ab_w_rate = round(ab_with_passed / base_total, 4) if base_total < total else w_rate
        delta = round(ab_w_rate - b_rate, 4)
        final_base_passed: int | None = base_passed
    else:
        b_rate = None
        delta = None
        final_base_passed = None

    final_trigger_passed = trigger_passed if trigger_total > 0 else None
    final_trigger_rate = round(trigger_passed / trigger_total, 4) if trigger_total > 0 else None

    return EvalRunResult(
        skill=canonical_name,
        eval_source=eval_source,
        eval_path=str(found_path),
        agent=agent,
        runner=runner_label,
        ts=stamp,
        cases_total=total,
        with_skill_passed=with_passed,
        with_skill_rate=w_rate,
        baseline_passed=final_base_passed,
        baseline_rate=b_rate,
        benefit_delta=delta,
        lint=lint,
        duration_ms=elapsed_ms,
        case_results=case_results,
        dry_run=False,
        evals_digest=evals_digest,
        trigger_passed=final_trigger_passed,
        trigger_total=trigger_total,
        trigger_rate=final_trigger_rate,
    )


def eval_record_from_run(result: EvalRunResult) -> dict:
    """Convert an EvalRunResult into a compact, privacy-safe JSONL record."""
    return {
        "type": "eval",
        "ts": result.ts,
        "skill": result.skill,
        "agent": result.agent,
        "runner": result.runner,
        "eval_source": result.eval_source,
        "cases_total": result.cases_total,
        "with_skill_passed": result.with_skill_passed,
        "with_skill_rate": result.with_skill_rate,
        "baseline_passed": result.baseline_passed,
        "baseline_rate": result.baseline_rate,
        "benefit_delta": result.benefit_delta,
        "lint_ok": result.lint.ok if result.lint else None,
        "lint_issues": len(result.lint.issues) if result.lint else 0,
        "duration_ms": result.duration_ms,
        "evals_digest": result.evals_digest,
        "trigger_passed": result.trigger_passed,
        "trigger_total": result.trigger_total,
        "trigger_rate": result.trigger_rate,
    }


def _finite_number(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    fval = float(value)
    return fval if math.isfinite(fval) else None


def tier_for_score(value: float) -> str:
    """Map a numeric usefulness score (0-100) to its letter tier (S/A/B/C/D)."""
    for threshold, tier in TIERS:
        if value >= threshold:
            return tier
    return TIERS[-1][1]


def compute_usefulness_score(
    eval_suite_path: Path | None,
    eval_record: dict | None,
    sessions_30d: int,
    *,
    low_followthrough: bool = False,
) -> UsefulnessScore:
    """Compute composite UsefulnessScore from eval suite rigor, eval efficacy, and 30d usage."""
    usage = USAGE_POINTS * min(max(int(sessions_30d), 0), USAGE_FULL_SESSIONS) / USAGE_FULL_SESSIONS
    if low_followthrough:
        usage *= 0.5

    has_valid_suite = False
    suite_rigor = 0.0
    current_digest: str | None = None

    if eval_suite_path is not None and Path(eval_suite_path).is_file():
        suite_path = Path(eval_suite_path)
        errors = validate_eval_suite(suite_path)
        if errors:
            total = round(usage, 1)
            return UsefulnessScore(
                score=total,
                tier=tier_for_score(total),
                rigor=0.0,
                efficacy=0.0,
                usage=round(usage, 2),
                eval_status="invalid",
                has_evals=False,
                stale=False,
                nudge=NUDGE_INVALID,
                validation_errors=tuple(errors),
            )
        has_valid_suite = True
        current_digest = eval_file_digest(suite_path)
        cases = load_eval_suite(suite_path)
        if cases:
            suite_rigor += RIGOR_STEP
        if any(c.assertions or c.expectations for c in cases):
            suite_rigor += RIGOR_STEP
        if any(c.should_trigger is False for c in cases):
            suite_rigor += RIGOR_STEP

    valid_record: dict | None = None
    rate: float | None = None
    if isinstance(eval_record, dict):
        parsed_rate = _finite_number(eval_record.get("with_skill_rate"))
        if parsed_rate is not None and 0.0 <= parsed_rate <= 1.0:
            valid_record = eval_record
            rate = parsed_rate

    rec_digest = valid_record.get("evals_digest") if valid_record is not None else None
    is_stale = (
        has_valid_suite
        and valid_record is not None
        and isinstance(rec_digest, str)
        and bool(rec_digest)
        and current_digest is not None
        and rec_digest != current_digest
    )

    if is_stale:
        rigor = 0.0
        efficacy = 0.0
        eval_status = "stale"
        has_evals = True
        stale = True
        nudge = NUDGE_STALE
    elif valid_record is not None and rate is not None:
        rigor = suite_rigor if has_valid_suite else RIGOR_STEP
        delta = _finite_number(valid_record.get("benefit_delta"))
        if delta is not None:
            lift_ratio = min(max(delta, 0.0) / LIFT_FULL_DELTA, 1.0)
            efficacy = EFFICACY_PASS_POINTS * rate + EFFICACY_LIFT_POINTS * lift_ratio
        else:
            efficacy = EFFICACY_POINTS * rate
        t_total = valid_record.get("trigger_total")
        t_rate = _finite_number(valid_record.get("trigger_rate"))
        if (
            isinstance(t_total, int)
            and not isinstance(t_total, bool)
            and t_total > 0
            and t_rate is not None
            and 0.0 <= t_rate <= 1.0
        ):
            efficacy *= 0.5 + 0.5 * t_rate
        eval_status = "evaluated"
        has_evals = True
        stale = False
        nudge = ""
    elif has_valid_suite:
        rigor = 0.0
        efficacy = 0.0
        eval_status = "not-run"
        has_evals = True
        stale = False
        nudge = NUDGE_NOT_RUN
    else:
        rigor = 0.0
        efficacy = 0.0
        eval_status = "missing"
        has_evals = False
        stale = False
        nudge = NUDGE_MISSING

    total = round(rigor + efficacy + usage, 1)
    return UsefulnessScore(
        score=total,
        tier=tier_for_score(total),
        rigor=round(rigor, 2),
        efficacy=round(efficacy, 2),
        usage=round(usage, 2),
        eval_status=eval_status,
        has_evals=has_evals,
        stale=stale,
        nudge=nudge,
        validation_errors=(),
    )


def score_skills(
    events: list[dict],
    copies: list[SkillCopy],
    now: datetime,
    eval_records: list[dict] | None = None,
    *,
    evals_dir: Path | None = None,
    agent: str | None = None,
    follow_by_skill: dict[str, bool] | None = None,
) -> dict[str, UsefulnessScore]:
    """Compute UsefulnessScore for every installed skill in copies."""
    from tracker import report

    summary = report.summarize(events, copies, now, USAGE_DAYS, agent=agent, evals=eval_records)
    follow_lower = {str(k).lower(): bool(v) for k, v in (follow_by_skill or {}).items()}
    scores: dict[str, UsefulnessScore] = {}
    for row in summary.rows:
        if not row.copies:
            continue
        eval_path, _ = discover_eval_file(row.name, row.copies, evals_dir=evals_dir)
        low_ft = follow_lower.get(row.name.lower(), False)
        scores[row.name] = compute_usefulness_score(
            eval_path,
            row.eval_summary,
            len(row.sessions),
            low_followthrough=low_ft,
        )
    return scores


def render_usefulness_report(scores: dict[str, UsefulnessScore], *, missing_only: bool = False) -> str:
    """Render a privacy-safe Markdown table of skill usefulness scores."""
    items = sorted(scores.items(), key=lambda pair: (-pair[1].score, pair[0].lower()))
    if missing_only:
        items = [(name, u) for name, u in items if not u.has_evals]

    lines = ["# Skill usefulness scores", ""]
    if not items:
        lines.append("No skills missing evals." if missing_only else "No skills found.")
        return "\n".join(lines) + "\n"

    lines.append("| Skill | Score | Tier | Rigor | Efficacy | Usage | Eval status | Next step |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for name, u in items:
        action = u.nudge if u.nudge else "—"
        lines.append(
            f"| {name} | {u.score:.1f} | {u.tier} | {u.rigor:.1f} | {u.efficacy:.1f} "
            f"| {u.usage:.1f} | {u.eval_status} | {action} |"
        )
    return "\n".join(lines) + "\n"


def write_usefulness_csv(scores: dict[str, UsefulnessScore], path: str | Path) -> None:
    """Write skill usefulness scores to a CSV file sorted by score descending."""
    items = sorted(scores.items(), key=lambda pair: (-pair[1].score, pair[0].lower()))
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "skill",
                "score",
                "tier",
                "rigor",
                "efficacy",
                "usage",
                "eval_status",
                "has_evals",
                "stale",
                "nudge",
            ]
        )
        for name, u in items:
            writer.writerow(
                [
                    name,
                    u.score,
                    u.tier,
                    u.rigor,
                    u.efficacy,
                    u.usage,
                    u.eval_status,
                    u.has_evals,
                    u.stale,
                    u.nudge,
                ]
            )
