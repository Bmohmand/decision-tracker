# Negative cases for dt-llm-boundary-anthropic-import: nothing here imports the SDK.
import importlib

# ok: dt-llm-boundary-anthropic-import
import json

# ok: dt-llm-boundary-anthropic-import
from decision_tracker import reasons

# ok: dt-llm-boundary-anthropic-import
import anthropic_stub_for_tests


def provider() -> str:
    # ok: dt-llm-boundary-anthropic-import
    return "anthropic"


def dynamic() -> object:
    # ok: dt-llm-boundary-anthropic-import
    return importlib.import_module("json")
