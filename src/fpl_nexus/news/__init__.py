"""Football news intelligence (FPL Nexus phase 6).

    collect  RSS headlines and FPL's own news into news_items (no model needed)
    extract  structured claims (injury, suspension, rotation, return, penalty) by a local model
    embed    vector embeddings for retrieval (pgvector)
    ask      answer a question from stored, cited evidence only

The language models run locally through Ollama (free). Codex can answer `ask` instead.
Nothing here raises a player's availability, and every claim keeps its source.
"""
