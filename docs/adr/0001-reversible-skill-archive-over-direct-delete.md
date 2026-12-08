# Reversible skill archive over direct deletion

We move removed skill copies into a local archive directory with a restore manifest by default, rather than deleting them directly from disk. A zero-load or low-score signal is still a review heuristic rather than proof a skill is worthless, so users need a zero-risk undo path before committing to permanent deletion.

## Considered Options

- **Direct `rmtree` with confirmation**: Simpler, but a single mistaken removal of a personal or unpushed project skill cannot be undone.
- **Reversible local archive with explicit `--delete` opt-in**: Preserves the skill folder or symlink target record for `restore`, while leaving append-only event and eval logs untouched.

## Consequences

- Restoring an archived skill copy puts it back at its original path (or recreates its symlink) without touching symlink targets or historical usage logs.
- Permanent deletion requires passing an explicit opt-in flag.
