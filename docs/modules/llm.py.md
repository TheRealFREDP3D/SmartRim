# llm.py — LLM Integration (Optional)

Graceful degradation: works without any LLM provider.

## Architecture
- Protocol: `LlmClient` with `generate(prompt, system, temperature, ...)`
- Implementations: `OllamaClient`, `OpenAIClient`, `AnthropicClient` (NVIDIA goes
  through `OpenAIClient` pointed at `NVIDIA_BASE_URL`)
- Factory: `get_client(provider=None, model=None, task=None)` → returns client or
  raises `ValueError` on an unknown provider
- Optional imports wrapped in try/except

## Models (per-task)
| Task | Env Var | Default |
|------|---------|---------|
| Daily advice | `LLM_MODEL_DAILY` | `llama3.2:1b-instruct-q4_K_M` (Ollama) |
| Debrief | `LLM_MODEL_DEBRIEF` | `gemma4-e2b-rimworld` (Ollama) |
| Chat | `LLM_MODEL_CHAT` | `qwen3-rimworld` (Ollama) |
| Reflexion (planner) | `LLM_MODEL_REFLEXION` | `qwen3-rimworld` (Ollama) |

`MODEL_REGISTRY` also carries `num_ctx` and `temperature` per task:
`daily_advice` = 4096 ctx / **0.4**, `debrief` = 16384 ctx / **0.3**,
`chat` = 8192 ctx / **0.5**, `reflexion` = 8192 ctx / **0.3**. The generic
fallback (no task) is 8192 ctx / 0.2. An explicit `LLM_PROVIDER` in the environment
wins over the task registry, so one switch moves every task to that provider.

## Functions

| Function | Description |
|----------|-------------|
| `get_client(provider=None, model=None, task=None)` | Get LlmClient for provider (ollama/openai/anthropic/nvidia) |
| `resolve_model(task=None, model=None, provider=None)` | Resolve `(provider, model)`, honouring `LLM_PROVIDER` and the NVIDIA model overrides |
| `resolve_task_params(task=None, temperature=None, num_ctx=None)` | `(temperature, num_ctx)` from the registry |
| `generate(prompt, provider=None, model=None, task=None, system=None, temperature=None, num_ctx=None, max_tokens=None, cache_system=False)` | High-level generate |

## Providers

### Ollama (default)
- Base URL: `OLLAMA_BASE_URL` (default `http://localhost:11434`)
- No API key needed
- Uses `/api/generate` endpoint (direct HTTP, no SDK)

### OpenAI
- Requires `OPENAI_API_KEY` or `LLM_API_KEY`
- Uses `openai` package

### NVIDIA
- Base URL: `NVIDIA_BASE_URL` (default `https://integrate.api.nvidia.com/v1`)
- Requires `NVIDIA_API_KEY`
- Same OpenAI-compatible client; the model comes from `NVIDIA_MODEL` or the task's
  env override, because registry names are local Ollama tags and would 404

### Anthropic
- Requires `ANTHROPIC_API_KEY` or `LLM_API_KEY`
- Uses `anthropic` package

## Low-Level
```python
def _ollama_generate(prompt, model, base_url, system=None, temperature=0.2, num_ctx=8192, think=False):
    # Direct HTTP to Ollama
```

## Fallback
If no provider is available the call raises; callers (`say_daily`, the planner,
`capability_store`) degrade to their heuristic path rather than treating a missing
LLM as an error.

## Notes
- 280 lines
- `cache_system=True` for repeated system prompts (debrief bundles): the
  `cached_prompt` header for OpenAI-compatible clients, Anthropic prompt-cache
  `cache_control` for Anthropic