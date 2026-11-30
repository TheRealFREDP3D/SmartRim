"""Optional LLM helper for local (Ollama) or cloud providers.

Usage:
    from smartrim.llm import generate
    text = generate("Summarise this colony run: ...", provider="ollama", model="qwen3-rimworld")
"""

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

try:
    from smartrim.config import (
        LLM_API_KEY,
        LLM_MODEL,
        LLM_MODEL_CHAT,
        LLM_MODEL_DAILY,
        LLM_MODEL_DEBRIEF,
        LLM_PROVIDER,
        NVIDIA_API_KEY,
        NVIDIA_BASE_URL,
        NVIDIA_MODEL,
        OLLAMA_BASE_URL,
    )
except ImportError:
    LLM_PROVIDER = os.getenv("LLM_PROVIDER", "ollama")
    LLM_MODEL = os.getenv("LLM_MODEL")
    LLM_MODEL_DAILY = os.getenv("LLM_MODEL_DAILY", "llama3.2:1b-instruct-q4_K_M")
    LLM_MODEL_DEBRIEF = os.getenv("LLM_MODEL_DEBRIEF", "gemma4-e2b-rimworld")
    LLM_MODEL_CHAT = os.getenv("LLM_MODEL_CHAT", "qwen3-rimworld")
    LLM_API_KEY = os.getenv("LLM_API_KEY")
    OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    NVIDIA_BASE_URL = os.getenv("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1")
    NVIDIA_API_KEY = os.getenv("NVIDIA_API_KEY")
    NVIDIA_MODEL = os.getenv("NVIDIA_MODEL", "nvidia/nemotron-3.5-super-vl-120b-a12b")


def _ollama_generate(prompt, model, base_url, system=None, temperature=0.2, num_ctx=8192, think=False):
    url = base_url.rstrip("/") + "/api/generate"
    payload = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "think": think,
        "options": {"temperature": temperature, "num_ctx": num_ctx},
    }
    if system:
        payload["system"] = system
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as resp:
        obj = json.loads(resp.read().decode("utf-8"))
    return obj.get("response", "")


@runtime_checkable
class LlmClient(Protocol):
    def generate(
        self,
        prompt: str,
        *,
        system: str | None = None,
        temperature: float = 0.2,
        num_ctx: int = 8192,
        max_tokens: int | None = None,
        cache_system: bool = False,
    ) -> str: ...


class OllamaClient:
    def __init__(self, model: str, base_url: str | None = None):
        self.model = model
        self.base_url = base_url or OLLAMA_BASE_URL

    def generate(
        self,
        prompt: str,
        *,
        system: str | None = None,
        temperature: float = 0.2,
        num_ctx: int = 8192,
        max_tokens: int | None = None,
        cache_system: bool = False,
    ) -> str:
        return _ollama_generate(prompt, self.model, self.base_url, system=system,
                                temperature=temperature, num_ctx=num_ctx)


class OpenAIClient:
    def __init__(self, model: str, api_key: str | None = None, base_url: str | None = None):
        self.model = model
        self.api_key = api_key or os.getenv("OPENAI_API_KEY") or os.getenv("LLM_API_KEY")
        self.base_url = base_url

    def generate(
        self,
        prompt: str,
        *,
        system: str | None = None,
        temperature: float = 0.2,
        num_ctx: int = 8192,
        max_tokens: int | None = None,
        cache_system: bool = False,
    ) -> str:
        try:
            import openai
        except ImportError as e:
            raise ImportError("openai SDK not installed. pip install openai") from e
        client = openai.OpenAI(api_key=self.api_key, base_url=self.base_url)
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        kwargs = {"model": self.model, "messages": messages, "temperature": temperature}
        if max_tokens is not None:
            kwargs["max_tokens"] = max_tokens
        if cache_system and system:
            # OpenAI prompt caching via cached_prompt header.
            kwargs["extra_headers"] = {"cached_prompt": "true"}
        resp = client.chat.completions.create(**kwargs)
        choice = resp.choices[0].message.content if resp.choices else None
        return choice or ""


