# Security model and limitations

## Boundary

The GitHub repository may be public; only original source, fixed templates,
documentation, and synthetic tests belong in it. Never push the live audit
database, credential files, current hosted service identifiers or logs.

- API tokens remain in local private configuration. TLS validation is enabled;
  authenticated API calls use fixed origins, reject redirects, sanitize errors
  and impose response limits. Credentials are not sent to a model or printed.
- Model calls have no tools. Generated code is treated as untrusted data. Paths
  are restricted to three declared files, possible credentials are screened,
  and Python syntax is compiled but never executed by the Linux coordinator.
  The model cannot change trusted CI/release scripts.
- The untrusted project's generated code and tests execute in GitHub-hosted
  read-only PR/test jobs, with no user secrets, no custom runners and no
  persisted checkout credentials. The write-scoped release job is isolated
  from testing; it packages source as data and verifies published bytes; never
  executes model-generated code. Built-in job permissions do not prevent all
  untrusted code/network risk. Do not place sensitive data or repository secrets
  in generated project repositories.
- A single coordinator claims a durable OS process lock and SQLite run state.
  Stale state does not justify starting a second run. Pause stops at the next
  checkpoint; it cannot undo a request already in flight.
- Privacy: dashboard binds IPv4 loopback, requires constant-time password
  comparison, restricts Host/Origin, protects mutations with CSRF token and
  uses a restrictive CSP. Audit data is private local state. Use SSH tunneling.
  Do not use it as a multi-tenant or internet-facing web service.
- Merge method is squash, with expected head SHA. Require matching repo,
  branch, base, independent review, exact-head passing CI, no blocking reviews,
  mergeability, and a Lead decision. No branch deletion, force push, auto-merge
  or bypass. A regular GitHub merge request still obeys server-side rules.

## Remaining risks and operator responsibilities

This is not a formal security audit. Secret-pattern detection is heuristic;
never provide private data to upstream models. Model reviews may miss logic
errors, dangerous code, dependency vulnerabilities and malicious behavior.
Read-only GitHub CI is useful but not a complete sandbox; generated tests can
be inadequate or dishonest. Review source manually before using releases.
Production publishing trusts the protected main branch: configure GitHub
branch rules/required checks and a separate genuine merge identity before
enabling autonomous Lead merge. A shared account or broad PAT cannot enforce
role separation at the GitHub identity layer. Restrict owner/provisioning
credentials, enable secret scanning and revoke/rotate suspected credentials.
Use private repos until explicitly approved for public publication.

Local systemd user services are not separate OS security principals; anyone
with the same account's privileges can access stored secrets, edit code and
change services. Use a dedicated non-root account, no unnecessary sudo, and
restrict host access. The dashboard and runner use different environment files
but share filesystem identity; higher-assurance deployments should isolate
credentials and the control plane under separate service identities. Keep OS
and runtime updated. No secrets are required to run the unit tests.

Report suspected vulnerabilities privately; do not include tokens, personal
data or operational logs in public GitHub issues.
