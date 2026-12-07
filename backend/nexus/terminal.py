"""Terminal: command guard + runner.

The guard parses the line like a shell would (separators, $(...), backticks, `bash -c`, xargs,
find -exec) so wrapping a command doesn't hide it. Destructive and credential-revealing
commands are ALWAYS blocked, in every approval mode.
"""
from __future__ import annotations

import asyncio
import os
import re
import shlex
import shutil
import signal
from dataclasses import dataclass
from pathlib import Path

from .redaction import redact

MODES = ("ask", "auto-readonly", "auto")

ALWAYS_BLOCKED_CMDS = {
    "rm", "rmdir", "mv", "chmod", "chown", "chgrp", "kill", "killall", "pkill", "sudo", "su", "doas", "dd",
    "mkfs", "shutdown", "reboot", "halt", "truncate", "shred", "unlink", "ln", "env", "printenv", "diskutil",
    "launchctl", "crontab", "passwd", "del", "erase", "rd", "remove-item", "ri", "move-item", "mi",
    "rename-item", "stop-process", "format",
}
SHELLS = {"bash", "sh", "zsh", "fish", "dash", "ksh"}
POWERSHELLS = {"pwsh", "powershell"}
SQL_CLIENTS = {"psql", "sqlite3", "mysql", "duckdb", "sqlcmd", "bteq", "clickhouse-client"}
SQL_MUTATION = re.compile(r"\b(insert|update|delete|drop|alter|truncate|merge|create|grant|revoke)\b", re.I)
SECRET_REFS = re.compile(
    r"(\$\{?\w*(TOKEN|SECRET|PASSWORD|PASSWD|API_?KEY|CREDENTIAL)\w*\}?|~/\.ssh|/\.ssh/|~/\.azure|/\.azure/|"
    r"~/\.aws|/\.aws/|~/\.config/gh|\bid_(rsa|ed25519|ecdsa)\b|(^|[\s/])\.env(\.\w+)?(\s|$))", re.I)

READONLY_CMDS = {
    "ls", "cat", "head", "tail", "grep", "egrep", "fgrep", "rg", "wc", "pwd", "echo", "date", "whoami", "which",
    "file", "stat", "du", "df", "tree", "sort", "uniq", "cut", "tr", "diff", "jq", "uname", "hostname", "basename",
    "dirname", "realpath", "true", "false", "get-childitem", "get-content", "get-location", "select-string",
    "get-date", "get-process", "type", "dir", "column", "nl", "less", "more", "id", "uptime", "sw_vers", "wc",
}
READONLY_SUBCMDS = {
    "git": {"status", "log", "diff", "show", "rev-parse", "remote", "blame", "shortlog", "describe", "ls-files"},
    "kubectl": {"get", "logs", "describe", "top", "version", "api-resources", "explain"},
    "helm": {"list", "ls", "status", "get", "show", "search", "version"},
    "docker": {"ps", "images", "logs", "inspect", "version", "info"},
}
READ_VERBS = {"list", "show", "get", "view", "status", "ls", "describe", "version", "search", "whoami"}


class GuardResult:
    __slots__ = ("blocked", "reason", "read_only")

    def __init__(self, blocked: bool = False, reason: str = "", read_only: bool = False):
        self.blocked, self.reason, self.read_only = blocked, reason, read_only


_SEPARATORS = set(";&|()<>")


