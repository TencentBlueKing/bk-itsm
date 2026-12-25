"""CC request compatibility regressions; run with unittest without a database."""

import copy
import json
import unittest

import jsonschema

from itsm.component.utils.cmdb import (
    SUPPLIER_ACCOUNT,
    is_cmdb_api,
    prepare_cmdb_path,
    prepare_cmdb_request,
    prepare_cmdb_response_schema,
    prepare_cmdb_schema,
)


FIELD = SUPPLIER_ACCOUNT
CC_PATH = "/api/c/compapi/v2/cc/search_inst/"


class CmdbRequestTests(unittest.TestCase):
    def test_cc_routes_and_other_systems(self):
        paths = (
            CC_PATH,
            "/api/c/compapi/cc/search_inst/",
            "/api/c/compapi{bk_api_ver}/cc/search_inst/",
            "/component/compapi/cc/search_inst/",
            "https://esb.example/api/c/compapi/v2/cc/search_inst/",
        )
        for path in paths:
            with self.subTest(path=path):
                self.assertTrue(is_cmdb_api(path=path))
        self.assertTrue(is_cmdb_api("cc", "/custom/api/"))
        self.assertFalse(is_cmdb_api("GSE", "/api/c/compapi/v2/gse/get_agent_info/"))
        self.assertFalse(is_cmdb_api("OTHER", "/custom/cc/api/"))
        self.assertFalse(is_cmdb_api(path="http://[invalid"))

    def test_non_cc_request_and_schema_are_unchanged(self):
        request = {FIELD: "0", "fields": [FIELD]}
        schema = {"properties": {FIELD: {"type": "string"}}, "required": [FIELD]}
        self.assertIs(prepare_cmdb_request(request, "GSE"), request)
        self.assertIs(prepare_cmdb_schema(schema, "GSE"), schema)

    def test_request_removes_only_obsolete_fields_without_mutating_input(self):
        request = {
            FIELD: "0",
            "bk_obj_id": "biz",
            "condition": {FIELD: "0", "bk_biz_name": "业务"},
            "fields": {"biz": [FIELD, "bk_biz_id", "bk_biz_name"]},
            "data": [{FIELD: "0", "name": "keep"}],
            "description": FIELD,
        }
        original = copy.deepcopy(request)
        self.assertEqual(prepare_cmdb_request(request, "CC"), {
            "bk_obj_id": "biz",
            "condition": {"bk_biz_name": "业务"},
            "fields": {"biz": ["bk_biz_id", "bk_biz_name"]},
            "data": [{"name": "keep"}],
            "description": FIELD,
        })
        self.assertEqual(request, original)

    def test_scalar_and_integer_key_field_selection(self):
        self.assertEqual(prepare_cmdb_request({"fields": FIELD}, "CC"), {})
        self.assertEqual(prepare_cmdb_request({"fields": {7: [FIELD, "id"]}}, "CC"), {
            "fields": {7: ["id"]}
        })

    def test_model_names_do_not_change_field_selection_or_condition_context(self):
        for model in ("data", "condition", "fields", "custom_property_filter", FIELD):
            with self.subTest(model=model):
                self.assertEqual(prepare_cmdb_request({"fields": {model: [FIELD, "id"]}}, "CC"), {
                    "fields": {model: ["id"]}
                })
        removed = {"field": FIELD, "operator": "equal", "value": "0"}
        kept = {"field": "name", "operator": "equal", "value": "keep"}
        for model in ("data", "fields", "custom_property_filter"):
            with self.subTest(model=model):
                self.assertEqual(prepare_cmdb_request({"condition": {model: [removed, kept]}}, "CC"), {
                    "condition": {model: [kept]}
                })

    def test_business_metadata_and_transport_options_are_preserved(self):
        request = {
            FIELD: "0",
            "headers": {FIELD: "transport identity", "other": "keep"},
            "api_auth": {FIELD: "auth identity"},
            "data": {"field": FIELD, "fields": [FIELD], "name": "keep"},
            "metadata": {"field": FIELD, "name": "keep"},
        }
        expected = copy.deepcopy(request)
        expected.pop(FIELD)
        self.assertEqual(prepare_cmdb_request(request, "CC"), expected)

    def test_query_rules_do_not_remove_business_values(self):
        value = {FIELD: "literal content", "field": FIELD, "fields": [FIELD], "name": "keep"}
        request = {"filter": {"field": "metadata", "operator": "equal", "value": value}}
        self.assertEqual(prepare_cmdb_request(request, "CC"), request)
        request = {"condition": {"field": "metadata", "values": [value]}}
        self.assertEqual(prepare_cmdb_request(request, "CC"), request)

    def test_nested_attribute_values_and_unrelated_parameters_are_opaque(self):
        value = {FIELD: "business content", "keep": 1}
        request = {FIELD: "0", "data": {FIELD: "0", "custom_json": value}, "metadata": value}
        expected = {"data": {"custom_json": value}, "metadata": value}
        original = copy.deepcopy(request)
        self.assertEqual(prepare_cmdb_request(request, "CC"), expected)
        self.assertEqual(request, original)

    def test_query_builder_removes_obsolete_rules_and_empty_groups(self):
        kept = {"field": "bk_biz_name", "operator": "equal", "value": "业务"}
        removed = {"field": FIELD, "operator": "equal", "value": "0"}
        request = {"biz_property_filter": {"condition": "AND", "rules": [
            {"condition": "OR", "rules": [removed]}, kept,
        ]}}
        self.assertEqual(prepare_cmdb_request(request, "CC"), {
            "biz_property_filter": {"condition": "AND", "rules": [kept]}
        })
        self.assertEqual(prepare_cmdb_request({"filter": {"rules": [removed]}}, "CC"), {})
        self.assertEqual(prepare_cmdb_request({"filter": {"rules": []}}, "CC"), {"filter": {"rules": []}})

    def test_raw_json_body_and_unchanged_text(self):
        original = {"content_type": "text", "raw": json.dumps({FIELD: "0", "data": {"name": "业务"}})}
        cleaned = prepare_cmdb_request(original, "CC")
        self.assertEqual(json.loads(cleaned["raw"]), {"data": {"name": "业务"}})
        self.assertIn(FIELD, json.loads(original["raw"]))
        for raw in (None, 7, "invalid JSON", '{"name" : "业务"}', '"string"'):
            with self.subTest(raw=raw):
                request = {"content_type": "text", "raw": raw}
                self.assertEqual(prepare_cmdb_request(request, "CC"), request)


