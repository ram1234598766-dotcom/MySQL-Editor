# MySQL Editor — Windows Preview Release Notes

## Security hardening

- Update checks are opt-in, use a bounded unauthenticated request to the fixed public GitHub Releases endpoint, and never download or install updates automatically. Redirect responses are rejected so the request and release metadata cannot be redirected to another origin.

**Application version:** 0.1.0  
**Channel:** Preview — this is an unsigned preview build, not a stable release.  
**Platform:** Windows 10/11 x64  
**Source and verification:** See `RELEASE-MANIFEST.json` for the exact source commit, package hashes, build metadata, and signing state.

## Unreleased

- **Schema comparison and migration review:** Compare two visible schemas on the active server using bounded information_schema metadata and SHOW CREATE reads. Changed tables now show column, index, and foreign-key deltas with conservative risk labels for data-loss, nullability, uniqueness, and referential-integrity changes; no ALTER or DROP statements are generated. The review-only CREATE TABLE draft qualifies same-schema foreign-key references to the destination, orders parent tables before dependents, and withholds cyclic, unresolved, invisible, or otherwise unbuildable dependency chains (including their dependents). Individual table rows retain their own CREATE preview. Risk labels are advisory and do not replace review of the complete DDL, engine, partitioning, CHECK constraints, table options, and environment-specific clauses. Views, data-copy operations, routines/triggers/events, grants, cross-server comparisons, and automatic execution remain out of scope.

- **Local execution audit:** Record each attempted statement's position, environment, local risk label, outcome, elapsed time, fetched/affected row counts, and MySQL warning count. The newest 2,000 records are stored in SQLite without SQL text, parameters, result rows, credentials, or raw driver errors. A searchable viewer supports filtered CSV export and explicit clearing. This is local troubleshooting metadata, not tamper-proof or centralized audit logging.

- **Connection-policy validation:** The database worker now validates host, username, port, and finite read/write timeout bounds independently of the connection dialog. Unknown TLS policy values are rejected instead of being treated as Automatic TLS. A supplied CA file in strict server-identity mode must exist as a file before the driver is called. Production profiles require strict certificate and hostname verification; this is enforced in both the dialog and worker. The worker also rejects unknown or corrupted environment labels rather than silently treating them as non-production.
- **Expanded SQL risk advisory:** Additional high-impact patterns include global/persistent server setting changes, replica and group-replication controls, instance cloning, table locks, plugin changes, server and table maintenance, account/role changes, password and session binary-logging changes, and dynamic `PREPARE`/`EXECUTE` statements. Detection remains heuristic and is not a permission boundary. Unsupported or unrecognized statement commands now fail closed to a high-risk advisory; `SELECT ... INTO OUTFILE/DUMPFILE` is high risk because it writes to the server filesystem, while locking reads (`FOR UPDATE`, `FOR SHARE`, and `LOCK IN SHARE MODE`) are medium risk.
- **Ambiguous transaction recovery:** If the MySQL connection is lost while a transaction or commit outcome may be uncertain, affected cached table previews are invalidated rather than restored as though rollback were guaranteed. Re-preview tables after reconnecting before editing or exporting them.

- **Environment-aware connection profiles and production SQL guard:** Saved profiles can be classified as Unclassified, Development, Staging, or Production. Existing profiles migrate to Unclassified for explicit operator review; new profiles default to Development. The environment is visible in connection selection, active connection context, and the Dashboard target, and it is part of query-tab connection identity. Production and Unclassified profiles require an explicit confirmation before statements classified medium/high by the local SQL risk advisory are submitted. The prompt shows profile, host, port, schema, statement number, and advisory reason; Production additionally requires typing `PRODUCTION`; cancelling either step prevents submission. Statements classified as low risk by the heuristic do not trigger this additional confirmation; the label is not proof that a statement has no side effects. This is a local client safeguard only: SQL classification is heuristic, can miss operations, and is not an authorization control. Continue to use least-privilege MySQL accounts, strict TLS identity verification, server grants, and external production change approval.