def _tokenize(line: str) -> list[str]:
    lex = shlex.shlex(line, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    lex.commenters = ""
    return list(lex)


def _segments(tokens: list[str]) -> tuple[list[list[str]], bool]:
    """Split on separators; return (segments, has_redirect_to_file)."""
    segs, cur, redirect = [], [], False
    skip_next = False
    for i, t in enumerate(tokens):
        if skip_next:
            skip_next = False
            continue
        if t and all(c in _SEPARATORS for c in t):
            if ">" in t:
                nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
                if "&" not in t and nxt != "/dev/null":
                    redirect = True
                skip_next = True
            elif "<" in t:
                skip_next = True
            if cur:
                segs.append(cur)
                cur = []
            continue
        cur.append(t)
    if cur:
        segs.append(cur)
    return segs, redirect


def _blocked(reason: str) -> GuardResult:
    return GuardResult(True, reason)


def _check_segment(seg: list[str], depth: int) -> GuardResult:
    # strip env assignments and harmless wrappers
    while seg and (re.match(r"^\w+=", seg[0]) or seg[0] in {"time", "nohup", "command", "builtin", "exec", "nice"}):
        seg = seg[1:]
    if not seg:
        return GuardResult(read_only=True)
    cmd = os.path.basename(seg[0]).lower()
    args = seg[1:]
    low = [a.lower() for a in args]

    if cmd in ALWAYS_BLOCKED_CMDS:
        return _blocked(f"'{cmd}' is blocked (destructive or reveals credentials)")
    if depth > 4:
        return _blocked("command nesting is too deep")

    if cmd in SHELLS | POWERSHELLS:
        for i, a in enumerate(low):
            if a in {"-c", "-command", "-encodedcommand", "-ec", "-e"} and i + 1 < len(args):
                if a in {"-encodedcommand", "-ec"}:
                    return _blocked("encoded commands are blocked")
                return check_command(args[i + 1], depth + 1)
        return _blocked(f"running '{cmd}' scripts or interactive shells is blocked")
    if cmd == "cmd" or cmd == "cmd.exe":
        for i, a in enumerate(low):
            if a in {"/c", "/k"}:
                return check_command(" ".join(args[i + 1:]), depth + 1)
    if cmd == "xargs":
        rest = [a for a in args if not a.startswith("-")]
        return _check_segment(rest, depth + 1) if rest else GuardResult(read_only=True)
    if cmd == "find":
        if any(a in {"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprintf"} for a in low):
            return _blocked("find with -delete/-exec is blocked")
        return GuardResult(read_only=True)
    if cmd == "sed" and any(a.startswith("-i") or a == "--in-place" for a in low):
        return _blocked("in-place edits (sed -i) are blocked")
    if cmd == "cp" and any(a in {"-f", "--force"} or (a.startswith("-") and "f" in a[1:] and not a.startswith("--")) for a in low):
        return _blocked("cp -f overwrites files")
    if cmd == "rsync" and any(a.startswith("--delete") or a == "--remove-source-files" for a in low):
        return _blocked("rsync --delete is blocked")
    if cmd in {"curl", "wget"} and any(a in {"-x", "-d", "--data", "-t", "--upload-file", "--post-data"} or
                                        a.startswith("--data") for a in low):
        return _blocked("sending data with curl/wget is blocked")
    if cmd in SQL_CLIENTS and SQL_MUTATION.search(" ".join(args)):
        return _blocked("SQL that changes data is blocked")

    if cmd == "git":
        sub = next((a for a in low if not a.startswith("-")), "")
        if sub == "push":
            if any(a in {"-f", "--force", "--force-with-lease", "--delete", "-d", "--mirror"} or a.startswith("+") for a in low):
                return _blocked("force/delete pushes are blocked")
            if any(re.search(r"(^|[:/ ])(main|master)$", a) for a in low):
                return _blocked("pushing to main/master is blocked")
        if sub == "reset" and "--hard" in low:
            return _blocked("git reset --hard is blocked")
        if sub == "clean":
            return _blocked("git clean is blocked")
        if sub == "branch" and any(a in {"-d", "-D", "--delete", "-m", "-M"} for a in args):
            return _blocked("deleting/renaming branches is blocked")
        if sub in {"stash"} and "drop" in low or sub in {"filter-branch", "gc", "prune"}:
            return _blocked(f"git {sub} is blocked")
        if sub == "remote" and any(a in low for a in ("remove", "rm", "set-url", "add")):
            return GuardResult(read_only=False)
    if cmd == "az":
        if "get-access-token" in low:
            return _blocked("revealing access tokens is blocked")
        if any(a in low for a in ("delete", "update", "stop", "set", "purge", "remove", "deallocate", "restart")):
            return _blocked("az delete/update/stop/set is blocked")
        if "secret" in low and any(a in low for a in ("show", "download", "list-versions")):
            return _blocked("reading Key Vault secret values is blocked")
        if "keys" in low and "list" in low and ("storage" in low):
            return _blocked("reading storage keys is blocked")
    if cmd == "gh":
        if low[:2] == ["auth", "token"] or ("auth" in low and "token" in low):
            return _blocked("gh auth token is blocked")
        if ("repo" in low and "delete" in low) or ("pr" in low and "merge" in low) or "delete" in low:
            return _blocked("gh delete/merge is blocked")
    if cmd == "kubectl":
        if any(a in low for a in ("delete", "apply", "scale", "replace", "patch", "edit", "drain", "cordon",
                                   "taint", "rollout", "create", "exec", "cp")):
            return _blocked("kubectl changes are blocked")
        if ("get" in low or "describe" in low) and any(a.startswith("secret") for a in low):
            return _blocked("reading Kubernetes secrets is blocked")
    if cmd == "helm" and any(a in low for a in ("upgrade", "uninstall", "delete", "install", "rollback")):
        return _blocked("helm changes are blocked")
    if cmd == "docker" and any(a in low for a in ("rm", "rmi", "kill", "stop", "prune", "run", "exec", "push")):
        return _blocked("docker changes are blocked")
    if cmd in {"pip", "pip3", "npm", "brew", "pnpm", "yarn", "apt", "apt-get", "gem", "cargo", "conda"} and \
            any(a in low for a in ("uninstall", "remove", "upgrade", "update", "purge", "autoremove", "rm")):
        return _blocked("package uninstall/upgrade is blocked")
    if cmd == "security" and any(a in low for a in ("-w", "-g", "dump-keychain", "export", "delete-generic-password")):
        return _blocked("Keychain access is blocked")
    if cmd == "databricks" and any(a in low for a in ("delete", "destroy", "remove", "cancel")):
        return _blocked("databricks delete is blocked")

    # read-only classification
    ro = False
    if cmd in READONLY_CMDS:
        ro = True
    elif cmd in READONLY_SUBCMDS:
        sub = next((a for a in low if not a.startswith("-")), "")
        ro = sub in READONLY_SUBCMDS[cmd] and not (cmd == "git" and sub == "remote" and
                                                    any(a in low for a in ("add", "remove", "rm", "set-url")))
        if cmd == "git" and sub == "branch":
            ro = not any(not a.startswith("-") for a in low[low.index("branch") + 1:]) if "branch" in low else False
    elif cmd in {"az", "gh", "databricks"}:
        ro = any(a in READ_VERBS for a in low)
    elif cmd in {"get-childitem", "get-content"} or cmd.startswith("get-"):
        ro = True
    return GuardResult(read_only=ro)


def check_command(line: str, depth: int = 0) -> GuardResult:
    if not line or not line.strip():
        return _blocked("empty command")
    if len(line) > 4000:
        return _blocked("command is too long")
    if SECRET_REFS.search(line):
        return _blocked("references credentials or secret files")
    # nested command substitutions: check them on their own first
    nested = re.findall(r"\$\(([^()]*)\)", line) + re.findall(r"`([^`]*)`", line)
    read_only = True
    for inner in nested:
        r = check_command(inner, depth + 1)
        if r.blocked:
            return r
        read_only = read_only and r.read_only
    if re.search(r"<\(|>\(", line):
        return _blocked("process substitution is blocked")
    try:
        tokens = _tokenize(line)
    except ValueError as e:
        return _blocked(f"cannot parse command ({e})")
    segs, redirect = _segments(tokens)
    if not segs:
        return _blocked("empty command")
    for seg in segs:
        r = _check_segment(seg, depth)
        if r.blocked:
            return r
        read_only = read_only and r.read_only
    if redirect:
        read_only = False
    return GuardResult(read_only=read_only)


# ---------------------------------------------------------------------------
@dataclass
class RunResult:
    exit_code: int | None
    output: str
    timed_out: bool = False
    truncated: bool = False


_SECRET_ENV = re.compile(r"(TOKEN|SECRET|PASSWORD|PASSWD|API_?KEY|CREDENTIAL|PRIVATE)", re.I)
MAX_OUTPUT = 20_000


def clean_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not _SECRET_ENV.search(k) and not k.startswith("NEXUS_")}
    env.update({"PAGER": "cat", "GIT_PAGER": "cat", "GIT_TERMINAL_PROMPT": "0", "NO_COLOR": "1", "TERM": "dumb"})
    return env


