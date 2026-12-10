# Security Policy

## Reporting a vulnerability

Please report suspected security vulnerabilities privately through the
repository's GitHub **Security** tab using **Report a vulnerability**. If
private vulnerability reporting is unavailable, contact the maintainers
through a private channel listed on the repository owner's GitHub profile.
Please do not disclose an unpatched vulnerability in a public issue.

Include the affected version or commit, steps to reproduce, and any relevant
impact. Do not include real credentials, private workbench data, or personal
files in a report.

## Security boundaries

- The local web server is intended for one machine and binds to `127.0.0.1`;
  it is not intended to be exposed to a network or the public internet.
- On Windows, model API keys saved by the application are protected with
  Windows DPAPI for the current user. This protects stored credentials at
  rest under that Windows account; it does not protect a key from malware,
  code, or a person already running as that user, and it does not encrypt
  unrelated application data.
- Assistant Connections (Settings) are opt-in. Only when the user confirms, the workbench writes one `workbench_manual`
  MCP entry, including a standing token, into that assistant's own config file and restricts the file to the current
  user where the platform allows. The workbench keeps only a hash of the token; the token allows reads and
  inbox-only writes (never direct card or calendar changes), works only over loopback, and can be revoked at any time.
