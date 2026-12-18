"""Build example bodies that validate against the recorded RomM OpenAPI document.

`tests/fixtures/romm-5.5.2-openapi.json` is the complete OpenAPI document of a real RomM 5.5.2,
including `components.schemas`. A test that fakes a RomM response should not hand-write the JSON:
a hand-written body drifts from what RomM sends, and the test keeps passing. Ask this module for
one instead, and it is checked against the schema before you get it:

    from romm_schema import example_body, example_response

    device = example_body("DeviceSchema", name="Handheld", sync_mode="push_pull")
    sessions = example_response("get", "/api/sync/sessions", items=[...])

The example is the smallest valid one: required properties only, the first enum value, the first
non-null branch of a union, an empty array unless `minItems` says otherwise. Pass field values as
keywords to say what matters to the test; a body that then breaks the schema raises
`jsonschema.ValidationError` here, not three layers down in the code under test.

Generated values are generic (`example`, `example.com`, `1`), never real data.
"""

import copy
import functools
import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

FIXTURE_NAME = "romm-5.5.2-openapi.json"
FIXTURE = Path(__file__).parent / "fixtures" / FIXTURE_NAME

_FORMATS = {
    "date-time": "2026-01-01T00:00:00Z",
    "date": "2026-01-01",
    "time": "00:00:00Z",
    "uuid": "00000000-0000-4000-8000-000000000000",
    "uri": "https://example.com/",
    "email": "user@example.com",
    "binary": "example",
    "password": "example",
}
_NULL = {"type": "null"}


@functools.cache
def _load(path: Path) -> dict[str, Any]:
    document: dict[str, Any] = json.loads(path.read_text())
    return document


def load_document(path: Path = FIXTURE) -> dict[str, Any]:
    """The recorded OpenAPI document. Shared between callers: do not modify it."""
    return _load(path)


def schema_names(document: dict[str, Any] | None = None) -> list[str]:
    return sorted((document or load_document())["components"]["schemas"])


def resolve(ref: str, document: dict[str, Any] | None = None) -> dict[str, Any]:
    """Follow a local `#/...` reference."""
    if not ref.startswith("#/"):
        raise ValueError(f"only local references are supported: {ref!r}")
    node: Any = document or load_document()
    for part in ref[2:].split("/"):
        node = node[part.replace("~1", "/").replace("~0", "~")]
    return node  # type: ignore[no-any-return]


def validate(
    schema: dict[str, Any] | str, instance: Any, document: dict[str, Any] | None = None
) -> None:
    """Raise `jsonschema.ValidationError` unless `instance` fits `schema`.

    `schema` is a schema object (which may hold `$ref`s) or a schema name such as "DeviceSchema".
    """
    document = document or load_document()
    if isinstance(schema, str):
        schema = {"$ref": f"#/components/schemas/{schema}"}
    wrapped = {**schema, "components": document["components"]}
    Draft202012Validator(wrapped).validate(instance)


def example_body(schema_name: str, /, **fields: Any) -> Any:
    """A minimal valid instance of `components.schemas[schema_name]`, with `fields` set on top.

    Every parameter before `**fields` is positional-only, so any property name (`name`, `status`)
    can be a keyword.
    """
    return _checked(
        {"$ref": f"#/components/schemas/{schema_name}"}, None, fields, fill_optional=False
    )


def full_example_body(schema_name: str, /, **fields: Any) -> Any:
    """Like `example_body`, but with every optional property filled in too."""
    return _checked(
        {"$ref": f"#/components/schemas/{schema_name}"}, None, fields, fill_optional=True
    )


def operation(method: str, path: str, document: dict[str, Any] | None = None) -> dict[str, Any]:
    spec: dict[str, Any] = (document or load_document())["paths"][path][method.lower()]
    return spec


def response_schema(
    method: str, path: str, status: str = "200", document: dict[str, Any] | None = None
) -> dict[str, Any] | None:
    """The JSON schema of one response, or None when the operation declares no JSON body."""
    spec = operation(method, path, document)
    content = spec["responses"][status].get("content", {})
    media = content.get("application/json")
    return media.get("schema") if media else None


