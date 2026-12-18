"""Secrets: read them from files, and keep them out of tool results and logs.

Two jobs, both here so that ``server.py`` stays close to upstream:

1. **Loading.** Each secret can come from the environment (``ROMM_TOKEN``) or from a file named by
   the ``_FILE`` form of the variable (``ROMM_TOKEN_FILE``). A file keeps the value out of
   ``/proc/<pid>/environ``, ``docker inspect`` and shell history. Setting both forms is a startup
   error, and so is a file that group or others can read. ``Settings.from_env`` calls
   :func:`read_secret` for every secret, so all of them enter the process in one place.

2. **Redaction.** :func:`install` wraps the server's ``call_tool`` once, so every tool result and
   every tool error passes through :class:`Redactor` on its way to the client, whichever tool
   produced it (compact tools, generic API tools, artifacts, sockets, and any added later). It
   also registers the configured secret values with ``logsafe`` so log lines, tracebacks included,
   are redacted by the stderr handler. A value is hidden in three ways:

   - an exact match of a configured secret (raw, JSON-escaped, or URL-encoded);
   - a string under a credential-like key (``token``, ``password``, ``secret``, ``cookie``,
     ``authorization``, ``api key``, ``credential``, ``private key``), wherever it sits in the
     result;
   - the credential shapes ``logsafe.redact_secrets`` knows (bearer tokens, JWTs, ``?token=``
     query parameters, PEM blocks, and so on).

Redaction is a second line. The first is never to put a token in a result: the tools take no
credential arguments (``tests/test_secrets.py`` fails if one is added) and ``Settings`` hides its
secrets from ``repr``.
"""

from __future__ import annotations

import base64
import json
import os
import re
import stat
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import quote, quote_plus

from mcp.server.mcpserver.exceptions import ToolError

from . import logsafe

REDACTED = "[redacted]"

# What a secret may be: one line, and small. A file bigger than this is not a token.
MAX_SECRET_BYTES = 16 * 1024
# A shorter configured value is not redacted by exact match: it would shred ordinary text (a
# password of "1" would blank every digit). Real tokens are far longer.
MIN_REDACTED_LENGTH = 4
# Guards the recursive walk against a pathological result.
MAX_DEPTH = 64

# Environment variable -> where the value lands in Settings. The ``_FILE`` form is the name plus
# "_FILE".
SECRET_VARIABLES = (
    "ROMM_TOKEN",
    "ROMM_PASSWORD",
    "ROMM_SESSION_COOKIE",
    "ROMM_DEVICE_TOKEN",
)
# Settings attributes that hold a secret value.
SECRET_FIELDS = (
    "romm_token",
    "romm_password",
    "romm_session_cookie",
    "romm_device_token",
)

# A key whose string value is a credential, wherever it appears in a result. Matched anywhere in
# the key, case-insensitively, so "access_token", "Set-Cookie" and "x-api-key" all count.
# "credential" is the TURN password in RomM's netplay ICE servers (GET /api/config, behind
# ROMM_ALLOW_ADMIN; docs/SECURITY-REVIEW.md, S4).
CREDENTIAL_KEY = re.compile(
    r"token|password|passwd|secret|cookie|authorization|api[-_ ]?key|credential|private[-_ ]?key",
    re.IGNORECASE,
)


class SecretError(ValueError):
    """A secret could not be loaded safely. The message never contains the secret itself."""


def _is_posix() -> bool:
    return os.name == "posix"


def read_secret_file(path: str, variable: str) -> str:
    """Return the stripped text of the secret file at ``path``, or raise ``SecretError``.

    ``variable`` is the ``_FILE`` variable that named it, used in messages. The file must be a
    regular file that only its owner can access: mode 0600, 0400, or tighter. The checks run on
    the open file descriptor (``fstat``), not on the path, so the file cannot be swapped between
    the check and the read. Symbolic links are followed (container secret mounts use them), and
    the mode checked is the target's.
    """
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_CLOEXEC", 0))
    except OSError as error:
        raise SecretError(f"{variable}: cannot open {path}: {error.strerror or 'error'}.") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise SecretError(f"{variable}: {path} is not a regular file.")
        if _is_posix() and info.st_mode & 0o077:
            mode = stat.S_IMODE(info.st_mode)
            raise SecretError(
                f"{variable}: {path} is readable by group or others (mode {mode:04o}). "
                f"Restrict it to its owner: chmod 600 {path}"
            )
        if info.st_size > MAX_SECRET_BYTES:
            raise SecretError(f"{variable}: {path} is larger than {MAX_SECRET_BYTES} bytes.")
        with os.fdopen(fd, "rb", closefd=False) as handle:
            raw = handle.read(MAX_SECRET_BYTES + 1)
    except OSError as error:
        raise SecretError(f"{variable}: cannot read {path}: {error.strerror or 'error'}.") from None
    finally:
        os.close(fd)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise SecretError(f"{variable}: {path} is not UTF-8 text.") from None
    value = text.strip()
    if not value:
        raise SecretError(f"{variable}: {path} is empty.")
    if "\n" in value or "\r" in value:
        raise SecretError(f"{variable}: {path} must hold the value on a single line.")
    return value


def read_secret(name: str, environ: Mapping[str, str] | None = None) -> str:
    """Return the secret ``name`` from the environment or from the file ``name``_FILE names.

    Empty when neither is set. Raises ``SecretError`` when both are set (a non-empty value in
    each: which one wins is a question to settle in the configuration, not here), or when the
    file is unsafe or unreadable.
    """
    env = os.environ if environ is None else environ
    value = env.get(name, "")
    file_variable = f"{name}_FILE"
    path = env.get(file_variable, "")
    if value and path:
        raise SecretError(f"Set only one of {name} and {file_variable}, not both.")
    if path:
        return read_secret_file(path, file_variable)
    return value


