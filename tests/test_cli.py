# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Pauhu Ltd
import json, sqlite3, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer
import pytest
from pauhu_db import cli


@pytest.fixture
def env(tmp_path):
    db = tmp_path / "t.db"
    c = sqlite3.connect(db)
    c.execute("create table pub(id integer, v text)")
    c.execute("create table secret(id integer, v text)")
    c.executemany("insert into pub values(?,?)", [(i, "x") for i in range(300)])
    c.execute("insert into secret values(1,'s')")
    c.commit(); c.close()
    allow = tmp_path / "allow.txt"
    allow.write_text("pub\n")
    return str(db), str(allow)


def test_tables(env, capsys):
    assert cli.main(["tables", "--allow", env[1]]) == 0
    assert capsys.readouterr().out.strip() == "pub"


INIT = '{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2025-06-18"}}'


def fake(seen, replies=None):
    def post(body, key, sid=None, proto=None):
        seen.append((body, key, sid))
        n = len(seen)
        if replies and n in replies:
            return "sess-abc", replies[n]
        if n == 1:
            return "sess-abc", INIT
        return "sess-abc", ('event: message\ndata: {"jsonrpc":"2.0","id":2,"result":{"ok":1}}\n\n' if n == 3 else "")
    return post


def test_ask_three_posts(env, monkeypatch, capsys):
    monkeypatch.setenv("PAUHU_DEV_KEY", "k")
    seen = []
    monkeypatch.setattr(cli, "post", fake(seen))
    assert cli.main(["ask", "--tool", "ask", "--db", env[0], "--allow", env[1], "q?"]) == 0
    assert "result" in capsys.readouterr().out
    assert [b.get("method") for b, _, _ in seen] == ["initialize", "notifications/initialized", "tools/call"]
    assert seen[1][2] == "sess-abc" and seen[2][2] == "sess-abc" and seen[2][1] == "k"
    p = seen[2][0]["params"]
    assert p["name"] == "ask" and p["arguments"]["question"] == "q?"
    assert len(p["arguments"]["rows"]["pub"]) == 50 and "secret" not in p["arguments"]["rows"]


def test_tools_lists(monkeypatch, capsys):
    monkeypatch.setenv("PAUHU_DEV_KEY", "k")
    seen = []
    monkeypatch.setattr(cli, "post", fake(seen))
    assert cli.main(["tools"]) == 0
    assert seen[2][0]["method"] == "tools/list"


def test_jsonrpc_error_exits_1(env, monkeypatch, capsys):
    monkeypatch.setenv("PAUHU_DEV_KEY", "k")
    err = '{"jsonrpc":"2.0","id":2,"error":{"code":-32000,"message":"nope"}}'
    monkeypatch.setattr(cli, "post", fake([], {3: err}))
    assert cli.main(["ask", "--tool", "ask", "--db", env[0], "--allow", env[1], "q"]) == 1
    assert "nope" in capsys.readouterr().err


def test_missing_key_exits_2(env, monkeypatch):
    assert cli.main(["tools"]) == 2
    monkeypatch.delenv("PAUHU_DEV_KEY", raising=False)
    monkeypatch.setattr(cli, "post", lambda *a: pytest.fail("network called"))
    assert cli.main(["ask", "--tool", "ask", "--db", env[0], "--allow", env[1], "q"]) == 2


def test_non_allowlisted_refused(env, monkeypatch, capsys):
    monkeypatch.setenv("PAUHU_DEV_KEY", "k")
    monkeypatch.setattr(cli, "post", lambda *a: pytest.fail("network called"))
    assert cli.main(["ask", "--tool", "ask", "--db", env[0], "--allow", env[1], "--table", "secret", "q"]) == 1
    assert "not allowed" in capsys.readouterr().err


def test_limit_over_200_refused(env, monkeypatch):
    monkeypatch.setenv("PAUHU_DEV_KEY", "k")
    monkeypatch.setattr(cli, "post", lambda *a: pytest.fail("network called"))
    assert cli.main(["ask", "--tool", "ask", "--db", env[0], "--allow", env[1], "--limit", "201", "q"]) == 1


