# -*- coding: utf-8 -*-
"""Package discovery from the checkhub README markers."""
from __future__ import print_function

import os

from . import marker as marker_mod


class Package(object):
    def __init__(self, marker, path):
        self.marker = marker
        self.path = os.path.abspath(path)
        self.name = marker.get("name") or os.path.basename(self.path)
        self.title = marker.get("title") or self.name
        self.submit = self._exe(marker.get("submit"))
        self.check = self._exe(marker.get("check"))
        extra = marker.get("extra") or {}
        # optional CLI verbs: noise_check.exe submit|collect <dates>
        self.submit_prefix = extra.get("submit_prefix") or ""
        self.check_prefix = extra.get("check_prefix") or extra.get("collect") or ""
        self.precheck = marker.get("precheck")
        self.result = self._abs(marker.get("result") or "../result")
        self.hist = marker.get("hist") or "hist"
        self.params_file = self._abs(marker.get("params") or "Parameter.txt")
        self.config_file = self._abs(marker.get("config") or "config/default.yaml")
        self.results = marker.get("results") or ""
        self.plot_bin = self._abs(marker.get("plot_bin") or "")
        self.trigger = [x.strip() for x in (marker.get("trigger") or "check").split(",") if x.strip()]
        self.delay_min = marker.get("delay_min") or 120
        self.include_self = marker.get("include_self")
        self.pages = marker.get("pages") or []

    def _abs(self, rel):
        if not rel:
            return ""
        if os.path.isabs(rel):
            return rel
        return os.path.normpath(os.path.join(self.path, rel))

    def _exe(self, name):
        if not name:
            return ""
        return self._abs(name)

    @property
    def hist_dir(self):
        return os.path.join(self.result, self.hist)

    @property
    def readme(self):
        return os.path.join(self.path, "README.md")

    def exe_for(self, kind):
        if kind == "submit":
            return self.submit
        if kind == "check":
            return self.check
        return self.check

    def as_dict(self):
        return {
            "name": self.name, "title": self.title, "path": self.path,
            "submit": self.submit, "check": self.check, "precheck": self.precheck,
            "result": self.result, "hist": self.hist_dir, "params": self.params_file,
            "config": self.config_file, "results": self.results, "plot_bin": self.plot_bin,
            "trigger": self.trigger, "delay_min": self.delay_min,
            "pages": self.pages,
        }

    def __repr__(self):
        return "<Package %s %s>" % (self.name, self.path)


def load_package(path):
    readme = os.path.join(path, "README.md")
    if not os.path.isfile(readme):
        return None, "%s: no README.md" % path
    marker = marker_mod.read_marker(readme)
    if not marker:
        return None, "%s: no checkhub marker in README.md" % path
    if not marker.get("name"):
        return None, "%s: marker has no name" % path
    return Package(marker, path), None


def discover(cfg):
    """Return (packages, errors)."""
    packages, errors, seen = [], [], {}
    roots = cfg.packages
    for declared, path in roots:
        if not os.path.isdir(path):
            errors.append("%s: package directory not found" % path)
            continue
        candidates = [path]
        # a parent directory holding several packages
        if not os.path.isfile(os.path.join(path, "README.md")):
            candidates = [os.path.join(path, d) for d in sorted(os.listdir(path))
                          if os.path.isdir(os.path.join(path, d))
                          and os.path.isfile(os.path.join(path, d, "README.md"))]
            if not candidates:
                errors.append("%s: no README.md and no package subdirectory" % path)
                continue
        for cand in candidates:
            pkg, err = load_package(cand)
            if err:
                errors.append(err)
                continue
            if pkg.name in seen:
                errors.append("duplicate package name %r (%s and %s)"
                              % (pkg.name, seen[pkg.name], pkg.path))
                continue
            seen[pkg.name] = pkg.path
            packages.append(pkg)
    packages.sort(key=lambda p: p.name)
    return packages, errors


# ---------------------------------------------------------------------------
# doctor
# ---------------------------------------------------------------------------
def doctor(cfg, packages, errors, shim_state=None):
    """Return a list of (level, text). level: ok/warn/error."""
    out = []
    for err in errors:
        out.append(("error", err))
    root = cfg.root
    if not os.path.isdir(root):
        out.append(("error", "hub root missing: %s" % root))
    if not os.path.isfile(os.path.join(cfg.path)):
        out.append(("warn", "config file missing, using defaults: %s" % cfg.path))
    site = cfg.site
    if not os.path.isdir(os.path.join(site, ".git")):
        out.append(("warn", "site clone missing: %s (run: checkhub site clone)" % site))
    elif not os.path.isfile(os.path.join(site, "tools", "root2json.py")):
        out.append(("error", "site clone has no tools/root2json.py: %s" % site))
    else:
        shared = os.path.join(site, "assets", "shared.js")
        try:
            with open(shared, "r", encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except IOError:
            text = ""
        if "DATE_MAP" in text:
            out.append(("ok", "site patch: manifest dates + ?load active"))
        else:
            out.append(("warn", "site patch missing (python3 patches/apply_site_patches.py %s)" % site))

    try:
        from . import exporter as exporter_mod
        lines, issues = exporter_mod.verify_public(cfg)
        for item in issues:
            out.append(("error", "public: %s" % item))
        if not issues and lines:
            out.append(("ok", "public: %d dataset(s) verified" % len(lines)))
    except Exception as exc:                         # pragma: no cover
        out.append(("warn", "public verify failed: %s" % exc))

    from . import util
    py = cfg.python
    out.append(("ok" if util.which(py) else "error", "python: %s" % (util.which(py) or py)))
    out.append(("ok" if util.which("git") else "warn", "git: %s" % (util.which("git") or "not found")))

    for pkg in packages:
        if not os.path.isfile(pkg.readme):
            out.append(("warn", "%s: README.md gone" % pkg.name))
        for kind in ("submit", "check"):
            exe = pkg.exe_for(kind)
            if not exe:
                continue
            if not os.path.isfile(exe):
                out.append(("error", "%s: %s entry missing: %s" % (pkg.name, kind, exe)))
            elif not os.access(exe, os.X_OK):
                out.append(("warn", "%s: %s not executable: %s" % (pkg.name, kind, exe)))
        if not os.path.isdir(pkg.result):
            out.append(("error", "%s: result dir missing: %s" % (pkg.name, pkg.result)))
        elif not os.path.isdir(pkg.hist_dir):
            out.append(("warn", "%s: hist dir missing: %s" % (pkg.name, pkg.hist_dir)))
        if not os.path.isfile(pkg.params_file):
            out.append(("warn", "%s: Parameter.txt missing: %s" % (pkg.name, pkg.params_file)))
        if not pkg.pages:
            out.append(("warn", "%s: marker declares no page" % pkg.name))
        else:
            pages = [p["page"] for p in pkg.pages]
            if sorted(pages) != list(range(1, len(pages) + 1)):
                out.append(("warn", "%s: page numbers are %s" % (pkg.name, pages)))
        st = (shim_state or {}).get(pkg.name) or {}
        if st.get("installed"):
            exe = st.get("exe")
            if exe and os.path.isfile(exe):
                cur = util.sha256(exe)
                if st.get("shim_sha") and cur != st["shim_sha"]:
                    out.append(("warn", "%s: shim changed since install (upgrade? reinstall)" % pkg.name))
                else:
                    out.append(("ok", "%s: shim installed (%s)" % (pkg.name, exe)))
            else:
                out.append(("warn", "%s: shim recorded but %s missing" % (pkg.name, exe)))
        else:
            out.append(("ok", "%s: no shim installed" % pkg.name))
    return out
