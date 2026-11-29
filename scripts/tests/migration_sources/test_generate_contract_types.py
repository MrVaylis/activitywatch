import importlib.util
import json
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[2] / "migration" / "generate_contract_types.py"
SPEC = importlib.util.spec_from_file_location("generate_contract_types", SCRIPT)
generator = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(generator)


class ContractTypesTest(unittest.TestCase):
    def test_nullable_array_of_reference(self):
        value = generator.render({"type": ["array", "null"], "items": {"$ref": "#/definitions/Event"}}, {"Event": "LocalEvent"})
        self.assertEqual(value, "(Array<LocalEvent> | null)")

    def test_optional_and_required_properties(self):
        schema = {"type": "object", "properties": {"id": {"type": "integer"}, "metadata": {"type": "string", "readOnly": True}}, "required": ["id"]}
        self.assertEqual(generator.render(schema, {}), '{ "id": number; readonly "metadata"?: string; }')

    def test_arbitrary_json_map(self):
        self.assertEqual(generator.render({"type": "object", "additionalProperties": True}, {}), "Record<string, JsonValue>")

    def test_unknown_schema_keyword_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "unsupported JSON Schema keywords"):
            generator.render({"type": "string", "pattern": "^x"}, {})

    def test_unresolved_reference_fails(self):
        with self.assertRaisesRegex(ValueError, "reference"):
            generator.render({"$ref": "#/definitions/Unknown"}, {})

    def test_current_catalog_matches_generated_file(self):
        catalog = json.loads(generator.CATALOG.read_text(encoding="utf-8"))
        generated = generator.generate(catalog)
        self.assertEqual(generated, generator.OUTPUT.read_text(encoding="utf-8"))
        for name in catalog["models"]:
            self.assertIn(f"export type {name} =", generated)


if __name__ == "__main__":
    unittest.main()
