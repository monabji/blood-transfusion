# Security policy

Report vulnerabilities privately through [GitHub Security Advisories](https://github.com/monabji/blood-transfusion/security/advisories/new). Include the version, operating system, and steps to reproduce. Remove credentials and private code from examples.

## Proxy and credentials

Blood Transfusion listens on loopback only (`127.0.0.1:7777` by default). It does not bind to `0.0.0.0`. Other processes on your machine can reach the listener.

The proxy forwards `x-api-key` and `Authorization` headers, including bearer tokens, to your provider over HTTPS. It never logs, prints, or stores those credentials in SQLite, the terminal app, or receipts.

If JSON parsing, session lookup, cache access, or compression fails, the proxy forwards the original request unchanged. Filtering is not a way to keep sensitive content from your provider.

**[Blood](https://github.com/anomalyco/blood) v0.0.24 is pre-alpha.** Neither the language runtime nor its TLS and cryptography stack has undergone a formal independent security audit.

## Local data

By default, `~/.transfusion/transfusion.sqlite` stores compressed tool outputs for reuse, session metadata, and usage statistics. It can also contain file snapshots and original text for inspection. With `--record`, it saves sanitized request and response traces. Secrets printed by a tool or pasted into a prompt can appear in this data.

Run `transfusion inspect last` to review the latest request or `sqlite3 -readonly ~/.transfusion/transfusion.sqlite '.tables'` to list the tables.

To delete all default local data, close active sessions, run `transfusion off`, then run `rm -rf ~/.transfusion`. This also deletes settings and history. Databases configured outside that directory must be removed separately.
