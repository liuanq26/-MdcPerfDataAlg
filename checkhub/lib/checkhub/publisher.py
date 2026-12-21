# -*- coding: utf-8 -*-
"""Publish the public/ tree to the site clone (git Pages) or an intranet target."""
from __future__ import print_function

import os
import shutil

from . import util


def _profile(cfg, name=None):
    pub = cfg.get("publish") or {}
    name = name or pub.get("default_profile") or "test"
    profiles = pub.get("profiles") or {}
    if name not in profiles:
        raise SystemExit("unknown publish profile: %s (have: %s)"
                         % (name, ", ".join(sorted(profiles))))
    return name, profiles[name]


def _copy_tree(src, dst):
    if not os.path.isdir(src):
        return 0
    util.mkdirs(dst)
    n = 0
    for root, dirs, files in os.walk(src):
        rel = os.path.relpath(root, src)
        target = os.path.join(dst, rel) if rel != "." else dst
        util.mkdirs(target)
        for fn in files:
            shutil.copy2(os.path.join(root, fn), os.path.join(target, fn))
            n += 1
    return n


def publish_dir(cfg, dry_run=False):
    """Copy public/data* into the site clone; returns list of copied dirs."""
    public = cfg.public
    site = cfg.site
    if not os.path.isdir(site):
        raise SystemExit("site clone missing: %s" % site)
    copied = []
    for name in sorted(os.listdir(public)):
        src = os.path.join(public, name)
        if not os.path.isdir(src) or not name.startswith("data"):
            continue
        dst = os.path.join(site, name)
        print("  dir: %s -> %s" % (src, dst))
        if dry_run:
            copied.append((name, 0))
            continue
        if os.path.isdir(dst):
            shutil.rmtree(dst)
        copied.append((name, _copy_tree(src, dst)))
    index = os.path.join(public, "index.json")
    if os.path.isfile(index):
        print("  dir: %s -> %s" % (index, os.path.join(site, "data", "index.json")))
        if not dry_run:
            util.mkdirs(os.path.join(site, "data"))
            shutil.copy2(index, os.path.join(site, "data", "index.json"))
    rundates = os.path.join(public, "rundates.json")
    if os.path.isfile(rundates):
        print("  dir: %s -> %s" % (rundates, os.path.join(site, "rundates.json")))
        if not dry_run:
            shutil.copy2(rundates, os.path.join(site, "rundates.json"))
    return copied


def _data_dirs(cfg):
    site = cfg.site
    if not os.path.isdir(site):
        return []
    out = [d for d in sorted(os.listdir(site))
           if d.startswith("data") and os.path.isdir(os.path.join(site, d))]
    if os.path.isfile(os.path.join(site, "rundates.json")):
        out.append("rundates.json")
    return out


def deploy_key(cfg):
    return os.path.join(cfg.state, "gitkey", "checkhub_deploy")


def git_env(cfg):
    env = dict(os.environ)
    key = deploy_key(cfg)
    if os.path.isfile(key):
        env["GIT_SSH_COMMAND"] = ("ssh -i %s -o IdentitiesOnly=yes "
                                  "-o StrictHostKeyChecking=accept-new" % key)
    return env


def ssh_url(url):
    if url.startswith("https://github.com/"):
        return "git@github.com:" + url[len("https://github.com/"):]
    return url


def git_status(cfg):
    dirs = _data_dirs(cfg)
    if not dirs:
        return ""
    rc, out = util.run(["git", "-C", cfg.site, "status", "--porcelain", "--"] + dirs,
                       quiet=True, timeout=60)
    return out


def publish_git(cfg, profile, dry_run=False, push=False, message=None):
    subdir = (profile.get("git") or {}).get("subdir") or "data"
    dirs = _data_dirs(cfg) or [subdir]
    status = git_status(cfg)
    changes = [ln for ln in status.splitlines() if ln.strip()]
    msg = message or "checkhub(%s): data %s" % (profile.get("data_class", "test"),
                                               util.now().strftime("%Y%m%d-%H%M%S"))
    result = {"committed": False, "pushed": False}
    if not changes:
        print("  git: no changes under %s" % ", ".join(dirs))
        if push:
            result["pushed"] = _push(cfg, profile, dry_run=dry_run)
        return result
    print("  git: %d path(s) changed under %s" % (len(changes), ", ".join(dirs)))
    for ln in changes[:20]:
        print("     %s" % ln)
    if dry_run:
        print("  [dry-run] git add -A %s && git commit -m %r" % (" ".join(dirs), msg))
        if push:
            print("  [dry-run] git push")
        result["committed"] = True
        result["pushed"] = bool(push)
        return result
    util.run(["git", "-C", cfg.site, "add", "-A", "--"] + dirs, timeout=120)
    util.run(["git", "-C", cfg.site, "commit", "-m", msg], timeout=120)
    result["committed"] = True
    if push:
        result["pushed"] = _push(cfg, profile, dry_run=dry_run)
    else:
        print("  git: committed locally (use --push to publish)")
    return result


def _push(cfg, profile, dry_run=False):
    repo = (profile.get("git") or {}).get("repo") or ""
    branch = (profile.get("git") or {}).get("branch") or "main"
    if dry_run:
        print("  [dry-run] git push %s %s" % (ssh_url(repo) or "origin", branch))
        return True
    env = git_env(cfg)
    argv = ["git", "-C", cfg.site, "push"]
    if repo:
        argv += [ssh_url(repo), branch]
    else:
        argv += ["origin", branch]
    rc, out = util.run(argv, env=env, timeout=600)
    if rc == 0:
        print("  git: pushed %s" % branch)
    else:
        print("  git: push failed (rc=%d)" % rc)
        print("       add %s to the repo Deploy keys (Allow write)" % deploy_key(cfg))
    return rc == 0


def publish(cfg, profile_name=None, dry_run=False, push=False):
    name, profile = _profile(cfg, profile_name)
    print("publish profile: %s (data_class=%s)" % (name, profile.get("data_class")))
    order = profile.get("order") or ["dir"]
    result = {"profile": name, "copied": [], "git": {"committed": False, "pushed": False}}
    for step in order:
        if step == "dir":
            result["copied"] = publish_dir(cfg, dry_run=dry_run)
        elif step == "git":
            result["git"] = publish_git(cfg, profile, dry_run=dry_run, push=push)
        elif step == "rsync":
            dest = (profile.get("rsync") or {}).get("dest")
            if not dest:
                print("  rsync: no dest configured, skipped")
                continue
            argv = ["rsync", "-a", "--delete", cfg.public + "/", dest]
            print("  rsync: %s -> %s" % (cfg.public, dest))
            util.run(argv, dry_run=dry_run, timeout=3600)
        elif step == "http":
            print("  http: not implemented yet, skipped")
        else:
            print("  unknown publish step %r, skipped" % step)
    util.write_json(os.path.join(cfg.state, "publish.json"),
                    dict(result, at=util.iso(), dry_run=dry_run))
    return result