def test_write_attempt_fails(env):
    con = cli.open_ro(env[0])
    with pytest.raises(sqlite3.OperationalError):
        con.execute("insert into pub values(1,'y')")


ARGS = lambda env, *x: ["ask", "--tool", "ask", "--db", env[0], "--allow", env[1], *x, "q"]


def test_fts_virtual_and_shadow_tables_refused(tmp_path):
    db = tmp_path / "f.db"
    c = sqlite3.connect(db)
    c.execute("create table secret(id integer primary key, v text)")
    c.execute("insert into secret values(1,'hidden')")
    c.execute("create virtual table ft using fts5(v, content='secret', content_rowid='id')")
    c.execute("insert into ft(ft) values('rebuild')")
    c.commit(); c.close()
    con = cli.open_ro(str(db))
    assert cli.existing_tables(con) == {"secret"}
    for t in ("ft", "ft_data", "ft_content"):
        with pytest.raises(LookupError):
            cli.pick_rows(con, {t}, [t], 5)


def test_authorizer_blocks_unlisted_table(env):
    con = cli.open_ro(env[0])
    cli.lock(con, ["pub"])
    assert con.execute("select count(*) from pub").fetchone()[0] == 300
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("select * from secret")


def test_blob_and_nonfinite(tmp_path):
    db = tmp_path / "b.db"
    c = sqlite3.connect(db)
    c.execute("create table t(a, b)")
    c.execute("insert into t values(x'0001', 1.5)")
    c.commit(); c.close()
    rows = cli.pick_rows(cli.open_ro(str(db)), {"t"}, ["t"], 5)
    assert rows == {"t": [{"a": {"$blob_base64": "AAE="}, "b": 1.5}]}
    c = sqlite3.connect(db); c.execute("insert into t values(1, 1e999)"); c.commit(); c.close()
    with pytest.raises(ValueError):
        cli.pick_rows(cli.open_ro(str(db)), {"t"}, ["t"], 5)


class Srv:
    """Local MCP-like server; script(handler, n, body) writes the reply."""
    def __init__(self, script):
        outer = self
        outer.seen = []
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.seen.append((dict(self.headers), body))
                script(self, len(outer.seen), body)
        self.httpd = HTTPServer(("localhost", 0), H)
        self.url = "http://localhost:%d/mcp" % self.httpd.server_port
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
    def close(self):
        self.httpd.shutdown(); self.httpd.server_close()


def send(h, code, text, ctype="application/json", extra=()):
    data = text.encode()
    h.send_response(code)
    h.send_header("Content-Type", ctype); h.send_header("Content-Length", str(len(data)))
    h.send_header("Mcp-Session-Id", "s1")
    for k, v in extra:
        h.send_header(k, v)
    h.end_headers(); h.wfile.write(data)


def good(h, n, body, tail='{"jsonrpc":"2.0","id":2,"result":{"content":"fine"}}'):
    if n == 1:
        send(h, 200, INIT)
    elif n == 2:
        send(h, 202, "")
    else:
        send(h, 200, tail)


@pytest.fixture
def srv(monkeypatch):
    made = []
    def make(script):
        s = Srv(script); made.append(s)
        monkeypatch.setattr(cli, "ENDPOINT", s.url)
        monkeypatch.setenv("PAUHU_DEV_KEY", "SECRETKEY")
        return s
    yield make
    for s in made:
        s.close()


def test_transport_happy_and_protocol_header(env, srv, capsys):
    s = srv(good)
    assert cli.main(ARGS(env)) == 0
    assert "fine" in capsys.readouterr().out
    low = [{k.lower(): v for k, v in h.items()} for h, _ in s.seen]
    assert "mcp-protocol-version" not in low[0]
    assert low[2]["mcp-protocol-version"] == "2025-06-18" and low[2]["mcp-session-id"] == "s1"