class CmdbSchemaTests(unittest.TestCase):
    def test_local_references_relax_required_without_changing_original_definitions(self):
        for keyword in ("definitions", "$defs"):
            schema = {"$schema": "http://json-schema.org/draft-04/schema#", "type": "object",
                      keyword: {"request": {"type": "object", "required": [FIELD, "count"],
                                           "properties": {FIELD: {"type": "string"}, "count": {"type": "number"}}}},
                      "$ref": "#/" + keyword + "/request"}
            original = copy.deepcopy(schema)
            cleaned = prepare_cmdb_schema(schema, "CC")
            jsonschema.Draft4Validator.check_schema(cleaned)
            jsonschema.Draft4Validator(cleaned).validate({"count": 7})
            with self.assertRaises(jsonschema.ValidationError):
                jsonschema.Draft4Validator(cleaned).validate({})
            self.assertEqual(schema, original)
            self.assertEqual(cleaned[keyword]["request"], original[keyword]["request"])

    def test_same_reference_has_distinct_request_and_literal_business_uses(self):
        definition = {"type": "object", "required": [FIELD], "properties": {FIELD: {"type": "string"}}}
        schema = {"type": "object", "definitions": {"shared": definition}, "properties": {
            "data": {"$ref": "#/definitions/shared"}, "metadata": {"$ref": "#/definitions/shared"},
        }}
        cleaned = prepare_cmdb_schema(schema, "CC")
        body = {"data": {FIELD: "0"}, "metadata": {FIELD: "business content"}}
        jsonschema.validate(prepare_cmdb_request(body, "CC"), cleaned)
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate({"data": {}, "metadata": {}}, cleaned)
        response = prepare_cmdb_response_schema(schema, "CC")
        jsonschema.validate({"data": {}, "metadata": {}}, response)

    def test_recursive_and_root_references_share_normalized_targets(self):
        schema = {"type": "object", "required": [FIELD], "properties": {
            FIELD: {"type": "string"}, "condition": {"$ref": "#"},
        }}
        cleaned = prepare_cmdb_schema(schema, "CC")
        jsonschema.validate({"condition": {"condition": {}}}, cleaned)
        self.assertEqual(len(cleaned["definitions"]), 1)
        ref = cleaned["properties"]["condition"]["$ref"]
        self.assertEqual(cleaned["definitions"][ref.rsplit("/", 1)[1]]["properties"]["condition"]["$ref"], ref)

    def test_reference_pointers_escaping_collisions_and_unresolved_values(self):
        schema = {"type": "object", "definitions": {
            "a/b~c": {"required": [FIELD]}, "__itsm_cmdb_0": {"type": "object"},
        }, "$ref": "#/definitions/a~1b~0c"}
        cleaned = prepare_cmdb_schema(schema, "CC")
        self.assertEqual(cleaned["$ref"], "#/definitions/__itsm_cmdb_0_")
        jsonschema.validate({}, cleaned)
        schema = {"allOf": [{"required": [FIELD]}], "$ref": "#/allOf/0"}
        jsonschema.validate({}, prepare_cmdb_schema(schema, "CC"))
        for reference in (None, 7, "https://example.invalid/schema.json", "#anchor", "#/missing", "#/allOf/x", "#/allOf/7", "#/allOf/0/x"):
            schema = {"allOf": [True], "$ref": reference}
            with self.subTest(reference=reference):
                self.assertEqual(prepare_cmdb_schema(schema, "CC"), schema)

    def test_field_selection_schema_preserves_model_identifiers(self):
        schema = {"properties": {"fields": {"type": "object", "required": [FIELD],
                  "dependencies": {FIELD: ["data"]}, "properties": {
                      FIELD: {"type": "array", "items": {"type": "string"}},
                      "data": {"type": "array", "items": {"type": "string"}},
                  }}}}
        self.assertEqual(prepare_cmdb_schema(schema, "CC"), schema)

    def test_schema_dependencies_no_longer_require_deprecated_parameter(self):
        schema = {"type": "object", "properties": {"bk_obj_id": {"type": "string"}, FIELD: {"type": "string"}},
                  "dependencies": {"bk_obj_id": [FIELD], FIELD: ["never_sent"]}}
        cleaned = prepare_cmdb_schema(schema, "CC")
        jsonschema.Draft4Validator.check_schema(cleaned)
        jsonschema.Draft4Validator(cleaned).validate({"bk_obj_id": "biz"})
        self.assertEqual(cleaned["dependencies"], {})
        for keyword in ("dependencies", "dependentRequired", "dependentSchemas"):
            dependency = [FIELD, "other"] if keyword != "dependentSchemas" else {"required": [FIELD, "other"]}
            schema = {"type": "object", keyword: {"id": dependency}}
            cleaned = prepare_cmdb_schema(schema, "CC")
            validator = jsonschema.Draft4Validator(cleaned) if keyword == "dependencies" else jsonschema.Draft202012Validator(cleaned)
            with self.subTest(keyword=keyword):
                validator.validate({"id": 1, "other": 2})
                with self.assertRaises(jsonschema.ValidationError):
                    validator.validate({"id": 1})
        # Preserve preexisting empty dependency lists rather than inventing constraints.
        self.assertEqual(prepare_cmdb_schema({"dependencies": {"id": []}}, "CC"), {"dependencies": {"id": []}})

    def test_response_dependency_preserves_other_fields_when_owner_is_present(self):
        schema = {"type": "object", "dependencies": {FIELD: ["id"], "id": [FIELD]}}
        cleaned = prepare_cmdb_response_schema(schema, "CC")
        jsonschema.Draft4Validator(cleaned).validate({"id": 1})
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.Draft4Validator(cleaned).validate({FIELD: "0"})

    def test_response_schema_relaxes_required_but_keeps_optional_output_fields(self):
        schema = {"type": "object", "required": ["data"], "properties": {
            "data": {"type": "array", "items": {"type": "object", "required": [FIELD, "id"],
                     "properties": {FIELD: {"type": "string"}, "id": {"type": "integer"}}}},
        }}
        original = copy.deepcopy(schema)
        cleaned = prepare_cmdb_response_schema(schema, "CC")
        jsonschema.validate({"data": [{"id": 1}]}, cleaned)
        self.assertIn(FIELD, cleaned["properties"]["data"]["items"]["properties"])
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate({"data": [{}]}, cleaned)
        self.assertEqual(schema, original)
        self.assertIs(prepare_cmdb_response_schema(schema, "GSE"), schema)

    def test_enum_default_and_reference_identifiers_are_not_parameters(self):
        value = {"name": FIELD, "id": "1"}
        schema = {
            "type": "object",
            "definitions": {FIELD: {"enum": [value]}},
            "properties": {
                "option": {"enum": [value, {"name": "other", "id": "2"}], "default": {FIELD: "keep"}},
                "reference": {"$ref": "#/definitions/" + FIELD},
            },
            "not": {"required": [FIELD]},
        }
        cleaned = prepare_cmdb_schema(schema, "CC")
        self.assertEqual(cleaned, schema)
        jsonschema.validate({"option": value, "reference": value}, cleaned)

    def test_schema_preserves_nested_business_attribute_constraints(self):
        attribute = {"type": "object", "required": [FIELD], "properties": {FIELD: {"type": "string"}}}
        schema = {"type": "object", "properties": {"data": {"type": "object", "properties": {
            FIELD: {"type": "string"}, "custom_json": attribute,
        }}}}
        cleaned = prepare_cmdb_schema(schema, "CC")
        self.assertNotIn(FIELD, cleaned["properties"]["data"]["properties"])
        self.assertEqual(cleaned["properties"]["data"]["properties"]["custom_json"], attribute)
        request = {"data": {FIELD: "0", "custom_json": {FIELD: "business content"}}}
        jsonschema.validate(prepare_cmdb_request(request, "CC"), cleaned)
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate({"data": {"custom_json": {}}}, cleaned)

    def test_array_items_and_positive_schema_composition(self):
        schema = {"allOf": [{"type": "object", "required": [FIELD]}], "properties": {
            "data": {"type": "array", "items": {"anyOf": [{"oneOf": [{
                "type": "object", "required": [FIELD, "name"],
                "properties": {FIELD: {"type": "string"}, "name": {"type": "string"}},
            }]}]}},
        }}
        jsonschema.validate({"data": [{"name": "keep"}]}, prepare_cmdb_schema(schema, "CC"))
        tuple_schema = {"properties": {"data": {"type": "array", "items": [{
            "type": "object", "required": [FIELD], "properties": {FIELD: {"type": "string"}},
        }]}}}
        jsonschema.Draft4Validator.check_schema(prepare_cmdb_schema(tuple_schema, "CC"))
        jsonschema.Draft4Validator(prepare_cmdb_schema(tuple_schema, "CC")).validate({"data": [{}]})

    def test_draft04_only_supplier_required_is_removed_at_all_levels(self):
        schema = {
            "$schema": "http://json-schema.org/draft-04/schema#",
            "type": "object",
            "required": [FIELD],
            "properties": {
                FIELD: {"type": "string"},
                "data": {"type": "object", "required": [FIELD], "properties": {FIELD: {"type": "string"}}},
            },
        }
        original = copy.deepcopy(schema)
        cleaned = prepare_cmdb_schema(schema, "CC")
        jsonschema.validate({}, cleaned)
        jsonschema.validate({"data": {}}, cleaned)
        self.assertNotIn("required", cleaned)
        self.assertNotIn("required", cleaned["properties"]["data"])
        self.assertEqual(schema, original)

    def test_other_required_fields_and_types_still_validate(self):
        schema = {
            "$schema": "http://json-schema.org/draft-04/schema#",
            "type": "object", "required": [FIELD, "bk_obj_id"], "additionalProperties": False,
            "properties": {FIELD: {"type": "string"}, "bk_obj_id": {"type": "string"}},
        }
        cleaned = prepare_cmdb_schema(schema, "CC")
        jsonschema.validate({"bk_obj_id": "biz"}, cleaned)
        for request in ({}, {"bk_obj_id": 7}, {"bk_obj_id": "biz", "extra": True}):
            with self.subTest(request=request), self.assertRaises(jsonschema.ValidationError):
                jsonschema.validate(request, cleaned)

    def test_get_parameter_definitions_and_existing_empty_required(self):
        self.assertIs(prepare_cmdb_schema(True, "CC"), True)
        parameters = [{"name": FIELD, "value": "0"}, {"name": "bk_host_id", "value": 7}]
        self.assertEqual(prepare_cmdb_schema(parameters, "CC"), [{"name": "bk_host_id", "value": 7}])
        schema = {"type": "object", "required": [], "properties": {}}
        self.assertEqual(prepare_cmdb_schema(schema, "CC"), schema)


