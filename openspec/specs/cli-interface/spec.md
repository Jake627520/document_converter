## Purpose
Define the local document-conversion command interface and its user-visible options.

## Requirements

### Requirement: Convert local documents
The CLI MUST accept a file or directory and support Markdown, HTML, JSON, and plain-text output selection.

#### Scenario: Convert a file
- **WHEN** the user invokes `document-converter convert` with a supported input file
- **THEN** the CLI processes it using the selected engine and output formats

#### Scenario: Inspect PDF text layers
- **WHEN** the user invokes `document-converter inspect` with a file or directory
- **THEN** the CLI reports PDF page, text-layer, and classification information for PDF inputs, showing a basename for a file source and root-relative paths for directory sources. Inspection MUST analyze every page, not only a 10-page sample, so scanned pages later in a mixed file change the classification.

### Requirement: Select an engine and cleaning behavior
The convert command MUST accept `auto`, `text_direct`, `docling`, `docling-native`,
`docling-office`, `apple-vision`, `marker` and `mineru` as engine names and reject
any other value. With `--clean`, bare numeric lines MUST be preserved unless
`--strip-page-numbers` is also given.

#### Scenario: Unknown engine name
- **WHEN** the user passes an engine name outside the supported set
- **THEN** the CLI reports an input error listing the supported names

#### Scenario: Opt into bare page-number removal
- **WHEN** the user passes `--clean --strip-page-numbers`
- **THEN** lines holding only digits are removed from the Markdown output

### Requirement: Watch a local input directory
The convert command MUST be able to watch a local directory and convert supported new or changed files after they become stable. Polling MUST use the Python standard library and MUST NOT add runtime dependencies or send local files to a remote service.

#### Scenario: Process stable files once
- **WHEN** watch mode observes a supported file with an unchanged size and modification timestamp in two consecutive snapshots
- **THEN** it submits that file to the existing batch pipeline

#### Scenario: Ignore duplicate snapshots
- **WHEN** watch mode sees a fingerprint already processed
- **THEN** it does not submit that file again unless its fingerprint changes and becomes stable

#### Scenario: Exclude output subtree
- **WHEN** the output directory is within the watched directory
- **THEN** the output subtree is excluded from all input snapshots

#### Scenario: Process changed files again
- **WHEN** a previously processed file has a changed fingerprint and then remains stable across two snapshots
- **THEN** the changed file is submitted to the existing batch pipeline once

#### Scenario: Validate and stop watch mode
- **WHEN** watch mode is enabled for a file, identical source and output directory, or a non-finite or non-positive polling interval
- **THEN** the command reports an input error; Ctrl-C stops a running watcher cleanly

#### Scenario: Stop watching
- **WHEN** the user presses Ctrl-C
- **THEN** the command exits cleanly with a concise message

### Requirement: List available engines
The CLI MUST provide a command that reports registered engines and whether their local runtime is detected.

#### Scenario: List engines
- **WHEN** the user invokes `document-converter list-engines`
- **THEN** the CLI reports each supported engine and its detected availability

### Requirement: Bounded batch concurrency
The `convert` command MUST default `--parallel` to 1, accept values from 1 through 4 inclusive, and reject values outside that range.

#### Scenario: Parallel option is omitted
- **WHEN** the user runs `convert` without `--parallel`
- **THEN** the command processes inputs with one worker

#### Scenario: Parallel option is out of range
- **WHEN** the user provides a value below 1 or above 4
- **THEN** the command reports a parameter error before processing inputs

### Requirement: Report page coverage without an accuracy percentage
The convert command MUST print a coverage summary with separate metrics for total pages, pages with text or OCR coverage, OCR pages, and empty or uncovered pages. It MUST NOT invent a single accuracy percentage. `--report json` MUST emit the same structured metrics.

#### Scenario: Successful conversion prints coverage
- **WHEN** a file converts successfully
- **THEN** the CLI prints a coverage line naming those separate metrics

### Requirement: Bound local conversion resources
The convert and inspect commands MUST accept `--max-pages` and `--max-file-size-mb`. Defaults MUST allow ordinary local documents. `0` MUST disable a bound. Convert MUST also accept `--timeout` for in-process engines.

#### Scenario: A PDF exceeds the page bound
- **WHEN** inspect or convert is given a PDF with more pages than `--max-pages`
- **THEN** that file is refused with an error that names the limit

### Requirement: Select a conversion mode
The convert command MUST accept `--mode fast`, `--mode balanced`, and `--mode high-fidelity`, defaulting to `balanced`. Mode routing MUST apply only when `--engine` is `auto`. An explicit engine other than `auto` MUST override mode routing. `high-fidelity` MUST warn when Marker or MinerU is not installed instead of crashing.

#### Scenario: Fast mode prefers native extraction
- **WHEN** the user converts a text-layer PDF with `--engine auto --mode fast`
- **THEN** the engine chain prefers `docling-native` and avoids Marker and MinerU

#### Scenario: Explicit engine overrides mode
- **WHEN** the user passes `--engine docling-native --mode high-fidelity`
- **THEN** conversion uses `docling-native`

### Requirement: Isolate Docling conversions in a child process
From source, in-process Docling engines (`docling`, `docling-native`, `docling-office`) MUST run in a child worker started without a shell. When `--timeout` expires or a Workbench cancel event is set, the parent MUST terminate then kill that worker and return a timeout or cancelled error. Frozen packaged apps MUST NOT spawn the GUI launcher as a worker; they MUST fall back to the in-process runner.

#### Scenario: Timeout kills the worker
- **WHEN** an isolated Docling conversion exceeds `--timeout`
- **THEN** the worker process is killed and the command reports a timeout

### Requirement: Emit agent-friendly Markdown and a local MCP server
Convert MUST accept `--frontmatter` and `--obsidian` to prepend escaped YAML frontmatter containing the source filename, mode, engine, ISO-8601 timestamp, separate coverage metrics, and warnings. The CLI MUST provide `document-converter mcp`, a stdlib JSON-RPC stdio server exposing `inspect_document`, `convert_document`, and `list_engines`. The MCP server MUST reject remote URLs and MUST NOT run shell commands.

#### Scenario: Obsidian Markdown includes coverage frontmatter
- **WHEN** the user converts with `--obsidian`
- **THEN** the Markdown starts with YAML frontmatter that lists coverage metrics and does not invent an accuracy percentage
