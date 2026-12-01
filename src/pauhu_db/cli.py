# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Pauhu Ltd
"""Read-only SQLite client: sends the question and allowed rows, prints the reply."""
import argparse, base64, http.client, json, math, os, re, sqlite3, sys, threading, urllib.error, urllib.request

ENDPOINT = "https://mcp.pauhu.ai/mcp"
PROTOCOL = "2025-06-18"
MAX_ROWS = 200
MAX_REPLY = 8 * 1024 * 1024  # bytes
DEADLINE = 120  # seconds for one whole request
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
    """Ordinary tables only: no virtual tables, no shadow tables of a virtual table."""
    rows = con.execute("SELECT name, sql FROM sqlite_master WHERE type='table'").fetchall()
    virtual = [n for n, sql in rows if (sql or "").lstrip().upper().startswith("CREATE VIRTUAL")]
    return {n for n, sql in rows if n not in virtual and not n.startswith("sqlite_")
            and not any(n.startswith(v + "_") for v in virtual)}


def lock(con, tables):
    """After this, the connection can read only the given tables."""
    ok = {t.lower() for t in tables}
    def auth(action, a1, a2, db, src):
        if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_FUNCTION):
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ and (a1 or "").lower() in ok:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY
    con.set_authorizer(auth)


def cell(v):
    if isinstance(v, float) and not math.isfinite(v):
        raise ValueError("a non-finite number in the data cannot be sent")
    if isinstance(v, (bytes, bytearray, memoryview)):
        return {"$blob_base64": base64.b64encode(bytes(v)).decode("ascii")}
    return v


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
    lock(con, [t for t in tables if t in have])
    for t in tables:
        cur = con.execute('SELECT * FROM "%s" LIMIT ?' % t, (limit,))
        cols = [c[0] for c in cur.description]
        out[t] = [{c: cell(v) for c, v in zip(cols, r)} for r in cur.fetchall()]
    return out


class McpError(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        raise McpError("the server tried to redirect; refused so the key goes to one place only")


_open = urllib.request.build_opener(_NoRedirect).open


def _read(r, cap):
    buf = b""
    try:
        while len(buf) <= cap:
            chunk = r.read(min(65536, cap + 1 - len(buf)))
            if not chunk:
                break
            buf += chunk
    except (OSError, http.client.HTTPException) as e:
        raise McpError("the server reply broke off (%s)" % type(e).__name__)
    if len(buf) > cap:
        raise McpError("the server reply is too large")
    if (getattr(r, "length", None) or 0) > 0:
        raise McpError("the server reply broke off (incomplete)")
    return buf


def _exchange(body, key, sid, proto):
    h = {"Authorization": "Bearer " + key, "Content-Type": "application/json",
         "Accept": "application/json, text/event-stream"}
    if sid:
        h["Mcp-Session-Id"] = sid
    if proto:
        h["MCP-Protocol-Version"] = proto
    data = json.dumps(body, allow_nan=False).encode()
    try:
        r = _open(urllib.request.Request(ENDPOINT, data, h), timeout=60)
    except urllib.error.HTTPError as e:
        raise McpError("HTTP %d" % e.code)  # the error body is untrusted and not shown
    except http.client.HTTPException as e:
        raise McpError("the server connection broke off (%s)" % type(e).__name__)
    except (urllib.error.URLError, OSError) as e:
        raise McpError(str(e))
    with r:
        text = _read(r, MAX_REPLY).decode("utf-8", "replace")
        return r.headers.get("Mcp-Session-Id"), text


def post(body, key, sid=None, proto=None):
    """One JSON-RPC POST under one whole-request deadline. Returns (session id, reply text)."""
    box = {}
    def work():
        try:
            box["ok"] = _exchange(body, key, sid, proto)
        except BaseException as e:
            box["err"] = e
    t = threading.Thread(target=work, daemon=True)
    t.start(); t.join(DEADLINE)
    if t.is_alive():
        raise McpError("the server reply took too long")
    if "err" in box:
        raise box["err"]
    return box["ok"]


def _bad_const(c):
    raise ValueError(c)


def _float(x):
    v = float(x)
    if not math.isfinite(v):
        raise ValueError(x)
    return v


def parse(text, want_id):
    """The JSON-RPC reply with id want_id from an SSE or plain JSON body.
    Raises McpError on a JSON-RPC error, a bad or incomplete body, or no matching reply."""
    t = text.replace("\r\n", "\n").replace("\r", "\n")
    if any(t.startswith(k) or ("\n" + k) in t for k in ("event:", "data:", "id:", "retry:")):
        if not t.endswith("\n\n"):
            raise McpError("incomplete event stream")
        msgs = ["\n".join(l[6:] if l[5:6] == " " else l[5:] for l in ev.split("\n") if l.startswith("data:"))
                for ev in t.split("\n\n")]
    else:
        msgs = [t]
    found = None
    for m in filter(None, (x.strip() for x in msgs)):
        try:
            msg = json.loads(m, parse_constant=_bad_const, parse_float=_float)
        except ValueError:
            raise McpError("unreadable reply")
        for x in msg if isinstance(msg, list) else [msg]:
            if isinstance(x, dict) and type(x.get("id")) is int and x["id"] == want_id:
                found = x
    if found is None:
        raise McpError("the server sent no reply for this request")
    if found.get("error"):
        raise McpError(json.dumps(found["error"])[:500])
    if not isinstance(found.get("result"), dict):
        raise McpError("the server reply has no result")
    return found


def call(key, method, params):
    """initialize, notifications/initialized, then one request; returns the reply as JSON text."""
    sid, text = post({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": PROTOCOL, "capabilities": {},
        "clientInfo": {"name": "pauhu-db", "version": "0.1.0"}}}, key)
    if parse(text, 1)["result"].get("protocolVersion") != PROTOCOL:
        raise McpError("the server uses a protocol version this client does not support")
    post({"jsonrpc": "2.0", "method": "notifications/initialized"}, key, sid, PROTOCOL)
    text = post({"jsonrpc": "2.0", "id": 2, "method": method, "params": params}, key, sid, PROTOCOL)[1]
    return json.dumps(parse(text, 2), indent=2, ensure_ascii=False)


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
    key_seen = []
    def out(text, err=False):
        for k in key_seen:
            text = text.replace(k, "[key]")
        print(text, file=sys.stderr if err else sys.stdout)
    def need_key():
        k = os.environ.get("PAUHU_DEV_KEY")
        if not k:
            print("error: set PAUHU_DEV_KEY (get a free key at https://api.pauhu.ai/v1/dev/github/start)", file=sys.stderr)
        else:
            key_seen.append(k)
        return k
    if args.cmd == "tools":
        key = need_key()
        if not key:
            return 2
        try:
            out(call(key, "tools/list", {}))
        except McpError as e:
            out("error: " + str(e), True); return 1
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
        out(call(key, "tools/call", {"name": args.tool, "arguments": {"question": args.question, "rows": rows}}))
    except (McpError, ValueError) as e:
        out("error: " + str(e), True); return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
