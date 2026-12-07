from __future__ import annotations

import logging
from collections import deque

from .audit import AuditLog
from .config import Settings, get_settings
from .connections import ConnectionManager
from .connectors import default_connectors
from .core_tools import register_core_tools
from .credentials import CredentialStore
from .db import Database
from .executor import ApprovalBroker, ToolExecutor
from .llm.providers import ProviderManager
from .memory import Memory
from .registry import Registry
from .sandbox import Sandboxes
from .skills import Skills

log = logging.getLogger("nexus")


class Services:
    def __init__(self, settings: Settings | None = None):
        s = self.settings = settings or get_settings()
        s.data_dir.mkdir(parents=True, exist_ok=True)
        self.db = Database(s.db_path)
        self.audit = AuditLog(s.audit_path, s.user)
        self.creds = CredentialStore(s.keyring_service, s.data_dir / "credentials.json", s.keyring_backend)
        self.sandboxes = Sandboxes(s.sandbox_root, s.sandbox_retention_days)
        self.http_transport = None  # tests inject httpx.MockTransport
        self.terminal_history: deque = deque(maxlen=100)

        self.registry = Registry()
        register_core_tools(self.registry, self)
        self.connector_types = default_connectors()
        for ct in self.connector_types.values():
            for spec in ct.tools:
                self.registry.register(spec)
        self.connections = ConnectionManager(self.db, self.creds, self.audit, self.connector_types)
        self.providers = ProviderManager(self.db, self.creds, self.audit, timeout=120)
        self.memory = Memory(self.db, self.audit)
        self.skills = Skills(self.db, self.audit, self.registry)
        self.approvals = ApprovalBroker(s.confirmation_timeout)
        self.executor = ToolExecutor(self)

        from .chat import ChatService  # avoid import cycle
        self.chat = ChatService(self)
        self.sandboxes.cleanup()
        self.audit.record("startup", "ok", tags=["system"], summary=f"credential store: {self.creds.backend_name}")
