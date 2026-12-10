# Positive cases for dt-llm-boundary-anthropic-import: every form of the import is flagged.
import importlib

# ruleid: dt-llm-boundary-anthropic-import
import anthropic

# ruleid: dt-llm-boundary-anthropic-import
import anthropic as llm

# ruleid: dt-llm-boundary-anthropic-import
import anthropic.types

# ruleid: dt-llm-boundary-anthropic-import
from anthropic import Anthropic

# ruleid: dt-llm-boundary-anthropic-import
from anthropic.types import Message


def lazy() -> object:
    # ruleid: dt-llm-boundary-anthropic-import
    import anthropic

    return anthropic


def dynamic() -> object:
    # ruleid: dt-llm-boundary-anthropic-import
    return importlib.import_module("anthropic")