def pick_shell(requested: str | None = None) -> list[str]:
    if requested in POWERSHELLS and (p := shutil.which("pwsh") or shutil.which("powershell")):
        return [p, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command"]
    if os.name == "nt":
        return [os.environ.get("COMSPEC", "cmd.exe"), "/c"]
    sh = shutil.which("zsh") or shutil.which("bash") or "/bin/sh"
    return [sh, "-lc"]


async def run_command(line: str, cwd: Path, timeout: int, shell: str | None = None) -> RunResult:
    argv = pick_shell(shell) + [line]
    cwd.mkdir(parents=True, exist_ok=True)
    proc = await asyncio.create_subprocess_exec(
        *argv, cwd=str(cwd), env=clean_env(), stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        start_new_session=os.name != "nt")
    timed_out = False
    try:
        data, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        timed_out = True
        try:
            os.killpg(proc.pid, signal.SIGKILL) if os.name != "nt" else proc.kill()
        except ProcessLookupError:
            pass
        data = b""
        try:
            data, _ = await asyncio.wait_for(proc.communicate(), timeout=3)
        except Exception:
            pass
    text = data.decode("utf-8", "replace")
    truncated = len(text) > MAX_OUTPUT
    return RunResult(proc.returncode, redact(text[:MAX_OUTPUT]), timed_out, truncated)
