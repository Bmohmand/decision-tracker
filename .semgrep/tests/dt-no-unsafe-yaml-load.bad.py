# Positive cases for dt-no-unsafe-yaml-load.
import yaml


def read(text: str):
    # ruleid: dt-no-unsafe-yaml-load
    return yaml.load(text)


def read_full(text: str):
    # ruleid: dt-no-unsafe-yaml-load
    return yaml.load(text, Loader=yaml.FullLoader)


def read_unsafe(text: str):
    # ruleid: dt-no-unsafe-yaml-load
    return yaml.load(text, yaml.Loader)


def read_all(text: str):
    # ruleid: dt-no-unsafe-yaml-load
    return list(yaml.load_all(text, Loader=yaml.UnsafeLoader))
