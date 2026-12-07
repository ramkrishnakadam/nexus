"""Permission policy, enforced in code (never by prompt).

Risk classes: read, create, code-change, execute (terminal only). There is no delete class.
"""
from __future__ import annotations

import re

RISKS = {"read", "create", "code-change", "execute"}

DESTRUCTIVE_NAME = re.compile(
    r"(^|_)(delete|remove|drop|destroy|purge|truncate|wipe|erase|revoke|kill|terminate|force|merge|"
    r"rm|uninstall|reset|overwrite|archive|disable|deactivate)(_|$)")

ALLOWED_CODE_CHANGE = {"ado_create_branch", "ado_commit_to_feature_branch", "ado_create_pull_request"}
ALLOWED_EXECUTE = {"terminal_run"}

PROTECTED_BRANCH = re.compile(r"^(refs/heads/)?(main|master|develop|release/.*|prod|production)$", re.I)


class PolicyError(Exception):
    pass


def validate_registration(name: str, risk: str, has_exists_check: bool, local_only: bool = False) -> None:
    if risk not in RISKS:
        raise PolicyError(f"{name}: unknown risk class '{risk}'")
    if DESTRUCTIVE_NAME.search(name):
        raise PolicyError(f"{name}: destructive tools cannot be registered")
    if risk == "create" and not has_exists_check and not local_only:
        raise PolicyError(f"{name}: create tools must provide an exists-check")
    if risk == "code-change" and name not in ALLOWED_CODE_CHANGE:
        raise PolicyError(f"{name}: code changes are limited to {sorted(ALLOWED_CODE_CHANGE)}")
    if risk == "execute" and name not in ALLOWED_EXECUTE:
        raise PolicyError(f"{name}: only the terminal tool may use the execute class")


def is_protected_branch(branch: str) -> bool:
    return bool(PROTECTED_BRANCH.match(branch.strip()))
