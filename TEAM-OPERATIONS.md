# Team Operations and Production Use

This guide describes how to evaluate and operate MySQL Editor in a development team. It is deliberately explicit about the difference between local user-interface safeguards and controls enforced by MySQL or an organization's change-management systems.

## Product scope

## Distributing workstation connection profiles

MySQL Editor can export and import versioned, credential-free JSON profile bundles. Teams can use these files to standardize profile names, host/port targets, schemas, environments, TLS mode, and connection timeouts across workstations. The bundle intentionally excludes passwords, Windows Credential Manager identifiers, local profile IDs, and CA file paths. Every recipient gets new local profile IDs, enters their own MySQL credentials, and configures any workstation-specific CA certificate path. Production bundles are accepted only with identity-verified TLS. Imports are validated and inserted as one local transaction; duplicate names are renamed rather than overwritten. These bundles are convenient configuration handoffs, not signed policy, centralized management, SSO, or an authorization boundary.


MySQL Editor is a **local-first Windows desktop SQL workbench** for developers, database engineers, DBAs, and data operators who work directly with MySQL. The application connects from the user's Windows workstation to the configured MySQL server. It does not require a hosted account, cloud relay, central workspace, agent, telemetry service, or synchronization backend.

The current product is a pre-release desktop application. It is not an enterprise identity provider, centralized database access gateway, migration orchestrator, compliance archive, or organization-wide policy service.

## Connection environments

Connection profiles can be labelled:

| Environment | Intended use | Local SQL confirmation |
|---|---|---|
| Unclassified | Existing profiles awaiting review or targets that have not been categorized | Confirms statements the local advisory identifies as potentially mutating |
| Development | Personal or shared developer databases | Existing high-impact SQL warning remains in place |
| Staging | Pre-production validation and release rehearsal | Existing high-impact SQL warning remains in place |
| Production | Live business data and production services | Confirms statements the local advisory identifies as potentially mutating |

New profiles default to **Development**. Profiles from earlier settings databases are migrated as **Unclassified**, not guessed to be Development. Review and assign an environment to every legacy profile.

The selected environment appears in the connection selector, connection indicator, dashboard target, and query-tab connection identity. A query tab bound to another profile, endpoint, username, TLS mode, or environment requires the existing explicit target confirmation before execution. Production profiles are only allowed to connect with **Verify server identity** enabled; both the dialog and database worker enforce this policy. A supplied private CA path must exist before the driver is called, while an empty CA path allows the driver's configured trust roots to be used.

### What the production confirmation does—and does not do

For Production and Unclassified profiles, the client evaluates every statement using its local SQL risk advisory. When it labels a statement medium or high risk, MySQL Editor shows the profile, server, schema, statement number, risk category, and explanation before submission. For Production, the operator must also type the exact word `PRODUCTION` in a second confirmation step. Cancelling or entering a different phrase prevents submission. Statements classified as low risk by the heuristic do not trigger this additional confirmation. That label is not proof that a statement has no side effects; the advisory is intentionally described as a heuristic, not a complete MySQL semantic analysis.

This is a **client-side interaction safeguard**, not an authorization system. The advisory also flags selected server-control and table-maintenance operations, including persistent server settings, replica/group-replication controls, instance cloning, locks, plugin changes, and table maintenance, but its coverage is not exhaustive. SQL classification is heuristic and cannot prove that a statement is harmless. It may miss an operation or flag a statement that an organization considers safe. Users can alter or replace client software, and another SQL client can bypass the prompt. The database server's authentication, grants, roles, network policy, and audit configuration remain authoritative.

## Recommended organization controls

Use multiple layers rather than relying on a desktop confirmation:

1. **Separate identities by environment.** Create distinct MySQL accounts for development, staging, and production. Do not reuse a root or unrestricted administrative account for everyday SQL work.
2. **Apply least privilege on the server.** Give routine production users read-only grants where possible. Provision write or DDL permissions only to named operators who need them. Keep emergency administration credentials separate from normal profiles.
3. **Verify server identity.** Production profiles require **Verify server identity**; the app refuses to connect them with Automatic TLS or TLS Disabled. Provide a trusted CA file when the server uses a private certificate authority, or use the system trust roots where appropriate. Automatic TLS negotiates encryption when supported but does not verify the server identity. The worker independently rejects unknown TLS labels, invalid ports/timeouts, blank host/user values, and missing supplied CA files in strict mode. Do not disable TLS for remote production connections.
4. **Control changes outside the editor.** Require reviewed, version-controlled SQL changes, an approval process, backups, rollback plans, and a documented deployment window for production schema/data changes.
5. **Monitor on the server.** Configure MySQL audit facilities, database activity monitoring, backups, alerting, and retention through your established infrastructure. The local query history is not a central audit record.
6. **Protect workstation data.** Enforce Windows account protection, disk encryption, endpoint protection, patching, screen locking, and appropriate folder/backup access controls.

