"""Generate a route-by-route server-side validation inventory from OpenAPI."""

import json
import sys
from pathlib import Path

schema = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
rows = []
for path, methods in schema["paths"].items():
    for method, operation in methods.items():
        if method not in {"get", "post", "put", "patch", "delete"}:
            continue
        body = operation.get("requestBody", {}).get("content", {})
        references = []
        for media, data in body.items():
            shape = data.get("schema", {})
            references.append(
                media + ": " + shape.get("$ref", shape.get("type", "provider body"))
            )
        parameters = [
            p.get("name", p.get("$ref", "")) for p in operation.get("parameters", [])
        ]
        rows.append(
            {
                "method": method.upper(),
                "path": path,
                "body_schema": references,
                "query_path_parameters": parameters,
                "security": operation.get("security", schema.get("security", [])),
                "operation_id": operation.get("operationId"),
                "validation_boundary": (
                    "Django serializers/services + query guard; "
                    "provider callbacks validate signatures/raw payload"
                ),
            }
        )
output = Path(sys.argv[2])
output.write_text(
    json.dumps(
        {
            "operation_count": len(rows),
            "note": (
                "Schema/source inventory, not exhaustive behavioral testing. "
                "See API_VALIDATION_REDIS.md and test results."
            ),
            "operations": rows,
        },
        indent=2,
    )
    + "\n",
    encoding="utf-8",
)
print(f"Inventoried {len(rows)} API operations in {output}")
