# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Pauhu Ltd
"""Read-only SQLite client: sends the question and allowed rows, prints the reply."""
import argparse, json, os, re, sqlite3, sys, urllib.error, urllib.request

ENDPOINT = "https://mcp.pauhu.ai/mcp"
MAX_ROWS = 200
IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def read_allow(path):
    with open(path, encoding="utf-8") as f:
        names = [l.strip() for l in f if l.strip() and not l.lstrip().startswith("#")]
    return names


def open_ro(db):
    if not os.path.isfile(db):
        raise SystemExit("error: database file not found: " + db)
    return sqlite3.connect("file:" + urllib.request.pathname2url(os.path.abspath(db)) + "?mode=ro", uri=True)


def existing_tables(con):
    return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def pick_rows(con, allowed, tables, limit):
    if not 1 <= limit <= MAX_ROWS:
        raise ValueError("limit must be 1..%d" % MAX_ROWS)
    out = {}
    have = existing_tables(con)
    for t in tables:
        if t not in allowed or not IDENT.match(t):
            raise PermissionError("table not allowed: " + t)
        if t not in have:
            raise LookupError("no such table: " + t)
        cur = con.execute('SELECT * FROM "%s" LIMIT ?' % t, (limit,))
        cols = [c[0] for c in cur.description]
        out[t] = [dict(zip(cols, r)) for r in cur.fetchall()]
    return out


class McpError(Exception):
    pass


def post(body, key, sid=None):
    """One JSON-RPC POST. Returns (session id, reply text)."""
    h = {"Authorization": "Bearer " + key, "Content-Type": "application/json",
         "Accept": "application/json, text/event-stream"}
    if sid:
        h["Mcp-Session-Id"] = sid
    try:
        r = urllib.request.urlopen(urllib.request.Request(ENDPOINT, json.dumps(body, default=str).encode(), h), timeout=60)
    except urllib.error.HTTPError as e:
        raise McpError("HTTP %d: %s" % (e.code, e.read()[:500].decode("utf-8", "replace")))
    except (urllib.error.URLError, OSError) as e:
        raise McpError(str(e))
    return r.headers.get("Mcp-Session-Id"), r.read().decode("utf-8", "replace")


def parse(text):
    """Server-sent events or a plain JSON body; raises McpError on a JSON-RPC error."""
    t = text.replace("\r", "")
    if any(t.startswith(k) or ("\n" + k) in t for k in ("event:", "data:", "id:", "retry:")):
        msgs = ["\n".join(l[5:][1:] if l[5:6] == " " else l[5:] for l in ev.split("\n") if l.startswith("data:"))
                for ev in t.split("\n\n")]
    else:
        msgs = [t]
    for m in filter(None, (x.strip() for x in msgs)):
        try:
            msg = json.loads(m)
        except ValueError:
            raise McpError("unreadable reply: " + m[:300])
        for x in msg if isinstance(msg, list) else [msg]:
            if isinstance(x, dict) and x.get("error"):
                raise McpError(json.dumps(x["error"])[:500])
    return text


def call(key, method, params):
    """initialize, notifications/initialized, then one request; returns the reply text."""
    sid, text = post({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "pauhu-db", "version": "0.1.0"}}}, key)
    parse(text)
    parse(post({"jsonrpc": "2.0", "method": "notifications/initialized"}, key, sid)[1])
    return parse(post({"jsonrpc": "2.0", "id": 2, "method": method, "params": params}, key, sid)[1])


def main(argv=None):
    p = argparse.ArgumentParser(prog="pauhu-db")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("ask")
    a.add_argument("question")
    a.add_argument("--db", required=True)
    a.add_argument("--allow", required=True)
    a.add_argument("--table", action="append", help="allowed table to read (default: all allowed)")
    a.add_argument("--limit", type=int, default=50, help="rows per table, 1..%d" % MAX_ROWS)
    a.add_argument("--tool", required=True, help="backend tool name (see: pauhu-db tools)")
    sub.add_parser("tools")
    t = sub.add_parser("tables")
    t.add_argument("--allow", required=True)
    args = p.parse_args(argv)
    def need_key():
        k = os.environ.get("PAUHU_DEV_KEY")
        if not k:
            print("error: set PAUHU_DEV_KEY (get a free key at https://api.pauhu.ai/v1/dev/github/start)", file=sys.stderr)
        return k
    if args.cmd == "tools":
        key = need_key()
        if not key:
            return 2
        try:
            print(call(key, "tools/list", {}))
        except McpError as e:
            print("error: " + str(e), file=sys.stderr); return 1
        return 0
    try:
        allowed = read_allow(args.allow)
    except OSError as e:
        print("error: " + str(e), file=sys.stderr); return 2
    if args.cmd == "tables":
        print("\n".join(allowed)); return 0
    key = need_key()
    if not key:
        return 2
    try:
        con = open_ro(args.db)
        rows = pick_rows(con, set(allowed), args.table or allowed, args.limit)
        con.close()
    except (PermissionError, LookupError, ValueError, sqlite3.Error) as e:
        print("error: " + str(e), file=sys.stderr); return 1
    try:
        print(call(key, "tools/call", {"name": args.tool, "arguments": {"question": args.question, "rows": rows}}))
    except McpError as e:
        print("error: " + str(e), file=sys.stderr); return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
