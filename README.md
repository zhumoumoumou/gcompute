# gcompute

Self-hosted, single-operator job queue for Google Colab, Compute Engine and Cloud Run. An SSH stdio MCP bridge and a Chinese browser console share one PostgreSQL-backed scheduler. Workloads are versioned Python templates installed by the operator.

**Status** · Experimental. Demo mode works without any Google credentials. No cloud provisioning by default. Billing limits are estimates and can't guarantee zero charges.

## Install one relay for Codex, Antigravity and Kimi Code

Download [gcompute.pyz](https://github.com/zhumoumoumou/gcompute/releases/latest/download/gcompute.pyz) and compare its SHA-256 with the [release checksums](https://github.com/zhumoumoumou/gcompute/releases/latest/download/SHA256SUMS). Requires Python 3.11 or later. Windows uses Windows Credential Manager. macOS and Linux require Python `keyring` with an unlocked native Keychain or Secret Service. The installer never falls back to a plaintext token file.

```powershell
python -I -B gcompute.pyz install codex antigravity kimi --url https://YOUR-HOST/mcp
gcompute doctor
```

Omit the agent names to detect installed clients. The command installs a launcher in `~/.local/bin` without editing PATH. If it is outside PATH, invoke the printed launcher path. For a headless session add `--no-browser`. Open the operator console, sign in and choose **访问管理 → 配对设备**. Compare the displayed name and code to the requesting device before choosing read-only or execution and separately enabling paid work. The code expires in 10 minutes. Restart clients that cache their server list.

Antigravity and Kimi receive portable tool names such as `credits_status` and `machines_used`. The relay maps these back to the exact server names. Codex keeps `credits.status` and `machines.used`. After an update, run `gcompute sync` and reload any client that caches its server list.

All registered clients use the same OS user's credential. That includes jobs, read access and paid permissions. Local processes running as this user share this trust boundary. The client label in access logs is informational. Register separate identities for different trust levels.

| Command | Effect |
|---|---|
| `gcompute login --url https://YOUR-HOST/mcp` | Pair or reconnect after revocation. |
| `gcompute install` / `gcompute sync` | Discover and register clients. Refuse unmanaged same-name entries. |
| `gcompute doctor` | Launch each configured stdio command, initialize MCP, list tools and call `credits.status`. Does not launch an LLM. |
| `gcompute update` | Check the official release publisher, revision and asset digest before replacing the relay. |
| `gcompute logout` | Revoke the device server-side and delete its local credential. |
| `gcompute uninstall kimi` | Remove one managed registration only. |
| `gcompute uninstall` | Log out, remove managed registrations, relay and launcher. Keep backups. |

The installer manages the `gcompute` entry in `~/.codex/config.toml`, `~/.gemini/config/mcp_config.json` and `~/.kimi-code/mcp.json`, respecting CODEX_HOME and KIMI_CODE_HOME. Backups under `~/.local/share/gcompute/backups` use Windows user DPAPI or private files with mode 0600 on Unix. JSON files must contain strict JSON or be empty. Linked configuration files are refused. Project-local overrides may mask a global entry. Inspect them separately. Do not put tokens or SSH credentials in agent configuration files.

## Start

Use a dedicated, trusted Linux amd64 host with OpenSSH, Docker Compose v2, Python 3 and access to Docker via noninteractive sudo. Clone to `~/gcompute` on the host, then run:

```sh
cd ~/gcompute
sh service init
sh service up -d --build
sh service exec -T app python -m unittest -v test_engine
sh service exec -T app python check.py
```

Clone on the client as well. With a working SSH alias named `gcompute`, run `python client.py console` (or double-click `console.cmd`). For other names pass `--host ALIAS` or set `GCOMPUTE_HOST`. The client opens the loopback console over SSH and trades a one-use ticket for a session. Leave the tunnel open. Never expose port 18792 publicly. Use a dedicated browser profile if localhost on your computer is shared.

## Remote access

HTTPS is opt-in. Keep the Docker port on loopback. Terminate TLS on a dedicated host, forward only the canonical Host, clear X-Internal and forwarded client headers, disable request logs and buffering, and limit request size and rate. In the operator-controlled scheduler record, set `origin` to the exact HTTPS origin with no trailing slash, `owner_sub` to the verified Google subject and `web_client` to the Google web client ID registered for that origin. Restart the app. Never pass those fields from an unauthenticated form. SSH remains the bootstrap and recovery path.

**访问管理** issues one-time dashboard links (90 seconds), creates and rotates bearer tokens, and revokes clients. A remote client can read project-wide price, machine, cost and telemetry data. Execution clients additionally manage their own tasks. No remote token grants shell or dashboard admin rights. Only grant access to trusted operators of this project. Revocation blocks future requests and cancels queued tasks. In-flight work continues until explicitly stopped.

Point a Streamable HTTP client at `https://YOUR-HOST/mcp`. Supports bearer tokens and browser authorization with dynamic public client registration, loopback callback, S256 PKCE, owner consent and rotating refresh tokens. Scope `read` is the default. Request `execute` to submit jobs, then opt into paid work separately. Example project-local configuration:

```toml
[mcp_servers.gcompute]
url = "https://YOUR-HOST/mcp"
bearer_token_env_var = "GCOMPUTE_TOKEN"
startup_timeout_sec = 60
tool_timeout_sec = 180
```

For OAuth omit the bearer option, set `scopes = ["execute"]` if needed, then use your client's MCP login flow.

### Codex Cloud and CI

Use the standalone Python 3 `cloud_client.py` in the release archive or download the same file from the server at `/cloud_client.py`. Set `GCOMPUTE_URL` to the full HTTPS MCP URL. Choose **one** authentication path:

* Store `GCOMPUTE_TOKEN` once as an HTTP secret restricted to the exact HTTPS host. The tool sends the placeholder as a Bearer header. Do not commit credentials to a repository, place them in prompts or log HTTP headers.
* Use an existing Google OIDC connection, the HTTPS proxy external-account ADC configuration or `gcloud` and `GCOMPUTE_CALLER` set to a dedicated Google service-account email. Grant only `roles/iam.serviceAccountOpenIdTokenCreator` on that account to the connected identity. Register the immutable service-account unique ID as an `oidc` client's `sub` in the operator record. The caller account needs no project access. Allow the target host, Google auth endpoints and `iamcredentials.googleapis.com`. If the environment blocks signing ID tokens, use the scoped HTTP secret. All environments sharing that connected identity have the same access. The ID token audience must exactly equal the MCP URL.

```sh
python cloud_client.py
python cloud_client.py feeds.status
python cloud_client.py machines.used '{"limit":5}'
python cloud_client.py --stdio
```

### Renewable execution and limits

Use a separate executor trust and service account from the billing reader. `executor` has the same configuration shape as `reader` with a separate issuer and audience, subject `gcompute-executor`, key ID `gc-exec-1` and sealed `vault.executor_identity`. Google access tokens are acquired on demand and refreshed before expiry. Only assign job execution and override permissions on approved Cloud Run jobs, permission to cancel managed executions, queue object viewer/creator on dedicated buckets and the permissions needed for approved GCE templates. Scope actAs to the worker identity. Do not grant IAM administration. The execution identity takes priority over temporary personal grants. Disconnecting a personal grant leaves federated identities intact.

Set recurring per-attempt, UTC day and month budgets and concurrency in **访问管理**. Reservations use the maximum requested amount for each dispatch and retry, even on failure, without automatic refunds. They limit scheduled work and cannot guarantee final invoiced amounts. Emergency stop latches new paid dispatch off, cancels queued work and requests shutdown of managed leases on paid providers. Protected or borrowed resources are retained. Check provider state and the console for unconfirmed shutdowns. Clear the latch and explicitly enable dispatch to resume.

## MCP

Run `python /absolute/path/client.py mcp --host ALIAS` as a project-local stdio server. Allow a 60-second startup timeout. Authentication is inherited from SSH. An MCP client can use approved templates and manage all tasks in this installation. For different trust boundaries, run separate installations. The web console controls policy and account links.

Call `jobs.templates` to see the task schema, then `jobs.plan` and `jobs.submit`. A minimal MCP argument is:

```json
{"spec":{"batch":"example","key":"one","provider":"demo","template":"health","params":{"duration":4}}}
```

Use `jobs.get`, `jobs.events` and `jobs.explain` for progress. Idempotency is scoped to batch and key. Dependencies are job IDs in the same batch. `jobs.cancel` requests cancellation. `jobs.resume` starts another attempt after a confirmed terminal failure. Retrying does not restore arbitrary process memory. `batches.close` is irreversible. It drains owned compute after leases expire. `artifacts.verify` checks stored result integrity.

### Recovery and export

The console can archive closed batches to private Drive files. Set a quota project using the dashboard or the Cloud command (the active gcloud project). A worker can use `transfer.upload` with `GCOMPUTE_LEASE`, returning the metadata under `result["artifacts"]`. Only explicit GCS outputs under the matching lease can be archived. The gateway streams these files via the VPS, so plan for network charges. The upload uses resumable requests, then checks remote identity, parent, size and SHA-256. Verification works without the original bucket once uploaded. It does not scan arbitrary training directories. Preserve the source if a transfer fails.

Use `checkpoints.Checkpoints` inside GCS workers to publish immutable JSON progress up to 1 MiB. Names include the job and request digest. Store large optimizer and RNG states as separately verified objects and include their manifest in progress. The example `checkpoint` template with `{"interrupt_once":true}` intentionally fails once at step 2. Retry the same job to resume and export a proof. No automatic retraining or assumption that an inference file is a complete checkpoint.

The optional console health checks require an idle account/queue and explicit consent. They isolate a single job and restore policy on completion or timeout, even if the console disconnects. Cloud Run still needs a configured pool and confirmed budget. The SSH tunnel retries after disconnections. Session cookies can survive a service upgrade until expiry or logout.

## Controls

### Caller-directed machine selection

Start `python client.py mcp --host ALIAS --query-only` for a discovery-only MCP tool list. This limits exposed tools, not the privileges of the underlying SSH login. Do not share an operator SSH key. Machine queries never allocate, adopt or delete an instance. No LLM runs in this path. The caller chooses the provider, pool, device order and whether a new allocation is allowed.

| MCP operation | Input examples | Meaning |
|---|---|---|
| `machines.used` | `{"provider":"colab"}`, `{"batch":"example"}` | Local allocation history including unsuccessful attempts, references, active jobs and timestamps. Demo rows are hidden by default. |
| `machines.live` | `{"provider":"gce"}`, `{"provider":"colab"}` | Current provider assignments or project instances, including instances outside pools. Only selected metadata is returned. |
| `machines.search` | `{"view":"pools"}`, `{"view":"discovered"}`, `{"view":"reference"}` | Registered pool settings, timestamped observations or dated public example prices. |
| `machines.search` | `{"view":"zones"}`, `{"view":"types","zone":"us-central1-a","q":"g2-"}`, `{"view":"accelerators","zone":"us-central1-a"}`, `{"view":"quotas","region":"us-central1","q":"GPU"}` | Provider listings and quota. Project defaults to the connected gcloud project. Explicit projects must be connected or registered in a pool. Requires a current Cloud grant but no permission to provision in the scheduler. |
| `costs.report` | `{"batch":"example"}`, `{"resource_id":"gc-…"}`, `{"job_id":"…"}` | Read estimates, reservations, attempts and imported bill amounts separately. |

Pass `offset` and `limit` to paginate. A machine type, accelerator listing or quota is not a capacity guarantee. Historical resources are not proof of availability. The [reference prices](https://cloud.google.com/products/compute/pricing/accelerator-optimized) are a December 29, 2026 Iowa snapshot for six shapes, not live quotes or a budget source. Check [hardware specifications](https://docs.cloud.google.com/compute/docs/accelerator-optimized-machines) and verify applicable prices at dispatch.

Use `jobs.plan` for a dry run. To pin a managed machine set `resource_id`, `mode: "reuse_only"` and the same batch, provider, pool and device. A mismatch blocks the plan. Retirement cancels queued pinned work instead of switching machines. Without a pin, compatible instances may be reused. Colab uses the caller's ordered list among eligible devices, without cost or speed scoring. Old `optimize: cost/speed` requests must supply an explicit device order instead. GCP execution still requires an approved pool and a budget. Discovery grants no execution rights.

### Price, billing and telemetry queries

The **原始数据** page and the query-only MCP bridge expose the same observations. Queries never alter a pool, refresh an invoice, increase a budget or choose a machine. Check `feeds.status` first. An empty page, a stale snapshot and zero usage have different meanings.

| MCP operation | Example input | Data and scope |
|---|---|---|
| `feeds.status` | `{}` | Last good refresh, next scheduled refresh, errors, source row counts, newest export, reader mode and scan cap. |
| `prices.skus` | `{"service":"compute","region":"us-central1","q":"L4 Spot"}` | Catalog v1 USD rows for `compute`, `run`, `network`, `storage` or `bigquery`. Filter by exact `usage_type` or `sku_id`. Each service refreshes every six hours. Failed refreshes preserve the prior snapshot. |
| `prices.get` | `{"sku_id":"AEC2-3D5C-61BF"}` | Direct public Pricing v2beta request. Inspect the raw unit, consumption model and tiers. Public rates can change and exclude account-specific credits. |
| `prices.calculate` | `{"parts":[{"sku_id":"AEC2-3D5C-61BF","quantity":"1","unit":"h"}],"region":"us-central1"}` | Decimal multiplication of explicitly supplied single-tier catalog quantities. The example covers just one component. Include CPU, RAM, disks and traffic separately as applicable. |
| `costs.lines` | `{"invoice_month":"202612","limit":10}` | Selected native fields from the project view with signed credits, usage, currency, resource and SKU. Optional `since` / `until` filter usage start in Unix seconds, end exclusive. |
| `metrics.attempts` | `{"provider":"gce"}` | Per-attempt timestamps, device and numeric counters available from receipts. |
| `metrics.samples` | `{"source":"controller","limit":10}` | Numeric samples and deltas between points in this page, newest first. Use `since_ms` / `until_ms`, `job_id`, `attempt` or `resource_id`. Freeze the end time when paging live data. |
| `metrics.cloud` | `{"resource_id":"gc-…","metric":"instance/cpu/utilization"}` | On-demand Cloud Monitoring series for a managed GCE instance or Cloud Run Job. Omit the metric to list names. Use `since` / `until` in Unix seconds, at most 24 hours. Repeat the interval with `cursor` set to `nextPageToken`. |

The local tables accept `offset` and `limit` up to 100 rows per page and return `next_offset`. Sample retention in PostgreSQL is 30 days. Controller cgroup samples run every 30 seconds. Colab account refreshes record CU and active count. Workers sample Linux counters and available NVIDIA readings about every five seconds. These include shared host, cgroup, network namespace and device measurements. Missing drivers, short runs or interruptions can leave gaps. Colab returns the last 48 samples with the receipt. GCE and Cloud Run upload immutable batches of 12 points and flush on exit. The controller reads them about every 45 seconds and on completion. Apply bucket lifecycle rules to telemetry objects as well. Older workers still provide receipts but need a rebuild including `sampling.py` for worker sampling.

Catalog and monitoring can use a temporary Cloud grant. For continuous collection use a dedicated reader isolated from execution. `reader.py` supports a pinned-JWKS workload identity pool with exact subject `usage-reader`, signing key ID `gc-reader-1` and optional service-account impersonation. The operator provisions the trust outside the dashboard, stores the signing PEM encrypted with `providers.seal` as `vault.meter_identity` and sets `reader` fields `issuer`, `audience`, `project` and optionally `account`. Grant only service usage, time series read and query jobs creation as needed. Personal disconnect preserves the dedicated reader. Disable the workload identity provider to revoke its ability to mint new tokens.

For unattended billing set `dataset`, `view`, `location` and `cap` (maximum billed bytes per query) in the reader configuration. [Enable detailed usage export](https://docs.cloud.google.com/billing/docs/how-to/export-data-bigquery-setup) separately. Grant the reader access only to an [authorized view](https://docs.cloud.google.com/bigquery/docs/authorized-views) in a separate dataset. Restrict the view to one literal project ID and project only billing fields. Use `project.id AS project_id`, `export_time`, `usage_start_time`, `usage_end_time`, `cost`, `currency`, signed `credits` entries with `amount`, `invoice_month`, `region`, `sku_id`, `sku_name`, `service_id`, `resource_name`, `resource_global_name` and an optional `resource_label`. Do not expose arbitrary labels, principals or credentials. The service checks project identity in SQL and on every row. No MCP argument accepts SQL, view names or projects for this feed.

Hourly queries replay a six-hour overlap by export time, keep corrections and identical line multiplicity, and commit only complete results. BigQuery storage and query charges may apply. A byte cap rejects oversized queries and preserves the last successful data. Pause scheduled reads under **原始数据 → 数据源**. Pausing reads leaves the Google export in place. `costs.report` uses one ledger per request. `source=auto` prefers synchronized data once present. Select `bigquery` or `manual` explicitly for reconciliation. The USD report excludes other currencies and returns their line count. Raw lines retain them.

### Cost attribution

Import **normalized USD rows** in the console under 费用归因. Preview first. Do not upload login details or raw exports. Map the [detailed billing export](https://docs.cloud.google.com/billing/docs/how-to/export-data-bigquery-tables/detailed-usage) to one stable line ID per charge, preserving separate correction lines. Use cost before credits and positive discount amounts. Categories are `cpu, ram, gpu, network, storage, other`. Example format:

```csv
line_id,category,cost_usd,credit_usd,resource_id,job_id,attempt
invoice-example-1,network,0.15,0.05,,,
```

Match an attempt with the scheduler job ID and 1-based attempt number. A managed resource ID, numeric GCE instance/boot disk ID or captured Cloud Run execution path can also be matched. A shared charge stays at resource/batch level. Unmatched rows remain separate. Missing bills are unknown, never inferred from reservations. Import is append-only, validates the preview and ignores identical duplicate lines. Conflicting IDs are rejected. Limit 2,000 lines per import and 10,000 per installation. Estimates and manual imports do not change provider balances. Manual imports do not trigger BigQuery requests.

The responsive console separates activity, queue, leases, pools, budgets, archives, events and settings. Trends use the last active time interval, counting overlapping attempts separately. Success rate excludes cancellations. A stale Colab balance is marked until refreshed. The GCP pool check reads an existing template or job and tests the controller's bucket permissions. It does not create resources or attest to the permissions inside the remote worker.

### Single-device workers

* For persistent Colab kernels or GCE workers with PyTorch, select the **resident** example. It keeps one loaded model per slot, segregated by batch, template digest, cache key and template-supplied model identity. Use an immutable weights digest, dtype, device and adapter set for the identity of real models. A miss evicts the previous model. Plain templates use a separate process on GCE. Cloud Run jobs have no cross-execution memory guarantee.
* The **train** example requires PyTorch with NumPy on a GCS worker. It saves model, AdamW, scheduler, gradient scaler, training mode and RNG state at a step boundary, then publishes a generation-pinned manifest. Set `interrupt_once` to true to stop at step 8, then retry the same job. For your own trainer use `training.TrainingStore`, include exact dataset and recipe fingerprints, and supply a sampler with state methods for shuffled streams. Only load checkpoints produced by a trusted worker and bucket. Distributed and mid-gradient recovery are outside this example.
* Interrupted Drive uploads save an encrypted resumable session on the server. Re-run archive to check the server offset and continue. The worker download cache pins object generations and checks individual saved chunks before resuming. Private loopback CI tests drop TCP connections during download and upload without contacting Google.
* The default controller image has no PyTorch installation. Install PyTorch only in a compatible compute runtime. Rebuild the remote worker image when updating templates, `resident.py`, `training.py`, `sampling.py` or `worker.py`. Worker deployments and the SSH client are not modified by server auto-update.

* Colab — connect Google in the console. OAuth uses the installed Google Colab CLI client, loopback callback, PKCE and encrypted server-side grant storage. The scopes include Colab, identity and app-scoped Drive files. An idle, manually confirmed session can be borrowed, never auto-stopped. New allocations need policy approval, `reuse_or_create` and a CU cap. A borrowed runtime remains billable after release. Only one writer per kernel. Unconfirmed actions freeze leases pending review.
* Cloud — `python client.py cloud` uses an already authenticated local gcloud CLI to forward a short-lived bearer token over SSH. This grants the VPS the token's permissions. Use a dedicated least-privilege identity. The service keeps the token encrypted for use for up to 50 minutes or earlier provider expiry. Register a pool, recent confirmed credit, explicit cost estimates and a per-task maximum. The server reserves the full maximum until manual reconciliation. No implicit Colab to GCP fallback.
* Data — no passwords, tokens, personal data or signed URLs in params or results. Treat all installed templates as trusted code. The VPS operator, Docker administrators and SSH user have full control. Protect the generated host-only `.state/env` and back it up securely together with PostgreSQL. Never commit it.
* Templates — add a reviewed file under `templates/`, reading `params` and `job_id` and assigning a JSON-serializable `result` below 60 KB. Build the same revision on all workers. Demo simulates the lifecycle without running the template. CUDA examples need PyTorch on the worker. The scheduler is independent of task content.
* Limits — one scheduler instance per database. The current small-installation design serializes state mutations, keeps 2,000 recent events and retains job receipts. Unknown leases block new conflicting work. Data loss, preemption or externally changed credentials can require manual recovery.

CI builds and tests the image on pull requests. Successful main builds publish a compressed Docker image and SHA-256 in GitHub Releases. Review updates before opting in on a host.

## Distribution and opt-in upgrades

The [latest release](https://github.com/zhumoumoumou/gcompute/releases/latest) includes an amd64 server image, a Python/OpenSSH client ZIP and checksums. The release job only runs for main and uses the repository token. No host key or cloud grant is needed in CI.

On a trusted host with systemd user sessions, curl, Python 3.11+ and sudo Docker, run `touch .state/follow && sh follow` after the initial service install. This starts a project-specific transient user timer. It polls about every five minutes. A reboot clears the timer. The next client connection re-arms it, or run `sh follow` on the host. Docker's restart policy covers the app and database separately.

* The updater checks the upstream repository ID, main HEAD, successful workflow, release actor, asset digest and image label. This relies on trust in the upstream repository, GitHub and HTTPS. Only opt in if you trust maintainers with the code that handles your Google grants. Forks should review and change the pinned upstream before enabling.
* New tasks wait during the cutover. Active or uncertain leases and any unreleased workers block replacement. Connected stdio clients may need to reconnect. The release is accepted after database health, revision and session checks. Failed checks trigger an image rollback. Database migrations are outside this mechanism.
* `touch .state/hold` pauses future updates. `journalctl --user -u gcompute-refresh.service` shows attempts. `python3 -B update.py` runs an immediate check. Host scripts, client and Compose config stay under operator control. A failed revision stays blocked in `.state/failed` pending review.

## Cloud worker contract

Use a dedicated bucket per trusted environment. Give the worker identity only the data access required for the queue and templates. Jobs and receipts live under `gcompute/<lane>/<lease>` with create-only claims. The compute image and scheduler must contain identical template files. Do not edit running machines by hand. Set object retention and lifecycle according to data ownership.

* Cloud Run must be a preconfigured **Job** running `python worker.py` with zero platform retries. Pool name is the Job name and zone is its region. The submitter needs permission to run with overrides. The service passes the bucket and lease through environment overrides.
* GCE requires an approved global instance template with one disposable boot disk, worker dependencies and boot service running `python worker.py` with `GCOMPUTE_BUCKET`. Set `GCOMPUTE_SLOTS` to the pool slot count, at most one per GPU. The VM's own name identifies its lane. Do not use a template containing persistent output disks or external side effects. The scheduler uses a provider-side runtime limit. An interrupted job is quarantined pending reconciliation, not automatically reissued.
* The transfer template takes `assets` entries with `object` under `gcompute/inputs/`, `size` in bytes and `sha256`. The Linux worker reuses verified content under `GCOMPUTE_CACHE`, resuming chunks by pinned object generation. Schedule only trusted manifests and bound cache volume size. Never store sole copies of deliverables on disposable disks.
* Console and MCP users have different actions but share one operator account. No arbitrary code submission or multi-tenant isolation. High-memory shapes, availability and consumption rates vary. Verify actual charges and uploaded deliverables separately.
