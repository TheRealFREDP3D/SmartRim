# Contributing to SmartRim

Thank you for your interest in contributing to SmartRim! This document provides guidelines for contributing to the project.

## Development Setup

### Prerequisites
- Python 3.11 or higher
- A local RimWorld installation with the SmartRim mod running on `localhost:8788`
- Ollama (optional, for LLM features)

### Installation
1. Clone the repository
2. Run the installer (creates a venv automatically if none exists):
   ```bash
   ./install.sh  # Linux/macOS
   .\install.ps1  # Windows
   ```
   Or manually:
   ```bash
   python -m venv .venv
   source .venv/bin/activate  # On Windows: .venv\Scripts\activate
   pip install -e ".[dev]"
   ```
3. Copy `.env.example` to `.env` and configure your settings

### Running Tests
```bash
python -m pytest -q
python -m pytest --cov=smartrim --cov-report=term-missing
```

Pytest uses a reproducible randomized order. The coverage command enforces the
70% project floor; add behavior-focused tests when changing runtime code.

### Code Quality
- Run `python -m ruff check` to lint the code
- Run `python -m ruff check --fix` to auto-fix issues
- Maintain test coverage for new features

## Project Structure

```
SmartRim/
├── src/smartrim/      # Main Python package (src layout)
│   ├── config.py      # Configuration and environment variables
│   ├── monitor.py     # Colony monitoring and alerts
│   ├── mod_client.py  # SmartRim mod JSON-RPC client (localhost:8788)
│   ├── game_client.py # SmartRim tool-style adapter + fail-closed catalog
│   ├── registry.py    # Supported-tool catalog + policy gate
│   ├── llm.py         # LLM integration (Ollama/OpenAI/Anthropic/NVIDIA)
│   ├── dashboard.py   # Streamlit dashboard
│   ├── situation.py   # Situation classification + lesson retrieval
│   ├── reflex_actor.py # Layer 2 reflex actor
│   ├── tui/           # Textual terminal UI (multi-file subpackage)
│   └── ...
├── tests/             # Test suite
├── memory/            # Persistent data (lessons, wiki cache, capabilities)
├── runtime/           # Disposable runtime state (gitignored): control/ + one dir per run
├── schemas/           # JSON schemas for validation
└── docs/              # Documentation
```

There is no `sidecar/` directory: the replay harness is `src/smartrim/replay.py`
and its only entry point is `python -m smartrim.replay`.

## Contribution Guidelines

### Code Style
- Follow PEP 8 style guidelines
- Use type hints for new functions
- Keep functions focused and single-purpose
- Add docstrings for public functions and classes

### Git Workflow
1. Create a branch for your feature: `git checkout -b feature/your-feature`
2. Make your changes and commit with clear messages
3. Run tests and linting before pushing
4. Open a pull request with a description of your changes

### Commit Messages
Use conventional commit format:
- `feat: add new feature`
- `fix: fix bug`
- `docs: update documentation`
- `refactor: refactor code`
- `test: add tests`

### Testing
- Write tests for new functionality
- Ensure all existing tests pass
- Test edge cases and error conditions

### Documentation
- Update README.md if adding user-facing features
- Update relevant documentation files
- Add comments for complex logic

## Design Principles

1. **Deterministic Monitoring**: Keep reflex monitoring deterministic and fast; use LLM for advisory analysis only
2. **Graceful Degradation**: The system should work without LLM/Ollama; degrade gracefully when unavailable
3. **Persistent Memory**: Maintain lessons-learned and debriefs for long-term learning
4. **Runtime over Source**: Prioritize runtime colony state from the SmartRim mod over static source code for colony decisions

## Questions or Issues?

Feel free to open an issue on GitHub for questions, bug reports, or feature requests.
