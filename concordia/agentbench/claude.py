"""An optional agent that asks Claude, through the Messages API, with the Python standard library only (urllib - the
repository has no dependencies).

The API key is read only from the ANTHROPIC_API_KEY environment variable and is used only in the request header: it
is never printed, logged or written to a file, and error messages never contain it.

The whole task - the brief, the lookup tables and every file - goes into one streaming request, and the reply must
hold the three CSV files as fenced code blocks. That fits the small month only; for the full month, give the task
folder to an agent with its own tools (see docs/AGENT_BENCHMARK.md).

Server-side fallbacks are deliberately not enabled: a fallback would let a different model answer, and the score must
belong to the model that was named. A refusal, a reply cut off at max_tokens or a stream error is a failed run and is
not graded - partial output is never scored as if it were complete.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

from .agents import Agent, AgentError
from .answer import fenced_blocks
from .brief import system_prompt

API_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2026-10-21"
DEFAULT_MODEL = "claude-opus-5-6"
DEFAULT_EFFORT = "high"
EFFORTS = ("low", "medium", "high", "xhigh", "max")
MAX_TOKENS = 128_000
MAX_PROMPT_CHARS = 1_500_000
RETRY_STATUS = (429, 500, 502, 503, 504, 529)
USAGE_FIELDS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")


def api_key() -> str:
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        raise AgentError("ANTHROPIC_API_KEY is not set in this window, so the Claude agent cannot run. "
                         "See docs/AGENT_BENCHMARK.md for how to set it.")
    if any(not 33 <= ord(ch) <= 126 for ch in key):
        raise AgentError("ANTHROPIC_API_KEY contains spaces, line breaks or unusual characters. Copy the key again.")
    return key


def scrub(text: str) -> str:
    """Belt and braces: hide the key if it ever ended up in a message."""
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    return text.replace(key, "[key hidden]") if len(key) >= 8 else text


class ClaudeAgent(Agent):
    name = "claude"

    def __init__(self, model: str = DEFAULT_MODEL, effort: str = DEFAULT_EFFORT, max_tokens: int = MAX_TOKENS,
                 timeout: float = 600, url: str = API_URL):
        if effort not in EFFORTS:
            raise ValueError(f"effort must be one of {', '.join(EFFORTS)}")
        self.model, self.effort, self.max_tokens, self.timeout, self.url = model, effort, max_tokens, timeout, url
        self.description = f"{model}, effort {effort}, the whole task in one request"
        self.reply_text = ""
        self.run_info: dict = {}
        self.format_notes: list = []           # problems with the reply's code blocks, added to the format errors

    def check(self) -> None:
        """Fail fast, before anything is generated, when the key is missing."""
        api_key()

    @staticmethod
    def prompt(task) -> str:
        parts = ["The task folder follows. Every file is given in full between <file path=\"...\"> and </file>.\n"]
        paths = sorted(task.rules_dir.glob("*.csv")) + task.file_list()
        for p in paths:
            text = p.read_text(encoding="utf-8", errors="replace")
            parts.append(f'<file path="{p.relative_to(task.folder).as_posix()}">\n{text.rstrip()}\n</file>\n')
        return "\n".join(parts)

    def solve(self, task):
        if task.size != "small":
            raise AgentError("The Claude agent sends the whole task in one request, so it only takes --size small. "
                             "For the full month, give the task folder to an agent with its own tools.")
        key = api_key()
        prompt = self.prompt(task)
        if len(prompt) > MAX_PROMPT_CHARS:
            raise AgentError(f"The task is too large for one request ({len(prompt):,} characters).")
        body = {"model": self.model, "max_tokens": self.max_tokens, "stream": True,
                "thinking": {"type": "adaptive"}, "output_config": {"effort": self.effort},
                "system": system_prompt(), "messages": [{"role": "user", "content": prompt}]}
        started = time.monotonic()
        self.run_info = {"requested_model": self.model, "effort": self.effort, "max_tokens": self.max_tokens}
        try:
            self._stream(body, key)
        finally:
            self.run_info["seconds"] = round(time.monotonic() - started, 1)
        stop = self.run_info.get("stop_reason")
        if stop == "refusal":
            raise AgentError("Claude declined the request (stop reason 'refusal') - nothing to grade.")
        if stop == "max_tokens":
            raise AgentError(f"The reply reached max_tokens ({self.max_tokens:,}) and was cut off - not graded.")
        if stop not in ("end_turn", "stop_sequence"):
            raise AgentError(f"The reply ended with stop reason '{stop}' - not graded.")
        self._write_blocks(task)
        return None

    # ------------------------------------------------------------------ the answer as files
    def _write_blocks(self, task) -> None:
        """Save each CSV block exactly as Claude wrote it; the harness reads and grades these files."""
        texts, self.format_notes = fenced_blocks(self.reply_text)
        task.answer_dir.mkdir(parents=True, exist_ok=True)
        for name, text in texts.items():
            (task.answer_dir / f"{name}.csv").write_text(text, encoding="utf-8")

    # ------------------------------------------------------------------ HTTP
    def _stream(self, body: dict, key: str) -> None:
        data = json.dumps(body).encode("utf-8")
        headers = {"content-type": "application/json", "x-api-key": key, "anthropic-version": API_VERSION,
                   "user-agent": "concordia-agent-bench"}
        for attempt in range(3):
            request = urllib.request.Request(self.url, data=data, headers=headers, method="POST")
            try:
                response = urllib.request.urlopen(request, timeout=self.timeout)
            except urllib.error.HTTPError as exc:
                detail = _error_detail(exc)
                if exc.code in RETRY_STATUS and attempt < 2:
                    time.sleep(_wait_seconds(exc, attempt))
                    continue
                if exc.code == 401:
                    raise AgentError("The Claude API did not accept the key (HTTP 401). Check ANTHROPIC_API_KEY.")
                raise AgentError(f"The Claude API answered HTTP {exc.code}: {detail}")
            except urllib.error.URLError as exc:
                raise AgentError(scrub(f"Could not reach the Claude API: {exc.reason}"))
            except OSError as exc:
                raise AgentError(scrub(f"Could not reach the Claude API: {type(exc).__name__}"))
            with response:
                self._read_events(response)
            return

    def _read_events(self, response) -> None:
        parts, blocks, usage = [], {}, {}
        info = self.run_info
        try:
            for raw in response:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                try:
                    event = json.loads(line[5:].strip())
                except ValueError:
                    continue
                kind = event.get("type")
                if kind == "message_start":
                    message = event.get("message") or {}
                    info["model"] = message.get("model")
                    usage.update(message.get("usage") or {})
                elif kind == "content_block_start":
                    block = event.get("content_block") or {}
                    blocks[event.get("index")] = block.get("type")
                    if block.get("type") == "text" and block.get("text"):
                        parts.append(block["text"])
                elif kind == "content_block_delta":
                    delta = event.get("delta") or {}
                    if delta.get("type") == "text_delta" and blocks.get(event.get("index")) == "text":
                        parts.append(delta.get("text", ""))
                elif kind == "message_delta":
                    info["stop_reason"] = (event.get("delta") or {}).get("stop_reason") or info.get("stop_reason")
                    usage.update(event.get("usage") or {})
                elif kind == "error":
                    error = event.get("error") or {}
                    raise AgentError(scrub(f"The reply stream stopped with an error: {error.get('type')}: "
                                           f"{str(error.get('message'))[:300]}"))
        except OSError as exc:
            raise AgentError(f"The connection broke while the reply was streaming ({type(exc).__name__}) - "
                             "not graded.")
        finally:
            self.reply_text = "".join(parts)
            info["usage"] = {k: usage[k] for k in USAGE_FIELDS if isinstance(usage.get(k), int)}


def _error_detail(exc: urllib.error.HTTPError) -> str:
    try:
        error = json.loads(exc.read().decode("utf-8", errors="replace")).get("error") or {}
        text = f"{error.get('type', 'error')}: {error.get('message', '')}"
    except (OSError, ValueError, AttributeError):
        text = exc.reason if isinstance(exc.reason, str) else "no details"
    finally:
        try:
            exc.close()
        except Exception:                                   # an error without a body has nothing to close
            pass
    return scrub(str(text)[:300])


def _wait_seconds(exc: urllib.error.HTTPError, attempt: int) -> float:
    try:
        return min(60.0, float(exc.headers.get("retry-after")))
    except (TypeError, ValueError, AttributeError):
        return (10.0, 30.0)[attempt]
