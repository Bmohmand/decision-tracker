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


def read_base(text: str):
    # ok: dt-no-unsafe-yaml-load
    first = yaml.load(text, Loader=yaml.BaseLoader)
    # ok: dt-no-unsafe-yaml-load
    second = yaml.load(text, yaml.CBaseLoader)
    # ok: dt-no-unsafe-yaml-load
    third = yaml.load(text, Loader=yaml.CSafeLoader)
    return first, second, third
