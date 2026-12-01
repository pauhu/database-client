# Pauhu Database Client

Client for reading records from a granted local database without modifying it; plans and receipts come from the Pauhu demo backend.

**Reading this repository is free. Using the Pauhu demo backend needs a free Pauhu developer key.** Get a free Pauhu developer key by signing in with GitHub at https://api.pauhu.ai/v1/dev/github/start (terms: https://pauhu.dev/developer-terms/) (valid 90 days, 50 requests a day reset 00:00 UTC, at most 5 a minute). Requests go to the Pauhu demo backend; without a key it returns no result.

- AI assistants: read [AGENTS.md](AGENTS.md).
- MCP clients: [server.json](server.json) (remote, header `Authorization: Bearer <key>`).

Status: version 0.1.0, a command line client (`pauhu-db`). Licence: Apache-2.0.

Copyright © 2026 Pauhu Ltd. Written and maintained by Pauhu Ltd.

## Quickstart

1. Get a free Pauhu developer key by signing in with GitHub at https://api.pauhu.ai/v1/dev/github/start (terms: https://pauhu.dev/developer-terms/)
2. Set it in your own shell: `export PAUHU_DEV_KEY=...` (never commit it).
3. Run one of `bash examples/quickstart.sh`, `node examples/quickstart.mjs` or `python3 examples/quickstart.py`. Each lists the tools the backend offers you.
4. Connect your AI coding tool with [examples/mcp-config.json](examples/mcp-config.json) or [server.json](server.json).

Without a key the examples stop with a message and the backend returns no answers.

## What It Does

For developers and analysts working with SQL databases. The client provides a way to ask questions about database contents. The intended scope is limited to tables you grant access to. Pauhu provides the knowledge engine behind the answers.

## Backend Tools It Uses

- `ask`: Questions about data.

## Example

How can I calculate monthly revenue from an orders table without changing its contents?

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "method": "tools/call",
  "params": {
    "name": "ask",
    "arguments": {
      "question": "How can I calculate monthly revenue from an orders table without changing its contents?"
    }
  }
}
```

Arguments are illustrative; run quickstart to see each tool's schema.

## Limits

- Free developer key: 50 requests a day.
- The local database is opened read-only; only tables you list are read, at most 200 rows each.
- The backend does not run SQL on your database; it receives the rows the client sends.

## The Pauhu Menu

This repository is one item on [the Pauhu Menu](https://github.com/pauhu), which lists every Pauhu repository and the developer key terms in one place.

## Build Your Own Expansion Pack

Fork this base pack and add your own tools; see [EXTENDING.md](EXTENDING.md). Keep the LICENSE and NOTICE files.

## Install and use

Needs Python 3.9+ and nothing else (standard library only).

```sh
pip install .
read -rs PAUHU_DEV_KEY && export PAUHU_DEV_KEY   # paste your Pauhu developer key, never commit it
printf 'orders\ncustomers\n' > allow.txt
pauhu-db tables --allow allow.txt
pauhu-db tools                      # lists the backend tools
pauhu-db ask --tool ask --db shop.sqlite --allow allow.txt "Which customers ordered twice?"
pauhu-db ask --tool ask --db shop.sqlite --allow allow.txt --table orders --limit 100 "Summarise these orders"
```

The database is opened read-only (SQLite `mode=ro`). Only tables listed in `allow.txt` are read, and SQLite itself is told to refuse reads of any other table. Virtual tables (such as FTS5), their shadow tables and views are refused; this needs SQLite 3.37 or newer, otherwise the client stops. BLOB values are sent as `{"$blob_base64": "..."}`; non-finite numbers stop the run. The rows you select are sent to the Pauhu backend; nothing else in the database is. At most 200 rows per table are read with a plain SELECT. The client sends the question and rows and prints the reply (MCP JSON-RPC: initialize, initialized, tools/call); without `PAUHU_DEV_KEY` it exits with code 2. Your key is removed from the replies and error messages this client prints, HTTP error bodies are not shown, redirects are not followed, a reply over 8 MiB or a request over 120 s fails, and replies must be strict JSON-RPC (version 2.0, one reply per id, valid UTF-8, complete event stream, no NaN or Infinity, bounded nesting); the initialized notification must be answered with an empty 202. The client checks the server's MCP protocol version (2025-06-18) and sends it on later requests. Run the tests with `python3 -m pytest -q`.
