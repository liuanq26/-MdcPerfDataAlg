# -*- coding: utf-8 -*-
"""hub.yaml loading.

PyYAML is used when available; the fallback parser understands the small
subset used by config/hub.yaml (nested maps, lists of scalars, lists of
maps, ``key: value`` scalars).  It is deliberately dumb: anything fancier
belongs in the YAML file only if PyYAML is present.
"""
from __future__ import print_function

import os

DEFAULTS = {
    "hub": {
        "root": "",
        "name": "checkhub",
        "packages": [],
        "site": "state/site",
        "public": "public",
        "data_class": "test",
        "include_self": True,
        "python": "python3",
    },
    "publish": {
        "default_profile": "test",
        "profiles": {
            "test": {
                "data_class": "test",
                "order": ["dir", "git"],
                "git": {"branch": "main", "subdir": "data", "push": False},
            },
            "prod": {
                "data_class": "prod",
                "order": ["rsync"],
                "rsync": {"dest": ""},
            },
        },
    },
    "scheduler": {
        "delay_min": 120,
        "backoff_min": [15, 30, 60],
        "max_wait_hours": 6,
        "tick_sec": 30,
    },
    "shim": {"debounce_min": 10},
    "serve": {"host": "0.0.0.0", "port": 8765},
}


def _deep_merge(base, extra):
    out = dict(base)
    for key, val in (extra or {}).items():
        if isinstance(val, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], val)
        else:
            out[key] = val
    return out


def _strip_comment(line):
    out = []
    quote = None
    for ch in line:
        if quote:
            out.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in ("'", '"'):
            quote = ch
            out.append(ch)
            continue
        if ch == "#":
            break
        out.append(ch)
    return "".join(out).rstrip()


def _scalar(text):
    text = text.strip()
    if text == "" or text == "~" or text.lower() == "null":
        return None
    if text.lower() in ("true", "yes", "on"):
        return True
    if text.lower() in ("false", "no", "off"):
        return False
    if (text.startswith("'") and text.endswith("'")) or \
       (text.startswith('"') and text.endswith('"')):
        return text[1:-1]
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        pass
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        if not inner:
            return []
        return [_scalar(p) for p in inner.split(",")]
    return text


def mini_yaml(text):
    """Parse the subset of YAML used by hub.yaml."""
    root = {}
    stack = [(-1, root)]          # (indent, container)
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        raw = lines[i]
        i += 1
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        line = _strip_comment(raw.strip())
        if not line:
            continue
        while stack and indent <= stack[-1][0]:
            stack.pop()
        if not stack:
            stack = [(-1, root)]
        parent = stack[-1][1]
        if line.startswith("- "):
            if not isinstance(parent, list):
                continue
            item = line[2:].strip()
            if item and ":" in item and not item.startswith(("[", "{")):
                key, _, val = item.partition(":")
                d = {key.strip(): _scalar(val)}
                parent.append(d)
                stack.append((indent, d))
            else:
                parent.append(_scalar(item))
            continue
        if ":" not in line:
            continue
        key, _, val = line.partition(":")
        key = key.strip()
        val = val.strip()
        if val == "":
            # look ahead to decide map vs list
            j = i
            while j < len(lines) and (not lines[j].strip() or lines[j].lstrip().startswith("#")):
                j += 1
            nxt = lines[j] if j < len(lines) else ""
            container = [] if nxt.strip().startswith("- ") else {}
            parent[key] = container
            stack.append((indent, container))
        else:
            parent[key] = _scalar(val)
    return root


def yaml_load(path):
    with open(path, "r", encoding="utf-8") as fh:
        text = fh.read()
    try:
        import yaml
        return yaml.safe_load(text) or {}
    except Exception:
        return mini_yaml(text)


class Config(object):
    def __init__(self, path=None, root=None):
        self.path = path or default_config_path(root)
        self.data = _deep_merge(DEFAULTS, yaml_load(self.path) if os.path.isfile(self.path) else {})
        if root:
            self.data["hub"]["root"] = root

    # -- convenience -----------------------------------------------------
    def get(self, dotted, default=None):
        node = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    @property
    def root(self):
        return os.path.abspath(self.data["hub"].get("root") or os.environ.get("CHECKHUB_HOME")
                               or os.path.join(os.path.dirname(__file__), "..", ".."))

    @property
    def packages(self):
        out = []
        for item in self.data["hub"].get("packages") or []:
            if isinstance(item, dict):
                path = item.get("path")
                name = item.get("name")
            else:
                path = item
                name = None
            path = os.path.expanduser(str(path))
            if not os.path.isabs(path):
                path = os.path.join(self.root, path)
            out.append((name, os.path.abspath(path)))
        return out

    @property
    def site(self):
        return os.path.join(self.root, self.data["hub"].get("site") or "state/site")

    @property
    def public(self):
        return os.path.join(self.root, self.data["hub"].get("public") or "public")

    @property
    def state(self):
        return os.path.join(self.root, "state")

    @property
    def data_class(self):
        return self.data["hub"].get("data_class") or "test"

    @property
    def python(self):
        return self.data["hub"].get("python") or "python3"


def default_config_path(root=None):
    env = os.environ.get("CHECKHUB_CONFIG")
    if env:
        return env
    if root:
        return os.path.join(root, "config", "hub.yaml")
    return os.path.join(os.path.dirname(__file__), "..", "..", "config", "hub.yaml")