- **Portable team connection profiles:** Import and export versioned JSON profile bundles to standardize server targets, schema, environment labels, TLS policy, and timeouts across workstations. Passwords, Credential Manager identifiers, local profile IDs, and workstation CA paths are never included. Imports validate supported fields, environment/TLS combinations, ports and timeout ranges, generate new local IDs, rename name collisions, and commit the complete batch atomically. Each recipient configures their own credentials and local CA path.
- **Realtime, integrated SQL dashboard:** The dashboard refreshes local workspace state from editor, tab, schema, result, history, saved-query and transaction events. A worker-thread sampler reads an allowlist of MySQL global-status counters every 15 seconds when the worker is idle, with a visible sample timestamp and manual refresh. The `Connections` counter is labelled as connection attempts (not currently connected sessions). It does not block the Qt UI thread and pauses while queries or other database tasks are active. Quick actions reuse the guarded Run/Format/Commit/Rollback/connection/navigation methods. Result-set cards switch the existing result grid without resubmitting SQL; recent redacted history and saved snippets reopen in the SQL editor. Commit/Rollback shortcuts are enabled only when the live session reports an open transaction. Cards are reorderable and hideable, with two-column/single-column layouts and compact/comfortable spacing. Server counters are marked unavailable after sample failures or disconnection; samples older than 45 seconds are explicitly marked stale. The dashboard also derives Questions/s and inbound/outbound byte rates from successive samples, labels first samples and long sampling gaps as calibrating, and recalibrates when MySQL counter values reset.

- **Schema Explorer quick filter:** Search loaded database, table, and view metadata by name or object type with a case-insensitive local filter. Filtering performs no database queries; expand a schema to load its objects before searching them.

- **Streaming XLSX export:** Export the complete fetched result to an Excel workbook using XlsxWriter constant-memory row writes and numbered worksheets for results too large for one sheet. Text is written literally rather than as formulas or automatic hyperlinks. Excel cell/workbook limits and atomic-write cleanup are enforced; a failed export preserves an existing destination. SQL NULL and empty text both appear blank in Excel, and integers with more than 15 digits are written as text to avoid Excel precision loss. Use JSON/NDJSON when distinguishing NULL from empty text is important.

- **SQL editor line comments:** Press Ctrl+/ to comment or uncomment the current line or selected block with MySQL `-- ` line comments. Indentation and selection are preserved; the edit is a single undo step.
- **SQL editor block-editing commands:** Tab/Shift+Tab indents/outdents selected lines; Ctrl+Shift+D duplicates the current line or selected block; Alt+Up/Down moves the current line or selected block. Commands preserve selection direction and Unicode cursor positions and can be undone in one step.
- **SQL editor navigation:** Ctrl+G opens a one-based line/column navigator with per-line column limits. F6/Shift+F6 moves between statements using the same MySQL DELIMITER-aware boundary scanner as execution; stored-program bodies remain a single navigation stop and malformed directives are reported.
- **SQL editor bookmarks:** Click the line-number gutter or press Ctrl+F2 to mark/unmark a line. F2/Shift+F2 navigates to the next/previous bookmark. Bookmarks are local to each query tab, follow document edits through QTextCursor anchors, and do not modify SQL text.
- **Scoped SQL completion:** Qualified-column completion resolves the innermost nested query's aliases before checking visible correlated outer scopes. An unresolved or ambiguous local alias blocks fallback to a same-named outer alias. It does not mix in table columns from unrelated sibling subqueries; the feature remains a context heuristic rather than full MySQL semantic analysis.

## What's new in this preview

