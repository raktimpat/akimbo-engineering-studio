# Akimbo Engineering Studio — portable Linux edition

An independent, self-hostable control plane and delivery runner for the six-role
studio. This is a clean-room Python port of the existing studio workflow, not a
backup of its hosted database or ChatGPT subscription. It starts with empty
state. Existing hosted projects and schedules are not modified. Run only one
control plane for a given project/namespace; do not run the hosted and local
studios against the same projects.

## What it does

- Project Lead selects one small original project. Project Manager reserves a
  unique dedicated repository and opens an acceptance ticket. AI Engineer and
  Production Engineer independently review approach, edge cases and packaging.
- Software Engineer generates original source. Independent QA and Lead model
  calls use fresh contexts and the remotely verified PR source. These are
  **role-specific stateless model calls**, not independently authenticated
  human reviewers or long-lived agents. Model responses are advisory.
- Persistent SQLite state, a unique active-project constraint, and a Linux
  process lock ensure no overlapping cycles. An unfinished project resumes on
  the next cycle. A crashed run requires explicit confirmation and recovery.
- Feature-branch-only commits, immutable generated file allowlist, bounded
  repairs after model review rejection, independent QA review recorded on
  GitHub, exact-head CI and Lead approval before a regular PR merge. The runner
  will not auto-enable merge, push to the default branch, force-push, or bypass
  GitHub rules. It does not create another project after releasing one.
- A trusted GitHub Actions workflow runs unit tests and package smoke tests with
  read-only permissions, publishes a versioned zipapp and checksum only after
  main-branch tests pass, verifies downloads, and records actual tag/assets
  and CI evidence in the dashboard.
- Local authenticated dashboard with manual run, pause/resume, stale-run recovery,
  current task/heartbeat, actual systemd timer observation, portfolio and audit log.
  The audit database retains events; the dashboard shows the latest 500.

**Supported first deployment profile:** an offline Python 3.10+ standard-library
CLI, delivered as a downloadable GitHub Release. This deliberately constrains
generated files and prevents the local runner from executing them. Frontend,
GitHub Pages, backend containers, cloud provisioning and arbitrary dependency
installation are **not implemented** in this portable edition. Add a reviewed
trusted profile before allowing those. The hosted studio's Pages policy remains
unchanged. A blocked CI or permission failure stays blocked; do not invent a
release or bypass protection. Rejection repair is capped at three attempts;
unresolved build or CI failures need operator inspection.

## Setup on a Linux host

Requires Python 3.10+, Linux (flock), systemd user services and outbound HTTPS
access to api.github.com and api.openai.com. No pip dependencies. A dedicated
non-root Linux user with its own home directory is recommended.

From the repository root after reviewing/merging the portable-source PR:

```sh
umask 077
install -d -m 700 ~/.local/share/akimbo-studio ~/.config/akimbo ~/.local/state/akimbo-studio
install -d -m 700 ~/.config/systemd/user
cp -r portable/akimbo ~/.local/share/akimbo-studio/
install -m 600 portable/runner.env.example ~/.config/akimbo/runner.env
install -m 600 portable/dashboard.env.example ~/.config/akimbo/dashboard.env
install -m 644 portable/systemd/* ~/.config/systemd/user/
```

Edit the two private environment files **on that host**, using a local editor.
Do not copy the files into this repository. Set:

- `STUDIO_OWNER`: dedicated GitHub account login which will own projects.
- `STUDIO_MODEL`: a model available to your OpenAI API project that supports
  Responses API JSON-object output. Set a conservative API usage budget and
  monitor charges; ChatGPT subscription access is not an API key.
- `OPENAI_API_KEY`: API project key. No key is included in this repository.
- `GITHUB_DEV_TOKEN`: credential for the owner, capable of creating private
  repositories and writing contents/workflows, issues, reviews, PRs, and reading
  Actions/checks/releases. Use the narrowest supported permissions and restrict
  the token to a dedicated account/organization. A token scoped to one existing
  repo generally cannot provision new repos; use an appropriate provisioning
  credential or manually resolve the blocker. Never grant a bypass role.
- `GITHUB_LEAD_TOKEN`: separate, explicitly authorized merge credential for
  new project repos, only needed if `STUDIO_ENABLE_LEAD_MERGE=1`.
  By default the role records approval but leaves the PR unmerged for the
  operator. GitHub identities may be the same; comments state the role, not
  a fabricated second identity. For independent enforcement, use a genuine
  separate Lead identity with GitHub branch rules requiring successful checks,
  review, and restricting who can merge. Do not give either token bypass access.
- `STUDIO_PUBLIC_PROJECTS=0` is the default. Only set 1 if you deliberately
  authorize future project source, tickets, PRs and releases to be public.
- `STUDIO_PASSWORD`: unique random dashboard password, at least 20 characters.
  Dashboard credentials are separate from worker credentials.

```sh
systemctl --user daemon-reload
systemctl --user enable --now akimbo-dashboard.service
systemctl --user start akimbo-manual.service
systemctl --user status akimbo-manual.service
# Enable independent daily schedule only when you are ready:
systemctl --user enable --now akimbo-delivery.timer
systemctl --user list-timers akimbo-delivery.timer
```

The supplied timer is daily 09:00 Asia/Kolkata. It is not installed or enabled
by the hosted ChatGPT schedule. If a user service needs to survive logout, ask
the host administrator to configure user lingering according to local policy.
A manual run does not change the timer.

The dashboard listens only on `127.0.0.1:8765`. Open
http://127.0.0.1:8765 on that Linux machine, or establish an SSH local forward
from your workstation (substitute your own SSH host):

```sh
ssh -L 8765:127.0.0.1:8765 user@linux-host
```

Log in as `owner` using the local dashboard password. Do not expose this
loopback HTTP server on the internet, GitHub Pages or an untrusted proxy.

## Operations

```sh
cd ~/.local/share/akimbo-studio
python3 -m akimbo status
python3 -m akimbo pause
python3 -m akimbo resume
# ONLY after confirming the previous service stopped:
systemctl --user status akimbo-delivery.service akimbo-manual.service
python3 -m akimbo recover --confirmed-stopped
```

A pending CI check returns blocked; rerun manually or wait for the timer.
A crash between remote writes is reconciled against the reserved repository,
issue, branch, or PR where possible. If remote state is ambiguous, stop and
inspect it. A partially created release/tag is never deleted or overwritten.
If there is an external branch change, stale approval, failed CI, unavailable
GitHub permission, or missing artifact metadata, inspect manually rather than
bypassing the check. Take backups of the private state directory while the
runner is stopped; never commit it. Do not modify the database to bypass gates.

## Verify the portable code

```sh
cd portable
python3 -m unittest discover -s tests -v
```

The tests use mock GitHub/model calls and real SQLite/file/process locks and
deterministic packaging. No real credentials or paid API calls are required.
Live provisioning, provider permissions, Actions availability and systemd on
your selected Linux host must be validated after setup. See SECURITY.md.