class CmdbPathTests(unittest.TestCase):
    def test_query_string_removes_all_encoded_duplicates_and_preserves_other_bytes(self):
        path = CC_PATH + "?bk_supplier_account=0&name=a%20b&bk%5Fsupplier_account=1&keep=%2F%2F#part"
        expected = CC_PATH + "?name=a%20b&keep=%2F%2F#part"
        self.assertEqual(prepare_cmdb_path(path, "CC"), expected)
        self.assertEqual(prepare_cmdb_path(path), expected)

    def test_query_string_only_field_and_bare_field(self):
        for suffix in ("?bk_supplier_account=0", "?bk_supplier_account", "?bk%5Fsupplier_account="):
            with self.subTest(suffix=suffix):
                self.assertEqual(prepare_cmdb_path(CC_PATH + suffix, "CC"), CC_PATH)

    def test_non_cc_and_paths_without_supplier_are_unchanged(self):
        path = "/api/c/compapi/v2/gse/get_agent_info/?bk_supplier_account=0"
        self.assertEqual(prepare_cmdb_path(path, "GSE"), path)
        for path in (None, "", CC_PATH, CC_PATH + "?name=bk_supplier_account%3D0"):
            with self.subTest(path=path):
                self.assertEqual(prepare_cmdb_path(path, "CC"), path)


if __name__ == "__main__":
    unittest.main()