def request_schema(
    method: str,
    path: str,
    content_type: str = "application/json",
    document: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    body = operation(method, path, document).get("requestBody")
    if not body:
        return None
    media = body.get("content", {}).get(content_type)
    return media.get("schema") if media else None


def example_response(method: str, path: str, status: str = "200", /, **fields: Any) -> Any:
    """A valid JSON response for one operation, such as `("get", "/api/devices")`.

    An array response comes back as `[]`; build elements with `example_body` and check the list
    with `validate_response`.
    """
    schema = response_schema(method, path, status)
    if schema is None:
        raise ValueError(f"{method.upper()} {path} {status} declares no JSON response body")
    return _checked(schema, None, fields, fill_optional=False)


def example_request(
    method: str, path: str, content_type: str = "application/json", /, **fields: Any
) -> Any:
    """A valid request body for one operation."""
    schema = request_schema(method, path, content_type)
    if schema is None:
        raise ValueError(f"{method.upper()} {path} declares no {content_type} request body")
    return _checked(schema, None, fields, fill_optional=False)


def validate_response(
    method: str,
    path: str,
    instance: Any,
    status: str = "200",
    document: dict[str, Any] | None = None,
) -> None:
    schema = response_schema(method, path, status, document)
    if schema is None:
        raise ValueError(f"{method.upper()} {path} {status} declares no JSON response body")
    validate(schema, instance, document)


def _checked(
    schema: dict[str, Any],
    document: dict[str, Any] | None,
    fields: dict[str, Any],
    *,
    fill_optional: bool,
) -> Any:
    document = document or load_document()
    value = _Builder(document, fill_optional).build(schema)
    if fields:
        if not isinstance(value, dict):
            raise ValueError("field overrides need an object schema")
        value = {**value, **copy.deepcopy(fields)}
    validate(schema, value, document)
    return value


class _Builder:
    def __init__(self, document: dict[str, Any], fill_optional: bool) -> None:
        self.document = document
        self.fill_optional = fill_optional
        self.active: list[str] = []  # the `$ref`s being expanded, to stop recursion

    def build(self, schema: dict[str, Any] | bool) -> Any:
        if schema is True or schema == {}:
            return {}
        if schema is False:
            raise ValueError("the schema accepts nothing")
        if "$ref" in schema:
            ref = schema["$ref"]
            if ref in self.active:
                raise _Recursive(ref)
            self.active.append(ref)
            try:
                merged = {
                    **resolve(ref, self.document),
                    **{k: v for k, v in schema.items() if k != "$ref"},
                }
                return self.build(merged)
            finally:
                self.active.pop()
        if "const" in schema:
            return copy.deepcopy(schema["const"])
        if "enum" in schema:
            return copy.deepcopy(schema["enum"][0])
        if "allOf" in schema:
            parts = [self.build(part) for part in schema["allOf"]]
            if all(isinstance(p, dict) for p in parts):
                return {k: v for p in parts for k, v in p.items()}
            return parts[0]
        for key in ("anyOf", "oneOf"):
            if key in schema:
                return self._first_branch(schema[key])
        if "default" in schema and schema["default"] is not None:
            return copy.deepcopy(schema["default"])
        kind = schema.get("type")
        if isinstance(kind, list):
            kind = next((k for k in kind if k != "null"), "null")
        if kind is None:
            kind = "object" if "properties" in schema else "string"
        return getattr(self, "_" + kind)(schema)

    def _first_branch(self, branches: list[dict[str, Any]]) -> Any:
        error: Exception | None = None
        for branch in [b for b in branches if b != _NULL] + [b for b in branches if b == _NULL]:
            try:
                return self.build(branch)
            except _Recursive as exc:
                error = exc
        raise error or ValueError("a union with no branches")

    def _object(self, schema: dict[str, Any]) -> dict[str, Any]:
        required = set(schema.get("required", []))
        out: dict[str, Any] = {}
        for name, prop in schema.get("properties", {}).items():
            if name in required:
                out[name] = self._timestamp_hint(name, self.build(prop))
            elif self.fill_optional:
                try:
                    out[name] = self._timestamp_hint(name, self.build(prop))
                except (_Recursive, ValueError):
                    continue  # no valid value to invent; the caller can pass one
        return out

    @staticmethod
    def _timestamp_hint(name: str, value: Any) -> Any:
        # RomM leaves its timestamps as plain strings in the schema (no `format`), so a value that
        # code parses as a time ("created_at", "last_seen") would otherwise be "example".
        if value == "example" and (name.endswith("_at") or name == "last_seen"):
            return _FORMATS["date-time"]
        return value

    def _array(self, schema: dict[str, Any]) -> list[Any]:
        count = schema.get("minItems", 0)
        items = schema.get("items", {})
        if not count:
            return []
        values = [self.build(items) for _ in range(count)]
        if schema.get("uniqueItems") and count > 1:
            raise ValueError("cannot build distinct items; pass the array as a field value")
        return values

    def _string(self, schema: dict[str, Any]) -> str:
        if "pattern" in schema:
            raise ValueError(
                f"cannot build a string for pattern {schema['pattern']!r}; pass it as a field value"
            )
        text = _FORMATS.get(schema.get("format", ""), "example")
        if "minLength" in schema and len(text) < schema["minLength"]:
            text = text.ljust(schema["minLength"], "x")
        if "maxLength" in schema:
            text = text[: schema["maxLength"]]
        return text

    def _integer(self, schema: dict[str, Any]) -> int:
        value = 1
        if "minimum" in schema:
            value = max(value, int(schema["minimum"]))
        if "exclusiveMinimum" in schema:
            value = max(value, int(schema["exclusiveMinimum"]) + 1)
        if "maximum" in schema:
            value = min(value, int(schema["maximum"]))
        return value

    def _number(self, schema: dict[str, Any]) -> float:
        return float(self._integer(schema))

    def _boolean(self, schema: dict[str, Any]) -> bool:
        return False

    def _null(self, schema: dict[str, Any]) -> None:
        return None


class _Recursive(Exception):
    pass
