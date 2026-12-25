from collections.abc import Callable
from functools import lru_cache

from app.ai.providers.anthropic_provider import AnthropicProvider
from app.ai.providers.base import ChatProvider, ProviderError, Transcriber
from app.ai.providers.mock_provider import MockProvider
from app.ai.providers.openai_provider import OpenAIProvider
from app.core.config import Settings, get_settings


class ProviderRegistry:
    """The configured providers. Adding a provider means adding one entry here.

    A provider exists only if its API key is set, and there is no fallback from one provider
    to another. In demo mode the simulated provider is the only one, so no key can be used.
    """

    def __init__(self, settings: Settings, *, max_retries: int = 1) -> None:
        # `max_retries` is how often an adapter sends again; verify-provider uses 0 so that one
        # call is at most one billed request.
        self._factories: dict[str, tuple[str, Callable[[str], ChatProvider]]] = {
            "anthropic": (
                settings.anthropic_api_key,
                lambda key: AnthropicProvider(key, max_retries=max_retries),
            ),
            "openai": (
                settings.openai_api_key,
                lambda key: OpenAIProvider(key, max_retries=max_retries),
            ),
        }
        if settings.demo_mode:
            self._factories = {"mock": ("no key needed", lambda _: MockProvider())}
        self._instances: dict[str, ChatProvider] = {}

    def names(self) -> list[str]:
        return list(self._factories)

    def is_configured(self, name: str) -> bool:
        entry = self._factories.get(name)
        return bool(entry and entry[0].strip())

    def get(self, name: str) -> ChatProvider:
        if not self.is_configured(name):
            raise ProviderError("not_configured", name)
        if name not in self._instances:
            key, factory = self._factories[name]
            self._instances[name] = factory(key.strip())
        return self._instances[name]

    def transcriber(self, name: str) -> Transcriber:
        provider = self.get(name)
        if not isinstance(provider, Transcriber):
            raise ProviderError("invalid_request", name, "cannot turn speech into text")
        return provider


@lru_cache
def get_provider_registry() -> ProviderRegistry:
    return ProviderRegistry(get_settings())
