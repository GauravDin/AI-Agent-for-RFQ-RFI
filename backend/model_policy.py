"""Model names retired by this project, including their standard Ollama aliases."""
import re

_RETIRED = re.compile(r'(?:(?:registry\.ollama\.ai(?::443)?/)?library/)?qwen3:(?:8|14)b(?:[-_.][\w.-]+)?', re.I)


def is_retired_model(name):
    return isinstance(name,str) and _RETIRED.fullmatch(name.strip()) is not None
