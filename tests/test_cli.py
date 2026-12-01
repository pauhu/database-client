# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Pauhu Ltd
import sqlite3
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


def fake(seen, replies=None):
    def post(body, key, sid=None):
        seen.append((body, key, sid))
        n = len(seen)
        if replies and n in replies:
            return "sess-abc", replies[n]
        return "sess-abc", ('event: message\ndata: {"jsonrpc":"2.0","id":2,"result":{"ok":1}}\n\n' if n == 3 else "{}")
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
