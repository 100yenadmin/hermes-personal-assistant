"""Use the available safe YAML loader."""
try:
    import yaml
except ImportError:
    yaml = None

try:
    from ruamel.yaml import YAML, YAMLError as RuamelYAMLError
except ImportError:
    YAML = RuamelYAMLError = None

YAMLError = tuple(error for error in (getattr(yaml, "YAMLError", None), RuamelYAMLError) if error is not None)
if yaml is None and YAML is None:
    raise ImportError("Personal Assistant needs PyYAML or ruamel.yaml to load YAML.")


def safe_load(text):
    if yaml is not None:
        return yaml.safe_load(text)
    loader = YAML(typ="safe", pure=True)
    loader.version = (1, 1)  # Read like PyYAML and Hermes core: `yes`/`on` are booleans, `010` is octal.
    return loader.load(text)
