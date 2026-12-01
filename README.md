# Pauhu Database Client

Client for reading records from a granted local database without modifying it; plans and receipts come from the Pauhu demo backend.

**Reading this repository is free. Using the Pauhu demo backend needs a free Pauhu developer key.** Get a free Pauhu developer key by signing in with GitHub at https://api.pauhu.ai/v1/dev/github/start (terms: https://pauhu.dev/developer-terms/) (valid 90 days, 50 requests a day reset 00:00 UTC, at most 5 a minute). Requests go to the Pauhu demo backend; without a key it returns no result.

- AI assistants: read [AGENTS.md](AGENTS.md).
- MCP clients: [server.json](server.json) (remote, header `Authorization: Bearer <key>`).

Status: proposed. Licence: Apache-2.0.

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
- `pauhu_code`: SQL and database questions.

## Example

How can I calculate monthly revenue from an orders table without changing its contents?

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "method": "tools/call",
  "params": {
    "name": "pauhu_code",
    "arguments": {
      "intent": "How can I calculate monthly revenue from an orders table without changing its contents?"
    }
  }
}
```

Arguments are illustrative; run quickstart to see each tool's schema.

## Limits

- Free developer key: 50 requests a day.
- Database access is intended to be read-only.
- No database execution tool is currently listed.
- Direct database access and table-level permissions are proposed.

## The Pauhu Menu

This repository is one item on [the Pauhu Menu](https://github.com/pauhu), which lists every Pauhu repository and the developer key terms in one place.

## Build Your Own Expansion Pack

Fork this base pack and add your own tools; see [EXTENDING.md](EXTENDING.md). Keep the LICENSE and NOTICE files.
