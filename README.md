# QQ NT Chat Export Skill

Export and search local QQ NT chat records from copied, already-decrypted SQLite databases.

This repository contains a Codex skill plus a reusable Python CLI. It can list QQ groups, list group members, and export group messages to JSON, CSV, and TXT with filters for group, sender, QQ number, UID, nickname/card, keyword, and time range.

## Safety And Scope

- Use this only for QQ data you own or are authorized to inspect.
- Work on copied database files, not live QQ database files.
- This public repository does not include chat data, database files, keys, or tooling for bypassing access controls.
- The CLI expects already-decrypted SQLite databases such as `nt_msg.decrypt.db` and optionally `group_info.decrypt.db`.

## Install

```bash
python -m pip install blackboxprotobuf
```

To install as a Codex skill, copy this folder to:

```text
~/.codex/skills/qq-nt-chat-export
```

## Usage

List groups:

```bash
python scripts/qq_nt_export.py --db-dir /path/to/decrypted-db-dir list-groups --query "group name"
```

List members:

```bash
python scripts/qq_nt_export.py --db-dir /path/to/decrypted-db-dir list-members --group 123456789 --query "nickname"
```

Export a group:

```bash
python scripts/qq_nt_export.py --db-dir /path/to/decrypted-db-dir export \
  --group 123456789 \
  --output-dir ./qq_exports
```

Export one person in one group:

```bash
python scripts/qq_nt_export.py --db-dir /path/to/decrypted-db-dir export \
  --group 123456789 \
  --person "nickname or QQ number or u_xxx_UID" \
  --output-dir ./qq_exports
```

Export one person across all known groups:

```bash
python scripts/qq_nt_export.py --db-dir /path/to/decrypted-db-dir export \
  --all-groups \
  --person "nickname or QQ number or u_xxx_UID" \
  --output-dir ./qq_exports
```

## Output

Each export writes:

- `*.json`: structured full export
- `*.csv`: spreadsheet-friendly export
- `*.txt`: readable transcript
- `*.summary.json`: counts, filters, and output paths

## Notes

QQ NT database schemas can vary across versions. The script targets the observed QQ NT message tables and keeps exports best-effort: unsupported message element types are preserved as placeholders, and optional raw protobuf fields can be included with `--include-raw`.
