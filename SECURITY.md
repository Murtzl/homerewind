# Security policy

HomeRewind reads your Home Assistant configuration and can change items through
the Home Assistant API, so security reports are taken seriously.

## Reporting a vulnerability

Please do **not** open a public issue. Use GitHub's
[private vulnerability reporting](https://github.com/Murtzl/homerewind/security/advisories/new)
instead, with steps to reproduce and the HomeRewind version.

Never include real tokens, passwords, `secrets.yaml` or other personal data in
a report. Synthetic examples are enough.

## Supported versions

Only the latest release receives fixes. Update through the Home Assistant app
store.

## Scope

In scope, for example:

- A credential (token, password, API key) ending up in the HomeRewind history
  despite the denylist and credential check.
- The web UI being reachable without going through Home Assistant ingress, or
  restores being triggered cross-site.
- A restore writing anything other than the reviewed item.

Out of scope: issues that need an already compromised Home Assistant or
Supervisor, and the contents of Home Assistant backups (they include the
history by design).