def test_key_redacted_from_error_and_reply(env, srv, capsys):
    srv(lambda h, n, b: good(h, n, b, '{"jsonrpc":"2.0","id":2,"error":{"code":1,"message":"bad Bearer SECRETKEY"}}'))
    assert cli.main(ARGS(env)) == 1
    cap = capsys.readouterr()
    assert "SECRETKEY" not in cap.err + cap.out and "[key]" in cap.err


def test_key_redacted_from_good_reply(env, srv, capsys):
    srv(lambda h, n, b: good(h, n, b, '{"jsonrpc":"2.0","id":2,"result":{"echo":"SECRETKEY"}}'))
    assert cli.main(ARGS(env)) == 0
    assert "SECRETKEY" not in capsys.readouterr().out


def test_http_error_body_not_shown(env, srv, capsys):
    srv(lambda h, n, b: send(h, 500, "oops SECRETKEY"))
    assert cli.main(ARGS(env)) == 1
    cap = capsys.readouterr()
    assert "SECRETKEY" not in cap.err and "500" in cap.err


def test_redirect_not_followed(env, srv, capsys):
    other = Srv(lambda h, n, b: send(h, 200, INIT))
    try:
        srv(lambda h, n, b: send(h, 302, "", extra=[("Location", other.url)]))
        assert cli.main(ARGS(env)) == 1
        assert other.seen == []
        assert "redirect" in capsys.readouterr().err
    finally:
        other.close()


def test_reply_too_large(env, srv, monkeypatch, capsys):
    monkeypatch.setattr(cli, "MAX_REPLY", 1000)
    srv(lambda h, n, b: send(h, 200, " " * 5000))
    assert cli.main(ARGS(env)) == 1
    assert "too large" in capsys.readouterr().err


def test_deadline(env, srv, monkeypatch, capsys):
    monkeypatch.setattr(cli, "DEADLINE", 0.3)
    srv(lambda h, n, b: time.sleep(1.5))
    assert cli.main(ARGS(env)) == 1
    assert "too long" in capsys.readouterr().err


@pytest.mark.parametrize("tail", [
    '{"jsonrpc":"2.0","id":7,"result":{"x":1}}',          # wrong id
    '{"jsonrpc":"2.0","id":2,"result":{"x":NaN}}',        # NaN
    '{"jsonrpc":"2.0","id":2,"result":{"x":1e999}}',      # overflow
    '',                                                   # empty
    '{"jsonrpc":"1.0","id":2,"result":{"x":1}}',          # wrong version
    '[{"jsonrpc":"2.0","id":2,"result":{}},{"jsonrpc":"2.0","id":2,"result":{}}]',  # duplicate id
    '{"jsonrpc":"2.0","id":2,"result":{},"error":{}}',  # both, empty error object
    '{"jsonrpc":"2.0","id":2,"id":2,"result":{}}',        # duplicate member
    '{"jsonrpc":"2.0","id":2,"result":{"x":"\\ud800"}}',    # lone surrogate
    '{"jsonrpc":"2.0","id":2,"result":{"x":',             # malformed JSON
    "[" * 100000,                                         # deep nesting
    'data: {"jsonrpc":"2.0","id":2,"result":{"x":1}}',    # event not terminated
])
def test_strict_replies(env, srv, capsys, tail):
    srv(lambda h, n, b: good(h, n, b, tail))
    assert cli.main(ARGS(env)) == 1


def test_protocol_mismatch(env, srv, capsys):
    srv(lambda h, n, b: send(h, 200, '{"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"1999-01-01"}}'))
    assert cli.main(ARGS(env)) == 1
    assert "protocol" in capsys.readouterr().err


def test_escaped_key_redacted(env, srv, monkeypatch, capsys):
    key = 'sec"ret\\k'
    monkeypatch.setenv("PAUHU_DEV_KEY", key)
    srv(lambda h, n, b: good(h, n, b, json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"echo": key, key: 1}})))
    monkeypatch.setenv("PAUHU_DEV_KEY", key)
    assert cli.main(ARGS(env)) == 0
    o = capsys.readouterr().out
    assert 'sec"ret' not in o and 'sec\\"ret' not in o and "[key]" in o


