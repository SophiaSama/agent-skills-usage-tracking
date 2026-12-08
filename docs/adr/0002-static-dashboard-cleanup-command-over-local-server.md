# Static dashboard cleanup command over local HTTP server

The dashboard remains a zero-server, standalone HTML snapshot where users select skills to generate a copyable CLI removal command, rather than running a local HTTP backend to mutate files from the browser. This preserves the single-file offline architecture and keeps destructive filesystem operations behind explicit CLI previews and confirmations.

## Considered Options

- **Local HTTP server endpoint**: Enables one-click archive/delete in the browser, but introduces port management, CSRF/auth concerns, and breaks sharing/opening the static HTML snapshot directly.
- **Static selection bar generating a CLI command**: Zero runtime dependencies, leaks no filesystem paths into the HTML snapshot, and relies on the CLI to expand and confirm exact paths before modifying disk.

## Consequences

- The HTML snapshot contains only skill names and aggregate metadata—never host paths or skill file paths.
- Users paste the copied command into a terminal where the CLI previews exact copy paths and asks for confirmation.