The environment label does not configure server privileges, TLS certificates, firewalls, backups, approvals, or monitoring automatically.

## Schema deployment and migration review

The **Query → Compare schemas…** workflow is a read-only aid for comparing two schemas visible to the current MySQL account on the same active server. It reads SHOW CREATE definitions and bounded column, index, and foreign-key metadata—not table rows. Changed tables receive structural deltas and advisory migration-risk labels; these are review signals, not a semantic migration validator. The draft covers only source-only base tables, rewrites local foreign-key references to the destination schema, and orders referenced parent tables before dependent tables. Cyclic, unresolved, invisible, or unbuildable dependency chains (and their dependents) are withheld rather than emitted in an unreliable order. Each generated table statement is also available in its object row for focused review. Risk labels are advisory; review the complete DDL for engine, partitioning, CHECK constraints, table options, DEFINER/SQL SECURITY clauses, grants, data compatibility, locks, and application ordering yourself. It does not generate ALTER/DROP, view creation, data-copy, routine/trigger/event, grant, or cross-server migration SQL. Run generated DDL only through the organization's established backup, approval, staging verification, and production deployment process. The comparison tool does not execute or approve migrations.

## Local data and privacy

- Connection metadata is stored in the current Windows user's local application data. Database passwords, when saved, are stored through Windows Credential Manager; the application has no plaintext password-file fallback.
- The local master password is a device-local application unlock gate. It is not an organization identity, shared vault, or cross-device encryption key.
- Query history is opt-in, stored locally, and uses heuristic secret redaction. Redaction is not guaranteed to recognize every secret pattern. Do not treat local history as a complete or tamper-evident record.
- The always-on execution audit retains up to 2,000 metadata-only statement events locally. It excludes SQL text, parameters, result rows, credentials, and raw driver errors; users can search, export visible records to CSV, or clear the log in Settings → Execution Audit. It is a workstation troubleshooting aid, not a tamper-proof or centralized compliance record. Use MySQL server-side auditing and your organization's monitoring platform for authoritative records.
- Query results are temporarily spooled to a local SQLite cache while the worker is active. The cache is removed when the worker shuts down; treat it as sensitive while it exists.
- CSV, JSON, NDJSON, and XLSX exports contain the selected result data. Choose approved destinations and apply the organization's retention and access-control requirements.
- The application does not send SQL text, database credentials, query results, or history to a hosted service. Optional update checks contact public GitHub release metadata; they are disabled at startup by default.

Refer to [SECURITY.md](SECURITY.md) and [PRIVACY_POLICY.md](PRIVACY_POLICY.md) for the repository's security and privacy statements.

## Current organization-level gaps

The current desktop product does not provide:

- SSO, identity federation, or centrally managed user lifecycle.
- Centralized RBAC, group membership, or policy distribution.
- Shared team connections, a cloud-synchronized workspace, or a managed secrets vault.
- Central audit logs, tamper-evident query approvals, or organization-wide query history.
- A migration/deployment approval engine or production change orchestration.
- Compliance certification, contractual support SLAs, or a managed enterprise control plane.

Organizations that require these capabilities must provide them through existing infrastructure or evaluate whether this product is suitable for their control requirements. Do not interpret the local environment labels or confirmation dialogs as substitutes.

## Adoption checklist

Before introducing MySQL Editor to a team:

- [ ] Confirm the supported Windows version, Python/runtime or package channel, and target MySQL versions.
- [ ] Read the release notes and validate the exact package on a representative workstation.
- [ ] Assign every connection profile an accurate environment label; explicitly review legacy Unclassified profiles.
- [ ] Use separate least-privilege MySQL accounts for development, staging, production, and administration.
- [ ] Configure and test production certificate/hostname verification.
- [ ] Decide whether local query history is appropriate on managed workstations.
- [ ] Define approved export locations, data retention, and endpoint backup policies.
- [ ] Document SQL review, backup, rollback, and production change-approval procedures outside the application.
- [ ] Review the project's license and release signing status before redistribution or commercial deployment.

## Release and licensing status

The repository currently describes MySQL Editor as a **pre-release** Windows desktop application. A CI pass is evidence for the checks in that workflow, not proof of production certification or compatibility with every database environment. Preview packages may be unsigned; verify the signing status of the exact artifact before distribution.

The repository currently has no declared license file at its root. Before internal redistribution beyond applicable repository-hosting permissions, bundling, modification, or commercial use, the project owner should select and publish an appropriate license and obtain any review required by the organization.

