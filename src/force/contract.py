from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, create_model

PYTHON_TYPES: dict[str, Any] = {
    "string": str,
    "number": float,
    "integer": int,
    "boolean": bool,
    "array": list,
    "object": dict,
}
ENVELOPE_PROPERTIES = {
    "confidence": {"type": "number", "description": "How sure you are, from 0 to 1"},
    "confidence_rationale": {"type": "string", "description": "One sentence explaining the confidence"},
}


class ContractError(Exception):
    pass


class Envelope(BaseModel):
    model_config = ConfigDict(extra="allow")

    confidence: float = Field(ge=0, le=1)
    confidence_rationale: str


def reply_schema(output_schema: dict[str, Any] | None) -> dict[str, Any]:
    declared = output_schema or {}
    properties = {**declared.get("properties", {}), **ENVELOPE_PROPERTIES}
    required = [name for name in declared.get("required", []) if name not in ENVELOPE_PROPERTIES]
    return {"type": "object", "properties": properties, "required": [*required, *ENVELOPE_PROPERTIES]}


def reply_model(output_schema: dict[str, Any] | None) -> type[Envelope]:
    declared = output_schema or {}
    required = set(declared.get("required", []))
    fields: dict[str, Any] = {}
    for name, spec in declared.get("properties", {}).items():
        if name in ENVELOPE_PROPERTIES:
            continue
        python_type = PYTHON_TYPES.get(str(spec.get("type", "")), Any)
        fields[name] = (python_type, ...) if name in required else (python_type | None, None)
    return create_model("AgentReply", __base__=Envelope, **fields)


def check_reply(raw: dict[str, Any], output_schema: dict[str, Any] | None) -> dict[str, Any]:
    try:
        return reply_model(output_schema).model_validate(raw).model_dump()
    except ValidationError as error:
        problems = [f"'{'.'.join(str(part) for part in issue['loc'])}': {issue['msg']}" for issue in error.errors()]
        raise ContractError("; ".join(problems)) from error