class AnthropicClient:
    def __init__(self, model: str, api_key: str | None = None):
        self.model = model
        self.api_key = api_key or os.getenv("ANTHROPIC_API_KEY") or os.getenv("LLM_API_KEY")

    def generate(
        self,
        prompt: str,
        *,
        system: str | None = None,
        temperature: float = 0.2,
        num_ctx: int = 8192,
        max_tokens: int | None = None,
        cache_system: bool = False,
    ) -> str:
        try:
            import anthropic
        except ImportError as e:
            raise ImportError("anthropic SDK not installed. pip install anthropic") from e
        client = anthropic.Anthropic(api_key=self.api_key)
        kwargs = {
            "model": self.model,
            "max_tokens": max_tokens or 1024,
            "messages": [{"role": "user", "content": prompt}],
        }
        if system:
            if cache_system:
                kwargs["system"] = [
                    {"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}
                ]
            else:
                kwargs["system"] = system
        if temperature is not None:
            kwargs["temperature"] = temperature
        resp = client.messages.create(**kwargs)
        parts = [b.text for b in getattr(resp, "content", []) if getattr(b, "type", None) == "text"]
        return "".join(parts)


def get_client(provider: str | None = None, model: str | None = None, task: str | None = None) -> LlmClient:
    provider, model = resolve_model(task=task, model=model, provider=provider)
    provider = (provider or "ollama").lower()
    if provider == "ollama":
        return OllamaClient(model=model, base_url=OLLAMA_BASE_URL)
    if provider == "openai":
        return OpenAIClient(model=model)
    if provider == "nvidia":
        return OpenAIClient(model=model, api_key=NVIDIA_API_KEY, base_url=NVIDIA_BASE_URL)
    if provider == "anthropic":
        return AnthropicClient(model=model)
    raise ValueError(f"Unknown provider: {provider}")


_TASK_MODEL_ENV = {
    "daily_advice": "LLM_MODEL_DAILY",
    "debrief": "LLM_MODEL_DEBRIEF",
    "chat": "LLM_MODEL_CHAT",
    "reflexion": "LLM_MODEL_REFLEXION",
}


def resolve_model(task=None, model=None, provider=None):
    """Resolve (provider, model) from explicit args, task registry, or config fallback.

    An explicit LLM_PROVIDER in the environment wins over the task registry so one
    switch (e.g. ``LLM_PROVIDER=nvidia``) moves every task to that provider. For
    NVIDIA the model comes from the task's env override when set
    (``LLM_MODEL_DEBRIEF`` / ``LLM_MODEL_CHAT`` / ``LLM_MODEL_DAILY``), otherwise
    from ``NVIDIA_MODEL``; registry names are local Ollama tags and would 404.
    """
    reg = MODEL_REGISTRY.get(task) if task is not None else None
    env_provider = (os.getenv("LLM_PROVIDER") or "").strip().lower()
    if provider is None:
        provider = env_provider or (reg.provider if reg else (LLM_PROVIDER or "ollama"))
    provider = provider.lower()

    if model is None:
        if provider == "nvidia":
            env_model = os.getenv(_TASK_MODEL_ENV.get(task, ""), "").strip()
            model = env_model or NVIDIA_MODEL
        elif reg is not None and provider == reg.provider:
            model = reg.model
        elif LLM_MODEL:
            model = LLM_MODEL
        elif reg is not None:
            model = reg.model
        else:
            model = LLM_MODEL_DEBRIEF
    return provider, model


def resolve_task_params(task=None, temperature=None, num_ctx=None):
    """Return (temperature, num_ctx) using registry defaults when not explicitly given."""
    if task is not None and task in MODEL_REGISTRY:
        reg = MODEL_REGISTRY[task]
        if temperature is None:
            temperature = reg.temperature
        if num_ctx is None:
            num_ctx = reg.num_ctx
    if temperature is None:
        temperature = 0.2
    if num_ctx is None:
        num_ctx = 8192
    return temperature, num_ctx


def generate(
    prompt,
    provider=None,
    model=None,
    task=None,
    system=None,
    temperature=None,
    num_ctx=None,
    max_tokens=None,
    cache_system: bool = False,
    **kwargs,
):
    temperature, num_ctx = resolve_task_params(task=task, temperature=temperature, num_ctx=num_ctx)
    client = get_client(provider=provider, model=model, task=task)
    return client.generate(prompt, system=system, temperature=temperature, num_ctx=num_ctx,
                           max_tokens=max_tokens, cache_system=cache_system)


@dataclass
class ModelForTask:
    task: str
    provider: str
    model: str
    num_ctx: int = 8192
    temperature: float = 0.3


# ModelRegistry: task -> ModelForTask. Edit values (or env vars) to swap models.
MODEL_REGISTRY: dict[str, ModelForTask] = {
    "daily_advice": ModelForTask("daily_advice", "ollama", "llama3.2:1b-instruct-q4_K_M", 4096, 0.4),
    "debrief": ModelForTask("debrief", "ollama", "gemma4-e2b-rimworld", 16384, 0.3),
    "chat": ModelForTask("chat", "ollama", "qwen3-rimworld", 8192, 0.5),
    "reflexion": ModelForTask("reflexion", "ollama", "qwen3-rimworld", 8192, 0.3),
}

# Allow env overrides for model names.
MODEL_REGISTRY["daily_advice"].model = os.getenv("LLM_MODEL_DAILY", MODEL_REGISTRY["daily_advice"].model)
MODEL_REGISTRY["debrief"].model = os.getenv("LLM_MODEL_DEBRIEF", MODEL_REGISTRY["debrief"].model)
MODEL_REGISTRY["chat"].model = os.getenv("LLM_MODEL_CHAT", MODEL_REGISTRY["chat"].model)
MODEL_REGISTRY["reflexion"].model = os.getenv(
    "LLM_MODEL_REFLEXION", MODEL_REGISTRY["reflexion"].model)


if __name__ == "__main__":
    import sys
    p = " ".join(sys.argv[1:]) or "Reply with JSON only: {\"ok\": true}"
    print(generate(p))