class Redactor:
    """Hides configured secret values and credential-like fields in text and structures."""

    def __init__(self, secrets: list[str]) -> None:
        values = {s for s in secrets if isinstance(s, str) and len(s) >= MIN_REDACTED_LENGTH}
        variants: set[str] = set()
        for value in values:
            variants.add(value)
            variants.add(json.dumps(value)[1:-1])  # as it appears inside a JSON string
            variants.add(quote(value, safe=""))
            variants.add(quote_plus(value))
        # Longest first, so a secret that contains another is hidden whole.
        self._literals = sorted((v for v in variants if v), key=len, reverse=True)
        self._pattern = (
            re.compile("|".join(re.escape(v) for v in self._literals)) if self._literals else None
        )

    @classmethod
    def from_settings(cls, settings: object) -> Redactor:
        secrets = [str(getattr(settings, name, "") or "") for name in SECRET_FIELDS]
        username = str(getattr(settings, "romm_username", "") or "")
        password = secrets[SECRET_FIELDS.index("romm_password")]
        if username and password:  # the HTTP Basic credential, as it travels in a header
            secrets.append(base64.b64encode(f"{username}:{password}".encode()).decode("ascii"))
        return cls(secrets)

    @property
    def patterns(self) -> list[re.Pattern[str]]:
        return [self._pattern] if self._pattern else []

    def text(self, value: str) -> str:
        """Hide configured secrets, then the credential shapes ``logsafe`` recognizes."""
        if self._pattern:
            value = self._pattern.sub(REDACTED, value)
        return logsafe.redact_secrets(value)

    def value(self, value: Any, *, credential: bool = False, _depth: int = 0) -> Any:
        """Return ``value`` with every string cleaned; a string under a credential-like key is hidden.

        Containers are copied, not changed in place. Only strings are hidden by key: a schema that
        names a field ``password`` (``{"password": {"type": "string"}}``) stays readable, and
        numbers, booleans and ``None`` keep their type so a typed result still validates.
        """
        if _depth > MAX_DEPTH:
            return REDACTED
        if isinstance(value, str):
            return REDACTED if credential and value else self.text(value)
        if isinstance(value, (bytes, bytearray)):
            return REDACTED if credential and value else value
        if isinstance(value, Mapping):
            return {
                (self.text(k) if isinstance(k, str) else k): self.value(
                    item, credential=_is_credential_key(k), _depth=_depth + 1
                )
                for k, item in value.items()
            }
        if isinstance(value, (list, tuple)):
            return [self.value(item, credential=credential, _depth=_depth + 1) for item in value]
        return value

    def json_text(self, value: str) -> str:
        """Clean the text of a tool result: JSON is cleaned as a structure, anything else as text."""
        try:
            parsed = json.loads(value)
        except ValueError:
            return self.text(value)
        if not isinstance(parsed, (dict, list)):
            return self.text(value)
        cleaned = self.value(parsed)
        if cleaned == parsed:
            return value
        # The SDK renders structured results with indent=2; keep that shape.
        return json.dumps(cleaned, indent=2, ensure_ascii=False)

    def result(self, result: Any) -> Any:
        """Clean a ``CallToolResult``: its text blocks, structured content and metadata.

        Anything that is not a ``CallToolResult`` (an ``InputRequiredResult``) passes through.
        """
        content = getattr(result, "content", None)
        if content is None or not hasattr(result, "model_copy"):
            return result
        update: dict[str, Any] = {"content": [self._block(block) for block in content]}
        structured = getattr(result, "structured_content", None)
        if structured is not None:
            update["structured_content"] = self.value(structured)
        meta = getattr(result, "meta", None)
        if meta is not None:
            update["meta"] = self.value(meta)
        return result.model_copy(update=update)

    def _block(self, block: Any) -> Any:
        text = getattr(block, "text", None)
        if isinstance(text, str) and hasattr(block, "model_copy"):
            return block.model_copy(update={"text": self.json_text(text)})
        return block

    def error(self, error: ToolError) -> ToolError:
        """The same error with its message cleaned (the original, when nothing changed)."""
        message = str(error)
        cleaned = self.text(message)
        if cleaned == message:
            return error
        try:
            return type(error)(cleaned)
        except TypeError:
            return ToolError(cleaned)


def _is_credential_key(key: object) -> bool:
    return isinstance(key, str) and bool(CREDENTIAL_KEY.search(key))


def install(mcp: Any, settings: object) -> Redactor:
    """Redact every tool result and error of ``mcp``, and every log line, against ``settings``.

    This is the single place redaction hooks the tool-result path: the SDK's request handler
    calls ``mcp.call_tool`` for every tool call and turns a raised ``ToolError`` into an error
    result, so wrapping that one method covers both a result and an error. The wrapper is set on
    the instance, leaving the class alone.

    The log half registers each configured secret with ``logsafe`` as a custom pattern, which the
    stderr handler from ``logsafe.setup_logging`` applies to every line even with address
    redaction off.
    """
    redactor = Redactor.from_settings(settings)
    for pattern in redactor.patterns:
        logsafe.register_custom_pattern(pattern, REDACTED)

    original: Callable[..., Any] = mcp.call_tool

    async def call_tool(*args: Any, **kwargs: Any) -> Any:
        try:
            result = await original(*args, **kwargs)
        except ToolError as error:
            cleaned = redactor.error(error)
            if cleaned is error:
                raise
            raise cleaned from None
        return redactor.result(result)

    setattr(mcp, "call_tool", call_tool)  # noqa: B010  (assigning a method; mypy rejects the plain form)
    return redactor