- **Visual JSON execution plans:** Explain SELECT uses `EXPLAIN FORMAT=JSON` and opens an expandable plan tree with a raw JSON tab and Copy JSON action. It does not execute the original SELECT. Row counts and optimizer costs are estimates.
- **Guarded table-preview editing:** Schema Explorer supports single-cell updates only on verified transactional base-table previews and eligible non-primary-key columns. Changes remain subject to the existing manual Commit/Rollback workflow. Full rollback restores edited preview snapshots; rollback to a savepoint marks affected cached previews stale until refresh.
- **Optional stable-release update checking:** Automatic startup checks are disabled by default. A one-time Help → Check for updates action does not enable future startup requests. The app validates release tags and canonical GitHub release URLs, does all network work off the UI thread, and never downloads or installs updates automatically.
- **Accessibility contrast improvements:** The light theme's selected navigation and generic disabled-control text colors have regression checks. Generic disabled text now uses `#5D6B7B` on `#F2F5F9` (approximately 4.98:1 contrast); the selected-navigation color remains `#056C78` on `#D6E3F2` (approximately 4.71:1).
- **SQL risk advisory hardening:** Executable SQL comments are inspected by the risk advisory so comments cannot trivially hide potentially destructive SQL from the user.
- **SQL analysis and formatting:** Parseable MySQL `UPDATE`/`DELETE` statements use the SQLGlot AST to distinguish an outer `WHERE` predicate from predicates inside CTEs and subqueries. The heuristic fallback remains for unsupported syntax; this advisory is not an authorization boundary. SQL formatting now preserves multiple parsed statements and refuses scripts using MySQL-client `DELIMITER` directives rather than risking changes to stored-program boundaries.
- **Bounded result paging and full-result filtering:** The result grid loads later rows when scrolling to the bottom and earlier rows when scrolling to the top, using the existing SQLite result spool in the worker. The active grid window is capped at 5,000 rows with absolute row labels; manual Fetch +1,000 / Fetch Earlier controls handle views whose filter prevents scrolling. Paging does not rerun SQL. For ordinary row results, quick filtering scans the full fetched SQLite spool in the worker and pages through a bounded match window with original source-row labels. Full-result sorting builds a disk-backed order index, pages through a globally ordered bounded window, uses numeric-aware comparison, keeps SQL NULL at the bottom in both directions, and can be combined with filtering. Exports still include every original fetched row in MySQL fetch order. Editable table previews retain their loaded-window filter and 1,000-row cap; paging for table previews and physical-Windows performance measurements remain future work.
- **Structured result export:** The Results export menu now supports streaming JSON-array and NDJSON output in addition to CSV. JSON formats preserve MySQL fetch order, include all fetched rows rather than only the visible preview, map SQL NULL to JSON `null`, retain empty text as an empty string, and disambiguate duplicate column labels. Exports use a temporary file and atomic replacement on success.
- **Release engineering:** The Windows workflow builds the application-folder distribution, portable EXE, and installer; validates install/uninstall and packaged launch; generates SBOM, third-party license inventory, release manifest, and checksums.

## Downloadable Windows packages

The GitHub Release for this preview contains the following artifacts when the Windows package workflow completes successfully:

- **`MySQLEditor-Setup.exe`** — standard installer with Windows shortcuts and uninstaller.
- **`MySQLEditor-Portable.exe`** — portable single-file executable.
- **`MySQLEditor-Folder.zip`** — application-folder distribution.
- **`SHA256SUMS`** — SHA-256 hashes for the released packages and supporting documents.
- **`RELEASE-MANIFEST.json`** — source commit, project version, Windows build metadata, signing disclosure, and each package's relative path, byte size, and SHA-256 hash.
- **`sbom.cdx.json`** — CycloneDX dependency inventory.
- **`THIRD_PARTY_LICENSES.md`** — third-party license inventory.
- **`WINDOWS_SIGNING.md`** — signing behavior and limitations.

The workflow builds the manifest from the final files and the exact `GITHUB_SHA`; `SHA256SUMS` includes a hash of the manifest itself. These files provide provenance and integrity checks, not a safety guarantee.

## Signing status and Windows warnings

**Preview binaries are intentionally unsigned.** The configured self-signed certificate was verified by signing a disposable executable on a trusted `main` run; it was not used to sign distributed preview artifacts. The stable-tag workflow is a separate path and fails closed unless signing configuration and artifact verification succeed.

Windows may show SmartScreen or unknown-publisher warnings for these unsigned preview files. Do not bypass a warning solely because a file is hosted on GitHub. A matching SHA-256 hash detects file mismatches but does not prove software safety. A future stable build signed with the selected self-signed certificate will still not establish publisher trust on recipient PCs by default.

## Validation and known limits

The current main commit passed desktop CI, dependency-security audit, and the complete Windows packaging workflow. Automated validation covers Python 3.12/3.13/3.14 tests, disposable MySQL 8.4 integration, Windows Qt startup/preferences and recovery smoke tests, application-folder and portable EXE builds, installer install/uninstall, packaged application launch, manifest/SBOM/checksum creation, and artifact upload.

**Manual acceptance on a physical target Windows PC remains outstanding.** Runner screenshots use simulated display scaling and synthetic data. They cannot certify the actual display, screen-reader operation, Windows Credential Manager state, or the user's MySQL/TLS environment.

## Scope

This is a Windows desktop MySQL client. Android APK/AAB, SSH tunneling, cloud relay, cross-device synchronization, analytics, ads, and telemetry are not part of this preview. The app does not install or start the MySQL server.
