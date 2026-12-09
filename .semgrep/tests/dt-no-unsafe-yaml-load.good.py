# Negative cases for dt-no-unsafe-yaml-load.
import yaml


def read(text: str):
    # ok: dt-no-unsafe-yaml-load
    return yaml.safe_load(text)


def read_kw(text: str):
    # ok: dt-no-unsafe-yaml-load
    return yaml.load(text, Loader=yaml.SafeLoader)


def read_positional(text: str):
    # ok: dt-no-unsafe-yaml-load
    return yaml.load(text, yaml.CSafeLoader)


def read_all(text: str):
    # ok: dt-no-unsafe-yaml-load
    return list(yaml.safe_load_all(text))
