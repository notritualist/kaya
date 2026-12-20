# Kaya Architecture — File Tree

kaya/
├── .gitignore              # Files excluded from the repository
├── .gitmodules             # Git submodule definitions
├── LICENSE                 # Project license (AGPL-3.0)
├── pyproject.toml          # Project and dependency configuration
├── docs/                   # Documentation
│   ├── README.md           # Project overview (English)
│   ├── README_ru.md        # Project overview (Russian)
│   ├── architect.md        # Project file tree (English)
│   ├── architect_ru.md     # Project file tree (Russian)
│   ├── DEVLOG.md           # Short changelog for GitHub (English)
│   └── DEVLOG_ru.md        # Short changelog (Russian)
├── scripts/                # Project helper scripts
│   ├── gguf_tokenizer.py       # Extract tokenizer.json from GGUF and verify via llama-tokenize
│   └── gguf_tokenizer.FAQ.md   # Short FAQ for the script (English + Russian)
└── main-srv/               # Main physical server of the agent
    ├── requirements.txt    # Pinned runtime dependencies (numpy, PyYAML, tokenizers)
    └── llama.cpp/          # llama.cpp git submodule (v1.2.0), local LLM inference