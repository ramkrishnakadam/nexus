import sqlite3

import pytest

from nexus.audit import AuditLog
from nexus.policy import PolicyError, is_protected_branch, validate_registration
from nexus.redaction import redact, register_secret
from nexus.sandbox import SandboxError, Sandboxes
from nexus.sql_guard import SqlGuardError, check_select_only
from nexus.terminal import check_command


# ---- policy ----
@pytest.mark.parametrize("name", ["delete_thing", "ado_drop_table", "force_push", "x_merge_pr", "remove_file"])
def test_destructive_names_cannot_register(name):
    with pytest.raises(PolicyError):
        validate_registration(name, "read", False)


def test_create_needs_exists_check_and_code_change_is_allowlisted():
    with pytest.raises(PolicyError):
        validate_registration("make_thing", "create", False)
    validate_registration("make_thing", "create", True)
    with pytest.raises(PolicyError):
        validate_registration("ado_push_anything", "code-change", True)
    validate_registration("ado_create_branch", "code-change", True)
    with pytest.raises(PolicyError):
        validate_registration("sneaky", "execute", False)


def test_protected_branches():
    for b in ("main", "master", "refs/heads/main", "release/1.2", "develop"):
        assert is_protected_branch(b)
    assert not is_protected_branch("feature/x")


# ---- sql guard ----
@pytest.mark.parametrize("sql", ["select 1", "WITH a AS (SELECT 1) SELECT * FROM a", "show tables",
                                 "select 'drop table x' as s", "select 1;"])
def test_sql_allowed(sql):
    check_select_only(sql)


@pytest.mark.parametrize("sql", ["drop table x", "select 1; delete from t", "insert into t values (1)",
                                 "select * into t2 from t", "update t set a=1", "WITH x AS (SELECT 1) DELETE FROM t",
                                 "", "create table t(a int)", "merge into t using s"])
def test_sql_blocked(sql):
    with pytest.raises(SqlGuardError):
        check_select_only(sql)


# ---- terminal guard ----
@pytest.mark.parametrize("cmd", [
    "rm -rf /", "ls; rm file", "echo hi && sudo ls", "cat x | xargs rm", "find . -delete", "find . -exec rm {} \\;",
    "bash -c 'rm x'", "echo $(rm x)", "echo `mv a b`", "git push --force", "git push origin main", "git reset --hard",
    "git clean -fd", "git branch -D x", "az group delete -n x", "az account get-access-token", "gh auth token",
    "gh pr merge 3", "kubectl delete pod x", "kubectl get secret foo -o yaml", "helm uninstall x", "env", "printenv",
    "echo $GITHUB_TOKEN", "cat ~/.ssh/id_rsa", "cat .env", "sed -i s/a/b/ f", "cp -f a b", "rsync --delete a b",
    "security find-generic-password -w", "psql -c 'drop table t'", "pip uninstall x", "curl -d x http://a",
    "powershell -Command Remove-Item x", "pwsh -EncodedCommand AAAA", "cmd /c del x", "mv a b", "chmod 777 x",
    "az keyvault secret show --name x", "docker rm x", "kill -9 1", "diff <(ls) <(ls)", "",
])
def test_terminal_blocked(cmd):
    assert check_command(cmd).blocked, cmd


@pytest.mark.parametrize("cmd", [
    "ls -la", "cat README.md", "git status", "git log --oneline | head -5", "grep -r foo . | wc -l",
    "az group list", "gh pr list", "kubectl get pods", "databricks clusters list", "echo hello",
    "git branch", "git diff", "echo $(date)", "ls 2>&1", "ls 2>/dev/null",
])
def test_terminal_read_only(cmd):
    g = check_command(cmd)
    assert not g.blocked and g.read_only, (cmd, g.reason)


@pytest.mark.parametrize("cmd", ["python script.py", "echo hi > out.txt", "git add .", "git commit -m x", "npm run build",
                                 "git branch newfeature"])
def test_terminal_allowed_but_needs_approval(cmd):
    g = check_command(cmd)
    assert not g.blocked and not g.read_only, (cmd, g.reason)


# ---- audit ----
def test_audit_chain_and_append_only(tmp_path):
    a = AuditLog(tmp_path / "a.db")
    for i in range(5):
        a.record("tool", "ok", args={"i": i}, tags=["chat"])
    assert a.verify() == {"ok": True, "entries": 5, "head": a.verify()["head"]}
    with pytest.raises(sqlite3.DatabaseError):
        a.conn.execute("UPDATE audit SET outcome='x' WHERE seq=1")
    with pytest.raises(sqlite3.DatabaseError):
        a.conn.execute("DELETE FROM audit WHERE seq=2")
    # tamper by bypassing triggers on a raw copy
    raw = sqlite3.connect(tmp_path / "a.db")
    raw.execute("DROP TRIGGER audit_no_update")
    raw.execute("UPDATE audit SET summary='forged' WHERE seq=3")
    raw.commit()
    res = a.verify()
    assert not res["ok"] and res["broken_at"] == 3


def test_audit_redacts_secrets(tmp_path):
    a = AuditLog(tmp_path / "a.db")
    register_secret("supersecretvalue123")
    a.record("t", "ok", args={"k": "supersecretvalue123", "m": "sk-ant-abcdefghijklmnopqrstuvwxyz"})
    row = a.query()[0]
    assert "supersecretvalue123" not in row["args"] and "sk-ant" not in row["args"]


def test_redaction_patterns():
    assert "AIzaSyA" not in redact("key AIzaSyA1234567890123456789012345678901234")
    assert "xai-" not in redact("xai-abcdefghijklmnopqrstuvwxyz")


# ---- sandbox ----
def test_sandbox(tmp_path):
    sb = Sandboxes(tmp_path)
    sb.save("c1", "a/b.txt", "hello")
    assert sb.read("c1", "a/b.txt") == "hello"
    with pytest.raises(SandboxError):
        sb.save("c1", "a/b.txt", "again")  # never overwrite
    for bad in ("../x", "/etc/passwd", "a/../../x", "C:\\x", ".nexus/state"):
        with pytest.raises(SandboxError):
            sb.resolve("c1", bad)
    assert [f["path"] for f in sb.list("c1")] == ["a/b.txt"]
