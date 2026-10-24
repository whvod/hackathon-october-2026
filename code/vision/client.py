"""The only module that talks to a model provider. Everything else depends on the VisionClient protocol."""
from __future__ import annotations

import base64
import difflib
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from .usage import Usage

DEFAULT_MODEL = "gemini-3.8-flash"
KEY_VARIABLES = ("GEMINI_API_KEY", "GOOGLE_API_KEY")  # either one is accepted
VARIABLE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
THINKING_LEVEL = "low"  # the lowest level this model supports (minimal is not offered); thinking tokens are billed as output
IMAGE_RESOLUTION = "high"  # the documented recommendation for images; costs the same 1,120 tokens as the default
MAX_OUTPUT_TOKENS = 8192
SEED = 0  # with temperature 0, makes a repeated run as repeatable as the provider allows
RETRYABLE_STATUS = {429, 500, 502, 503, 504}
CONNECTION_ERRORS = {"APIConnectionError", "APITimeoutError"}  # matched by name: the SDK keeps these classes internal


class ModelError(RuntimeError):
    """The request failed in a way a retry will not fix: bad key, rejected request, blocked or cut-off answer."""


class TransientError(ModelError):
    """Rate limit, overload or network trouble: worth retrying after a pause."""

    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


@dataclass(frozen=True)
class Reply:
    text: str
    usage: Usage


class VisionClient(Protocol):
    provider: str
    model: str

    def read(self, image: bytes, mime_type: str, system: str, instruction: str, schema: dict) -> Reply: ...


def _env_pairs(path: Path) -> list[tuple[str, str]]:
    """The NAME=value lines of an .env file, as Windows tools write them: with a UTF-8 byte-order mark (Notepad),
    as UTF-16 (PowerShell's > redirect), and with bash-style `export NAME=value` lines (as in Google's docs)."""
    raw = path.read_bytes()
    text = raw.decode("utf-16") if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else raw.decode("utf-8-sig")
    pairs = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip().removeprefix("export ").strip()
        if VARIABLE_NAME.fullmatch(name):
            pairs.append((name, value.strip().strip("'\"")))
    return pairs


def load_env_file(path: Path) -> None:
    """Load an uncommitted .env file into the environment, never overriding variables that are already set."""
    try:
        pairs = _env_pairs(path)
    except (OSError, UnicodeError):
        return  # a missing or unreadable file is explained by api_key_problem() when no key turns up
    for name, value in pairs:
        os.environ.setdefault(name, value)


def api_key_problem(env_file: Path | None = None) -> str | None:
    """None when an API key is available; otherwise what is wrong and what to change. Never includes a value, and
    names a variable only when it is a near miss of the expected one, so a key typed in the wrong place stays unseen."""
    if any(os.environ.get(name) for name in KEY_VARIABLES):
        return None
    expected = f"{KEY_VARIABLES[0]} (or {KEY_VARIABLES[1]})"
    if env_file is None:
        return f"No API key found: set {expected} in the environment."
    if not env_file.is_file():
        notepad = env_file.with_name(env_file.name + ".txt")  # Notepad appends .txt to a name it does not recognise
        fix = f"Rename {notepad.name} to {env_file.name}." if notepad.is_file() else f"Create it there with one line: {KEY_VARIABLES[0]}=your-key"
        return f"No API key found, and there is no .env file at {env_file}. {fix}"
    try:
        pairs = _env_pairs(env_file)
    except (OSError, UnicodeError) as error:
        return f"No API key found: {env_file} could not be read ({type(error).__name__}). Save it as plain UTF-8 text."
    names = [name for name, _ in pairs]
    if any(name in KEY_VARIABLES and not value for name, value in pairs):
        return f"No API key found: {env_file} has a {KEY_VARIABLES[0]} line with nothing after the = sign."
    near_miss = next((n for n in names if n not in KEY_VARIABLES and difflib.get_close_matches(n.upper(), KEY_VARIABLES, n=1, cutoff=0.8)), None)
    if near_miss:
        return f"No API key found: {env_file} defines {near_miss}, but the program reads {expected}. Fix the spelling and capital letters of the name before the = sign."
    return f"No API key found: {env_file} has no {KEY_VARIABLES[0]}=... line (it defines {len(names)} variable(s)). Add one line: {KEY_VARIABLES[0]}=your-key"


class GeminiClient:
    provider = "google"

    def __init__(self, model: str = DEFAULT_MODEL, api_key: str | None = None, http_client: Any = None):
        self._key = api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if not self._key:
            raise ModelError("no API key found: set GEMINI_API_KEY in the environment or in an uncommitted .env file")
        try:  # imported here so replaying recordings never needs the SDK
            from google import genai
            from google.genai import types
        except ImportError:
            raise ModelError("the google-genai package is not installed: pip install -r requirements-live.txt") from None
        self.model = model
        options = types.HttpOptions(
            httpx_client=http_client,
            # The SDK retries silently by default, which would stack on extract.py's own (visible, Retry-After aware)
            # retries. Point its status-code retries at a code that never occurs so a failure surfaces at once.
            retry_options=types.HttpRetryOptions(attempts=1, http_status_codes=[599]),
        )
        self._client = genai.Client(api_key=self._key, http_options=options)

    def read(self, image: bytes, mime_type: str, system: str, instruction: str, schema: dict) -> Reply:
        try:
            interaction = self._client.interactions.create(
                model=self.model,
                system_instruction=system,
                input=[
                    {"type": "text", "text": instruction},
                    {"type": "image", "data": base64.b64encode(image).decode("ascii"), "mime_type": mime_type, "resolution": IMAGE_RESOLUTION},
                ],
                response_format={"type": "text", "mime_type": "application/json", "schema": schema},
                generation_config={
                    "temperature": 0,
                    "thinking_level": THINKING_LEVEL,
                    "max_output_tokens": MAX_OUTPUT_TOKENS,
                    "seed": SEED,
                },
                store=False,  # do not keep the screenshot or the answer on the provider's side
            )
        except Exception as error:  # noqa: BLE001 - classified below so callers only see ModelError / TransientError
            raise self._classify(error) from error

        if interaction.status != "completed":
            raise ModelError(f"the model did not finish: status {interaction.status}")
        text = (interaction.output_text or "").strip()
        if not text:
            raise ModelError("the model returned an empty answer")
        used = interaction.usage
        return Reply(
            text,
            Usage(
                input_tokens=getattr(used, "total_input_tokens", 0) or 0,
                output_tokens=getattr(used, "total_output_tokens", 0) or 0,
                thought_tokens=getattr(used, "total_thought_tokens", 0) or 0,
                cached_tokens=getattr(used, "total_cached_tokens", 0) or 0,
            ),
        )

    def _classify(self, error: Exception) -> ModelError:
        import httpx

        status = getattr(error, "status_code", None) or getattr(error, "code", None)
        message = f"{type(error).__name__}: {error}".replace(self._key, "[REDACTED]")
        dropped = isinstance(error, httpx.TransportError) or any(
            cls.__name__ in CONNECTION_ERRORS for cls in type(error).__mro__
        )
        if status in RETRYABLE_STATUS or dropped:
            return TransientError(message, _retry_after(error))
        return ModelError(message)


def _retry_after(error: Exception) -> float | None:
    headers = getattr(error, "headers", None) or getattr(getattr(error, "response", None), "headers", None)
    try:
        return float(headers.get("retry-after")) if headers is not None and headers.get("retry-after") else None
    except (TypeError, ValueError):
        return None
