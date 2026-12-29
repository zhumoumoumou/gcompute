# gcompute

Self-hosted, single-operator job queue for Google Colab, Compute Engine and Cloud Run. An SSH stdio MCP bridge and a Chinese browser console share one PostgreSQL-backed scheduler. Workloads are versioned Python templates installed by the operator.

**Status** · Experimental. Demo mode works without any Google credentials. No cloud provisioning by default. Billing limits are estimates and can't guarantee zero charges.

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

## MCP

Run `python /absolute/path/client.py mcp --host ALIAS` as a project-local stdio server. Allow a 60-second startup timeout. Authentication is inherited from SSH. An MCP client can use approved templates and manage all tasks in this installation. For different trust boundaries, run separate installations. The web console controls policy and account links.

Call `jobs.templates` to see the task schema, then `jobs.plan` and `jobs.submit`. A minimal MCP argument is:

```json
{"spec":{"batch":"example","key":"one","provider":"demo","template":"health","params":{"duration":4}}}
```

Use `jobs.get`, `jobs.events` and `jobs.explain` for progress. Idempotency is scoped to batch and key. Dependencies are job IDs in the same batch. `jobs.cancel` waits for confirmation. `jobs.resume` starts another attempt after a confirmed terminal failure. Retrying does not restore arbitrary process memory. `batches.close` is irreversible. It drains owned compute after leases expire. `artifacts.verify` checks stored result integrity. The optional Drive archive covers **result receipts only**, not the original large artifacts.

## Controls

* Colab — connect Google in the console. OAuth uses the installed Google Colab CLI client, loopback callback, PKCE and encrypted server-side grant storage. The scopes include Colab, identity and app-scoped Drive files. An idle, manually confirmed session can be borrowed, never auto-stopped. New allocations need policy approval, `reuse_or_create` and a CU cap. A borrowed runtime remains billable after release. Only one writer per kernel. Unconfirmed actions freeze leases pending review.
* Cloud — `python client.py cloud` uses an already authenticated local gcloud CLI to forward a short-lived bearer token over SSH. This grants the VPS the token's permissions. Use a dedicated least-privilege identity. The service keeps the token encrypted for use for up to 50 minutes or earlier provider expiry. Register a pool, recent confirmed credit, explicit cost estimates and a per-task maximum. The server reserves the full maximum until manual reconciliation. No implicit Colab to GCP fallback.
* Data — no passwords, tokens, personal data or signed URLs in params or results. Treat all installed templates as trusted code. The VPS operator, Docker administrators and SSH user have full control. Protect the generated host-only `.state/env` and back it up securely together with PostgreSQL. Never commit it.
* Templates — add a reviewed file under `templates/`, reading `params` and `job_id` and assigning a JSON-serializable `result` below 60 KB. Build the same revision on all workers. Demo simulates the lifecycle without running the template. CUDA examples need PyTorch on the worker. The scheduler is independent of task content.
* Limits — one scheduler instance per database. The current small-installation design serializes state mutations, keeps 2,000 recent events and retains job receipts. Unknown leases block new conflicting work. Data loss, preemption or externally changed credentials can require manual recovery.

CI builds and tests the image on pull requests. Successful main builds publish a compressed Docker image and SHA-256 in GitHub Releases. Review updates before opting in on a host.
