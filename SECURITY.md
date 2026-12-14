# Security policy

## Supported versions
Only the latest stable release gets security fixes. The `edge` channel gets them first, because it tracks `main`. Older releases are not patched; upgrade instead (see `docs/install.md`).

## Reporting a vulnerability
Please report it privately through GitHub: **Security → Report a vulnerability** on this repository. Don't open a public issue.

Include:
- the version, from Settings → About this install or `/api/health`;
- how AlphaBridge is deployed;
- the steps to reproduce.

You should get an acknowledgement within a week. A fix is released as a patch version, and the advisory is published once a fixed release is out.

## Scope
AlphaBridge is a self-hosted, single-user application. The threat model is in [`docs/security.md`](docs/security.md). Findings that are especially useful:
- authentication bypass;
- reading or decrypting stored API keys or backups without `APP_SECRET`;
- path traversal or code execution through uploaded statements;
- container escape paths from the shipped configuration;
- anything that sends financial data somewhere the user didn't configure.
