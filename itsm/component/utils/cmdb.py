"""CMDB V7.3 request compatibility, including saved API configurations.

Only outgoing CC requests and their local validation schemas are normalized.
Responses and configurations belonging to other systems are left intact.
"""

import json
import re
from urllib.parse import unquote, unquote_plus, urlsplit, urlunsplit


SUPPLIER_ACCOUNT = "bk_supplier_account"
_REMOVED = object()
_CC_PATH = re.compile(
    r"^/(?:api/c/compapi(?:/v\d+|\{bk_api_ver\})?|component/compapi)/cc(?:/|$)",
    re.IGNORECASE,
)


def is_cmdb_api(system_code="", path=""):
    if str(system_code).upper() == "CC":
        return True
    try:
        return bool(_CC_PATH.match(urlsplit(path or "").path))
    except ValueError:
        return False


def prepare_cmdb_path(path, system_code=""):
    """Remove URL query parameters while preserving other values and encoding."""
    if not is_cmdb_api(system_code, path):
        return path
    parts = urlsplit(path or "")
    query = parts.query.split("&")
    cleaned = [
        item for item in query
        if unquote_plus(item.partition("=")[0]) != SUPPLIER_ACCOUNT
    ]
    if len(cleaned) == len(query):
        return path
    return urlunsplit(parts._replace(query="&".join(cleaned)))


def _child_context(key, context):
    if context == "response":
        return "response"
    if context == "data":
        return "literal"
    if context == "condition":
        return "literal" if key in ("value", "values") else "condition"
    if context == "fields":
        return "fields"
    if key == "data":
        return "data"
    if key == "fields":
        return "fields"
    if key in ("condition", "filter") or (isinstance(key, str) and key.endswith("_property_filter")):
        return "condition"
    return "literal"


def _clean_request(value, context="request"):
    if context == "literal":
        return value
    if isinstance(value, dict):
        # Both legacy conditions and the CMDB query builder use field rules.
        if context == "condition" and value.get("field") == SUPPLIER_ACCOUNT:
            return _REMOVED
        cleaned = {}
        for key, item in value.items():
            if key == SUPPLIER_ACCOUNT and context != "fields":
                continue
            # Attribute values and unrelated parameters are opaque business data.
            item = _clean_request(item, _child_context(key, context))
            if item is not _REMOVED:
                cleaned[key] = item
        # Do not leave an invalid, empty query-builder group after removing a rule.
        if context == "condition" and value.get("rules") and cleaned.get("rules") == []:
            return _REMOVED
        return cleaned
    if isinstance(value, list):
        cleaned = []
        for item in value:
            if context == "fields" and item == SUPPLIER_ACCOUNT:
                continue
            item = _clean_request(item, context)
            if item is not _REMOVED:
                cleaned.append(item)
        return cleaned
    if context == "fields" and value == SUPPLIER_ACCOUNT:
        return _REMOVED
    return value


def prepare_cmdb_request(params, system_code="", path=""):
    """Strip obsolete CC request fields without changing the stored input."""
    if not is_cmdb_api(system_code, path):
        return params
    cleaned = _clean_request(params)
    if isinstance(cleaned, dict) and cleaned.get("content_type") == "text":
        raw = cleaned.get("raw")
        if isinstance(raw, str):
            try:
                body = json.loads(raw)
            except (ValueError, TypeError):
                pass
            else:
                normalized = _clean_request(body)
                if normalized != body:
                    cleaned["raw"] = json.dumps(normalized, ensure_ascii=False)
    return cleaned


class _SchemaReferences:
    """Copy local reference targets per request context, preserving literal uses."""

    def __init__(self, root):
        self.root = root
        self.names = {}
        self.definitions = {}

    def prepare(self, reference, context):
        if not isinstance(reference, str) or not (reference == "#" or reference.startswith("#/")):
            return reference
        target = self.root
        try:
            if reference != "#":
                for token in unquote(reference[2:]).split("/"):
                    token = token.replace("~1", "/").replace("~0", "~")
                    target = target[int(token)] if isinstance(target, list) else target[token]
        except (KeyError, IndexError, TypeError, ValueError):
            return reference
        identity = (reference, context)
        if identity not in self.names:
            name = "__itsm_cmdb_{}".format(len(self.names))
            existing = self.root.get("definitions", {})
            while name in existing or name in self.definitions:
                name += "_"
            self.names[identity] = name
            # Register first so recursive references share the same normalized target.
            self.definitions[name] = {}
            self.definitions[name] = _clean_schema(target, context, self)
        return "#/definitions/{}".format(self.names[identity])

    def finish(self, schema):
        if self.definitions:
            schema["definitions"] = dict(self.root.get("definitions", {}), **self.definitions)
        return schema


def _clean_schema(value, context, references):
    if context == "literal":
        return value
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            if key == "properties" and isinstance(item, dict):
                item = {
                    name: _clean_schema(schema, _child_context(name, context), references)
                    for name, schema in item.items()
                    if context in ("response", "fields") or name != SUPPLIER_ACCOUNT
                }
            elif key == "required" and isinstance(item, list) and context != "fields":
                item = [name for name in item if name != SUPPLIER_ACCOUNT]
                if not item and SUPPLIER_ACCOUNT in value[key]:
                    # Draft04 forbids required=[]; omitting it means no required fields.
                    continue
            elif (
                key in ("dependencies", "dependentRequired", "dependentSchemas")
                and isinstance(item, dict) and context != "fields"
            ):
                dependencies = {}
                for name, dependency in item.items():
                    if name == SUPPLIER_ACCOUNT and context != "response":
                        continue
                    if isinstance(dependency, list):
                        names = [field for field in dependency if field != SUPPLIER_ACCOUNT]
                        if dependency and not names:
                            continue
                        dependencies[name] = names
                    else:
                        dependencies[name] = _clean_schema(dependency, context, references)
                item = dependencies
            elif key == "items":
                item = _clean_schema(item, context, references)
            elif key in ("allOf", "anyOf", "oneOf") and isinstance(item, list):
                item = [_clean_schema(schema, context, references) for schema in item]
            elif key == "$ref":
                item = references.prepare(item, context)
            # enum/default/examples and reference identifiers are not parameters.
            cleaned[key] = item
        return cleaned
    if isinstance(value, list):
        return [_clean_schema(item, context, references) for item in value]
    return value


def prepare_cmdb_schema(schema, system_code="", path=""):
    """Allow old saved schemas to validate requests without the removed field."""
    if not is_cmdb_api(system_code, path):
        return schema
    if isinstance(schema, list):
        # Only the root GET definition uses a list of named descriptors.
        return [item for item in schema if not (isinstance(item, dict) and item.get("name") == SUPPLIER_ACCOUNT)]
    references = _SchemaReferences(schema)
    return references.finish(_clean_schema(schema, "request", references))


def prepare_cmdb_response_schema(schema, system_code="", path=""):
    """Relax saved response requirements without removing optional output fields."""
    if not is_cmdb_api(system_code, path):
        return schema
    references = _SchemaReferences(schema)
    return references.finish(_clean_schema(schema, "response", references))
