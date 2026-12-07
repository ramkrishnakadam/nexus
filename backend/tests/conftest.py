import pytest

from nexus.config import Settings
from nexus.services import Services


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path, host="127.0.0.1", port=0, keyring_service="nexus-test", keyring_backend="file",
                    sandbox_retention_days=14, confirmation_timeout=3, connector_timeout=5, terminal_timeout=20,
                    tool_timeout=20, max_agent_steps=6, default_model="", user="tester", log_level="WARNING")


@pytest.fixture
def svc(settings):
    return Services(settings)


class FakeLLM:
    """Scripted provider: each call to stream() pops the next list of StreamEvents."""

    def __init__(self, script, models=("fake-1",)):
        from nexus.llm.base import StreamEvent  # noqa: F401
        self.script, self.calls, self._models = list(script), [], list(models)

    async def list_models(self):
        return self._models

    async def stream(self, model, system, messages, tools):
        self.calls.append({"model": model, "system": system, "messages": messages, "tools": [t.name for t in tools]})
        for ev in self.script.pop(0):
            yield ev
