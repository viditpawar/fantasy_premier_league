"""Language-model clients: Ollama on this machine (default), Codex (ChatGPT) optionally.

Both are free to run here: Ollama is local; Codex uses the existing ChatGPT plan.
Every call has a timeout and a bounded number of retries; callers fall back
gracefully when a model is unavailable.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import requests

LOCAL_OLLAMA_URL = "http://127.0.0.1:11434"
OLLAMA_URL = os.environ.get("OLLAMA_URL", LOCAL_OLLAMA_URL)
CHAT_MODEL = os.environ.get("FPL_NEWS_MODEL", "qwen2.5:3b")
EMBED_MODEL = os.environ.get("FPL_EMBED_MODEL", "nomic-embed-text")
EMBED_DIMENSIONS = 768
CODEX_MODEL = os.environ.get("FPL_CODEX_MODEL", "gpt-6.2-astra")


class ModelUnavailable(RuntimeError):
    pass


def _post(path: str, body: dict, timeout: float, retries: int = 2) -> dict:
    last = None
    for attempt in range(retries + 1):
        try:
            response = requests.post(f"{OLLAMA_URL}{path}", json=body, timeout=timeout)
            response.raise_for_status()
            return response.json()
        except requests.RequestException as exc:
            last = exc
            time.sleep(1.5 * (attempt + 1))
    raise ModelUnavailable(f"Ollama at {OLLAMA_URL} did not answer: {last}")


def available() -> bool:
    try:
        return requests.get(f"{OLLAMA_URL}/api/tags", timeout=5).ok
    except requests.RequestException:
        return False


@contextmanager
def local_server(start: bool = False):
    """Use the running service or start the installed server for this batch."""
    if available():
        yield
        return
    executable = shutil.which("ollama") if start and OLLAMA_URL == LOCAL_OLLAMA_URL else None
    if not executable:
        raise ModelUnavailable("Ollama is unavailable: extraction and embeddings skipped.")
    server = subprocess.Popen(
        [executable, "serve"], env={**os.environ, "OLLAMA_HOST": "127.0.0.1:11434"},
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        deadline = time.monotonic() + 20
        while not available():
            if server.poll() is not None or time.monotonic() >= deadline:
                raise ModelUnavailable("The local Ollama service did not start.")
            time.sleep(0.5)
        yield
    finally:
        if server.poll() is None:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()


def chat_json(system: str, user: str, schema: dict, model: str = CHAT_MODEL, timeout: float = 180) -> dict:
    """A reply constrained to `schema` (Ollama structured output), at temperature 0."""
    reply = _post("/api/chat", {
        "model": model, "stream": False, "format": schema, "options": {"temperature": 0, "num_ctx": 4096},
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
    }, timeout)
    try:
        return json.loads(reply["message"]["content"])
    except (KeyError, json.JSONDecodeError) as exc:
        raise ModelUnavailable(f"Unreadable reply from {model}: {exc}") from exc


def chat_text(system: str, user: str, model: str = CHAT_MODEL, timeout: float = 240) -> str:
    reply = _post("/api/chat", {
        "model": model, "stream": False, "options": {"temperature": 0.1, "num_ctx": 8192},
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
    }, timeout)
    return reply.get("message", {}).get("content", "").strip()


def embed(texts: list[str], model: str = EMBED_MODEL, timeout: float = 120) -> list[list[float]]:
    if not texts:
        return []
    reply = _post("/api/embed", {"model": model, "input": texts}, timeout)
    vectors = reply.get("embeddings") or []
    if len(vectors) != len(texts) or any(len(v) != EMBED_DIMENSIONS for v in vectors):
        raise ModelUnavailable(f"{model} returned {len(vectors)} embeddings for {len(texts)} texts")
    return vectors


def codex_text(prompt: str, model: str = CODEX_MODEL, timeout: int = 600) -> str:
    """Ask ChatGPT through the Codex CLI, read-only, in an empty folder, without web search."""
    codex = shutil.which("codex")
    if codex is None:
        raise ModelUnavailable("The Codex CLI is not installed.")
    with tempfile.TemporaryDirectory() as work:
        out = Path(work) / "answer.md"
        try:
            subprocess.run([codex, "exec", "--skip-git-repo-check", "--ephemeral", "-s", "read-only", "-m", model,
                            "-C", work, "-o", str(out), "-"], input=prompt, text=True, encoding="utf-8",
                           capture_output=True, timeout=timeout, check=True)
        except (subprocess.SubprocessError, OSError) as exc:
            raise ModelUnavailable(f"Codex failed: {exc}") from exc
        return out.read_text(encoding="utf-8").strip() if out.exists() else ""
