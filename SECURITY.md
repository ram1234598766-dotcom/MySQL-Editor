# Security policy — MySQL Editor desktop

## Scope

This policy covers the clean-room Windows desktop implementation under src/mysql_editor. The application connects directly from the user's computer to the configured MySQL server. It does not implement a mobile pairing service, cloud relay, telemetry endpoint or hosted account system.

## Reporting

Use GitHub's private vulnerability reporting feature where available, or open a minimal issue asking for a private channel. Do not post database passwords, production connection strings, tokens, customer data or query result rows publicly.

## Security controls and limits

- The local master password is stored as an Argon2id verifier, not reversibly. It protects this PC only and is not synchronized to other devices.
- Saved database passwords are stored through Windows Credential Manager only. No plaintext file fallback is available. After the master password is verified, the app uses the last remembered profile to reconnect automatically; missing or rejected credentials return to the connection form.
- The master password is an application-session gate, not the encryption key for Windows Credential Manager. Credential-vault security is provided by the Windows user account and operating system.
- Database passwords should never be pasted into SQL text or saved SQL files.
- TLS behavior is explicit. Automatic TLS may encrypt transport without verifying server identity. Strict mode enables certificate and hostname verification. Disabled TLS is an explicit choice for trusted local use only. Production profiles require strict identity verification; both the connection dialog and database worker enforce the rule. Statements classified medium/high also require a separate typed `PRODUCTION` confirmation before SQL submission. The database worker revalidates connection input independently of the dialog and rejects unsupported TLS labels, blank hosts/usernames, invalid ports/timeouts, and missing supplied CA files in strict mode.
- Query history is opt-in and stores SQL text when enabled.
- The separate execution audit is always enabled and stores only allowlisted statement metadata (profile/environment/schema labels, statement index, local risk label, outcome, duration, fetched/affected row counts, and warning count). It excludes SQL text, parameters, result rows, credentials, and raw driver errors; the newest 2,000 records are retained locally. Users can inspect, export, or clear it under Settings → Execution Audit. This is a local, user-modifiable troubleshooting record—not tamper-proof evidence or centralized compliance logging. Configure MySQL server-side audit facilities for authoritative activity records.
- Connection-profile bundles are versioned JSON and contain allowlisted connection metadata only. Passwords, Credential Manager identifiers, local profile IDs, and machine-specific CA file paths are excluded. Imports reject unsupported fields, duplicate JSON keys, invalid ports/timeouts/TLS settings, and Production profiles without identity-verified TLS. Imported profiles receive new local IDs and no saved credentials. Bundles are configuration templates, not signed or trusted policy packages; import only from a trusted source. They do not provide central policy enforcement or tamper-proof configuration.
- The temporary result spool can contain the query's fetched rows. Treat the local app data directory and exports as potentially sensitive. If the MySQL connection drops while a transaction outcome may be uncertain, cached table previews are marked stale and must be refreshed after reconnecting; the client does not guess whether the server committed.
- CSV exports use a temporary sibling file and only replace the destination after a complete successful write; failed exports should leave any previous destination file intact.
- Errors are redacted before display; query result contents are not emitted to telemetry because this build has no telemetry.
- Saved connection profiles carry a local environment label: Unclassified, Development, Staging, or Production. Existing profiles are migrated to Unclassified for operator review. Production and Unclassified profiles receive an additional confirmation before statements classified medium/high by the local SQL advisory are submitted.
- Environment labels and SQL risk confirmations are client-side workflow safeguards only. The classifier is heuristic, may miss side effects, and is not a reliable read-only detector or an authorization boundary. It flags selected administrative operations such as server configuration changes, replica/group-replication controls, instance cloning, locks, plugin changes, table maintenance, account/role changes, password and binary-logging changes, and dynamic prepared SQL, but that list is not exhaustive. MySQL authentication, grants/roles, server-side policy, network controls, and organization change approvals remain authoritative.
- High-impact SQL confirmations are advisory only. MySQL server grants and least-privilege accounts enforce database permissions.

## Recommended use

Use a dedicated least-privilege MySQL account, prefer identity-verified TLS on remote or untrusted networks, keep MySQL patched, back up data and review destructive SQL.

## Release checks

Build from reviewed source, audit dependencies, test packages on a clean Windows account and publish SHA-256 hashes. Only claim publisher verification after signing with a trusted code-signing certificate and verifying the final signature. CI success does not prove the install, upgrade and uninstall flows have been manually tested.