def test_local_error_redacted(env, monkeypatch, capsys):
    monkeypatch.setenv("PAUHU_DEV_KEY", "SECRETKEY")
    assert cli.main(["ask", "--tool", "ask", "--db", "/nope/SECRETKEY.db", "--allow", env[1], "q"]) == 1
    cap = capsys.readouterr()
    assert "SECRETKEY" not in cap.err and "not found" in cap.err
    assert cli.main(["ask", "--tool", "ask", "--db", env[0], "--allow", "/nope/SECRETKEY", "q"]) == 2
    assert "SECRETKEY" not in capsys.readouterr().err


def test_shadow_table_any_case(tmp_path):
    db = tmp_path / "f.db"
    c = sqlite3.connect(db)
    c.execute("create table secret(id integer primary key, v text)")
    c.execute("create virtual table FT using fts5(v, content='secret', content_rowid='id')")
    c.commit(); c.close()
    con = cli.open_ro(str(db))
    assert cli.existing_tables(con) == {"secret"}
    with pytest.raises(LookupError):
        cli.pick_rows(con, {"FT_data"}, ["FT_data"], 5)


def test_invalid_utf8(env, srv):
    def script(h, n, b):
        if n < 3:
            return good(h, n, b)
        data = b'{"jsonrpc":"2.0","id":2,"result":{"x":"\xff"}}'
        h.send_response(200); h.send_header("Content-Length", str(len(data))); h.end_headers(); h.wfile.write(data)
    srv(script)
    assert cli.main(ARGS(env)) == 1


@pytest.mark.parametrize("code,body", [(200, ""), (202, "{}"), (500, "")])
def test_notification_reply_checked(env, srv, code, body):
    def script(h, n, b):
        if n == 1: send(h, 200, INIT)
        elif n == 2: send(h, code, body)
        else: send(h, 200, '{"jsonrpc":"2.0","id":2,"result":{"content":"late"}}')
    s = srv(script)
    assert cli.main(ARGS(env)) == 1
    assert len(s.seen) == 2  # the third request was never made


def test_truncated_body(env, srv, capsys):
    def script(h, n, b):
        if n < 3:
            return good(h, n, b)
        h.send_response(200); h.send_header("Content-Length", "500"); h.end_headers()
        h.wfile.write(b'{"jsonrpc":"2.0","id":2,"result":{"content":"x"}}'); h.wfile.flush(); h.close_connection = True
    srv(script)
    assert cli.main(ARGS(env)) == 1


def test_slow_streaming_body_hits_deadline(env, srv, monkeypatch, capsys):
    monkeypatch.setattr(cli, "DEADLINE", 0.5)
    def script(h, n, b):
        if n < 3:
            return good(h, n, b)
        h.send_response(200); h.send_header("Content-Length", "100000"); h.end_headers()
        try:
            for _ in range(40):
                h.wfile.write(b" " * 10); h.wfile.flush(); time.sleep(0.1)
        except OSError:
            pass
    srv(script)
    assert cli.main(ARGS(env)) == 1
    assert "too long" in capsys.readouterr().err


def test_chunked_reply_ok(env, srv, capsys):
    def script(h, n, b):
        if n < 3:
            return good(h, n, b)
        data = b'{"jsonrpc":"2.0","id":2,"result":{"content":"chunky"}}'
        h.send_response(200); h.send_header("Transfer-Encoding", "chunked"); h.end_headers()
        for part in (data[:10], data[10:]):
            h.wfile.write(b"%x\r\n%s\r\n" % (len(part), part))
        h.wfile.write(b"0\r\n\r\n")
    srv(script)
    assert cli.main(ARGS(env)) == 0
    assert "chunky" in capsys.readouterr().out


def test_chunked_missing_final_chunk(env, srv):
    def script(h, n, b):
        if n < 3:
            return good(h, n, b)
        data = b'{"jsonrpc":"2.0","id":2,"result":{"content":"x"}}'
        h.send_response(200); h.send_header("Transfer-Encoding", "chunked"); h.end_headers()
        h.wfile.write(b"%x\r\n%s\r\n" % (len(data), data)); h.wfile.flush(); h.close_connection = True
    srv(script)
    assert cli.main(ARGS(env)) == 1


