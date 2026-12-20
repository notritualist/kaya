# Kaya Development Log

## 20/12/2026
- Added `pyproject.toml` (Python >=3.13, AGPL-3.0 license, dev dependency: `pytest`).
- Added project architecture trees: `docs/architect.md`, `docs/architect_ru.md`.
- Added development logs: `docs/DEVLOG.md`, `docs/DEVLOG_ru.md`.
- Fixed extra Markdown code fences in `docs/README.md` and `docs/README_ru.md`.
- Added `db/` ignore rule to `.gitignore` and `main-srv/models/.gitkeep` marker file.

## 19/12/2026
- Added bilingual README (`docs/README.md`, `docs/README_ru.md`).
- Added project license (AGPL-3.0).
- Added Cline project rules (`.clinerules`).
- Updated Qdrant Docker image from v1.20.2 to v1.20.4.

## 18/12/2026
- Initialized the Kaya repository.
- Added `llama.cpp` git submodule pinned to v1.2.0 (7b923e6).
- Created the `main-srv` prototype with a Python 3.13.18 virtual environment.
- Compiled `llama.cpp` for the RTX 5060 Ti (compute 120a) targeting Qwen3.5-9b.
- Updated pyenv to 2.9.1.