def test_argparse_error_does_not_echo_key(monkeypatch, capsys):
    monkeypatch.setenv("PAUHU_DEV_KEY", "SECRETKEY")
    with pytest.raises(SystemExit) as e:
        cli.main(["ask", "--limit", "SECRETKEY"])
    assert e.value.code == 2
    assert "SECRETKEY" not in capsys.readouterr().err


@pytest.mark.parametrize("which,code,msg", [
    ("allow", 2, "error: cannot read the allow file"),
    ("db", 1, "error: database file not found"),
    ("table", 1, "error: table not allowed"),
])
def test_escaped_key_in_local_paths(env, monkeypatch, capsys, which, code, msg):
    key = 'sec"re\\t'  # repr() of a path holding it shows the backslash doubled
    monkeypatch.setenv("PAUHU_DEV_KEY", key)
    a = {"allow": env[1], "db": env[0]}
    extra = []
    if which == "allow":
        a["allow"] = "/nope/" + key
    elif which == "db":
        a["db"] = "/nope/" + key
    else:
        extra = ["--table", key]
    assert cli.main(["ask", "--tool", "ask", "--db", a["db"], "--allow", a["allow"], *extra, "q"]) == code
    assert capsys.readouterr().err.strip() == msg


def test_classification_and_read_share_one_transaction(tmp_path, monkeypatch):
    db = tmp_path / "r.db"
    c = sqlite3.connect(db)
    c.execute("create table t(a)"); c.execute("insert into t values(1)"); c.commit(); c.close()
    real = cli.existing_tables
    res = {}
    def spy(con):
        r = real(con)
        w = sqlite3.connect(db, timeout=0.2)
        try:
            w.execute("drop table t"); w.commit(); res["w"] = "committed"
        except sqlite3.OperationalError:
            res["w"] = "blocked"
        finally:
            w.close()
        return r
    monkeypatch.setattr(cli, "existing_tables", spy)
    cli.pick_rows(cli.open_ro(str(db)), {"t"}, ["t"], 5)
    assert res["w"] == "blocked"


@pytest.mark.parametrize("cmd", [["tools"], ["ask", "--tool", "ask", "--db", "{db}", "--allow", "{allow}", "q"]])
def test_bad_header_key(env, monkeypatch, capsys, cmd):
    monkeypatch.setenv("PAUHU_DEV_KEY", "abc\ndef\\x")
    monkeypatch.setattr(cli, "post", lambda *a, **k: pytest.fail("network called"))
    cmd = [c.format(db=env[0], allow=env[1]) for c in cmd]
    assert cli.main(cmd) == 2
    e = capsys.readouterr().err
    assert "abc" not in e and "def" not in e


@pytest.mark.parametrize("cmd", ["ask", "tools"])
def test_transport_valueerror_not_printed(env, monkeypatch, capsys, cmd):
    key = "SEC\\RET"
    monkeypatch.setenv("PAUHU_DEV_KEY", key)
    def boom(*a, **k):
        raise ValueError("bad " + repr(key))  # shows SEC\\\\RET, which plain replace misses
    monkeypatch.setattr(cli, "_open", boom)
    assert cli.main(ARGS(env) if cmd == "ask" else ["tools"]) == 1
    assert capsys.readouterr().err.strip() == "error: the request could not be built"


def test_allow_file_bad_utf8(env, tmp_path, monkeypatch, capsys):
    bad = tmp_path / "bad.txt"
    bad.write_bytes(b"pub\n\xff\xfe\n")
    monkeypatch.setenv("PAUHU_DEV_KEY", "k")
    assert cli.main(["tables", "--allow", str(bad)]) == 2
    assert "allow file" in capsys.readouterr().err


def test_parse_rejects_lone_surrogate():
    with pytest.raises(cli.McpError):
        cli.parse('{"jsonrpc":"2.0","id":2,"result":{"x":"\\ud800"}}', 2)
