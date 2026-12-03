#!/usr/bin/env python3
"""Reference XinM Store client: catalog, verify, install, list, update, remove.

This is the host-side reference implementation. The Plasma GUI will call the
same catalog/package primitives; it must never execute package scripts.
"""

import argparse
import base64
import json
import os
import shlex
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

CATALOG_URL = "https://raw.githubusercontent.com/114514gph/XinM-Packages/main/catalog.json"
HERE = Path(__file__).resolve().parent
DEFAULT_PUBKEY = HERE / "keys" / "public.pem"
DEFAULT_PREFIX = Path(os.path.expanduser("~/.local/share/xinm"))


def die(msg):
    print("xinm-store: " + msg, file=sys.stderr)
    sys.exit(1)


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def load_json_source(src):
    if str(src).startswith(("http://", "https://")):
        req = urllib.request.Request(src, headers={"User-Agent": "xinm-store"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())
    return json.loads(Path(src).read_text(encoding="utf-8"))


def verify(pkg, pubkey):
    from cryptography.hazmat.primitives import serialization
    from cryptography.exceptions import InvalidSignature
    try:
        z = zipfile.ZipFile(pkg)
    except Exception as e:
        die("not a zip: %s" % e)
    for n in z.namelist():
        if n.startswith("/") or ".." in Path(n).parts:
            die("unsafe archive path: %s" % n)
    for n in ("manifest.json", "install.json", "signature.ed25519"):
        if n not in z.namelist():
            die("missing %s" % n)
    m = json.loads(z.read("manifest.json"))
    sig = base64.b64decode(z.read("signature.ed25519").strip(), validate=True)
    pub = serialization.load_pem_public_key(Path(pubkey).read_bytes())
    try:
        pub.verify(sig, canonical(m))
    except InvalidSignature:
        die("signature invalid")
    listed = set()
    for f in m["files"]:
        rel = f["path"]
        if rel.startswith("/") or ".." in Path(rel).parts or rel in listed:
            die("bad manifest path: %s" % rel)
        listed.add(rel)
        arc = "payload/" + rel
        if arc not in z.namelist():
            die("missing payload: %s" % arc)
        data = z.read(arc)
        if len(data) != f["size"]:
            die("size mismatch: %s" % rel)
        import hashlib
        if hashlib.sha256(data).hexdigest() != f["sha256"]:
            die("sha256 mismatch: %s" % rel)
    extra = {n[8:] for n in z.namelist() if n.startswith("payload/") and not n.endswith("/")} - listed
    if extra:
        die("unlisted payload: %s" % sorted(extra)[0])
    return z, m, json.loads(z.read("install.json"))


def download(url, dest):
    print("download:", url)
    req = urllib.request.Request(url, headers={"User-Agent": "xinm-store"})
    with urllib.request.urlopen(req, timeout=120) as r, open(dest, "wb") as f:
        shutil.copyfileobj(r, f)


def desktop_escape(value):
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("`", "\\`") + '"'


def write_desktop(prefix, manifest, install, dest):
    desk = install.get("desktop") or {}
    if not desk:
        return
    name = desk.get("name") or manifest["name"]
    entry = manifest.get("entry") or desk.get("exec") or ""
    apps = prefix / "applications"
    apps.mkdir(parents=True, exist_ok=True)
    path = apps / (manifest["id"] + ".desktop")
    lines = [
        "[Desktop Entry]",
        "Type=Application",
        "Name=" + name,
        "Exec=" + desktop_escape(str(dest / entry)) if entry else "Exec=" + desktop_escape(str(dest)),
        "Terminal=false",
    ]
    if desk.get("categories"):
        lines.append("Categories=" + ";".join(desk["categories"]) + ";")
    if desk.get("icon"):
        lines.append("Icon=" + str(dest / desk["icon"]))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("desktop:", path)


def install_package(pkg, prefix, pubkey, version=None):
    z, m, install = verify(pkg, pubkey)
    app_id = m["id"]
    ver = version or m["version"]
    base = prefix / "apps" / app_id
    base.mkdir(parents=True, exist_ok=True)
    dest = base / ver
    if dest.exists():
        shutil.rmtree(dest)
    tmp = Path(tempfile.mkdtemp(prefix=".stage-", dir=base))
    try:
        for f in m["files"]:
            out = tmp / f["path"]
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(z.read("payload/" + f["path"]))
            os.chmod(out, f.get("mode", 0o644))
        (tmp / ".package.json").write_text(json.dumps(m, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, dest)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
    link = base / "current"
    new_link = base / (".current-" + ver)
    if new_link.exists() or new_link.is_symlink():
        new_link.unlink()
    os.symlink(ver, new_link)
    os.replace(new_link, link)
    state = prefix / "installed"
    state.mkdir(parents=True, exist_ok=True)
    (state / (app_id + ".json")).write_text(json.dumps({
        "id": app_id, "version": ver, "path": str(dest), "manifest": m,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_desktop(prefix, m, install, dest)
    print("installed:", app_id, ver, "->", dest)
    return m


def find_app(catalog, app_id, version):
    for app in catalog.get("apps", []):
        if app["id"] == app_id:
            if version:
                for r in app.get("releases", []):
                    if r["version"] == version:
                        return app, r
                die("version not found: %s" % version)
            latest = app.get("latest")
            for r in app.get("releases", []):
                if r["version"] == latest:
                    return app, r
            die("no release for %s" % app_id)
    die("app not found: %s" % app_id)


def cmd_catalog(args):
    cat = load_json_source(args.catalog)
    for app in cat.get("apps", []):
        print("%-32s %-10s %s" % (app["id"], app.get("latest", ""), app.get("name", "")))
    print("total:", len(cat.get("apps", [])))


def cmd_install(args):
    if args.package:
        pkg = args.package
        version = args.version
    else:
        cat = load_json_source(args.catalog)
        app, rel = find_app(cat, args.id, args.version)
        assets = [a for a in rel.get("assets", []) if a.get("arch") == args.arch]
        if not assets:
            die("no asset for arch: %s" % args.arch)
        with tempfile.NamedTemporaryFile(suffix=".xmpkg", delete=False) as f:
            pkg = f.name
        download(assets[0]["url"], pkg)
        version = rel["version"]
    install_package(pkg, Path(os.path.expanduser(args.prefix)), args.public_key, version)
    if not args.keep_package and not args.package:
        os.unlink(pkg)


def cmd_verify(args):
    z, m, _ = verify(args.package, args.public_key)
    print("verified:", m["id"], m["version"], "files:", len(m["files"]))


def cmd_list(args):
    prefix = Path(os.path.expanduser(args.prefix))
    state = prefix / "installed"
    if not state.is_dir():
        print("no installed apps")
        return
    for f in sorted(state.glob("*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        print("%-32s %-10s %s" % (d["id"], d["version"], d["path"]))


def cmd_remove(args):
    prefix = Path(os.path.expanduser(args.prefix))
    state = prefix / "installed" / (args.id + ".json")
    if not state.exists():
        die("not installed: %s" % args.id)
    d = json.loads(state.read_text(encoding="utf-8"))
    base = prefix / "apps" / args.id
    current = base / "current"
    if current.is_symlink():
        current.unlink()
    if args.all:
        shutil.rmtree(base, ignore_errors=True)
    else:
        shutil.rmtree(d["path"], ignore_errors=True)
    state.unlink()
    desk = prefix / "applications" / (args.id + ".desktop")
    if desk.exists():
        desk.unlink()
    print("removed:", args.id, "(user data kept)" if not args.all else "")


def cmd_update(args):
    cat = load_json_source(args.catalog)
    prefix = Path(os.path.expanduser(args.prefix))
    state = prefix / "installed"
    if not state.is_dir():
        print("no installed apps")
        return
    for f in sorted(state.glob("*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        app, rel = find_app(cat, d["id"], None)
        if rel["version"] == d["version"]:
            print("up-to-date:", d["id"], d["version"])
            continue
        assets = [a for a in rel.get("assets", []) if a.get("arch") == args.arch]
        if not assets:
            print("skip (arch):", d["id"])
            continue
        with tempfile.NamedTemporaryFile(suffix=".xmpkg", delete=False) as tmp:
            pkg = tmp.name
        download(assets[0]["url"], pkg)
        install_package(pkg, prefix, args.public_key, rel["version"])
        os.unlink(pkg)


def main():
    ap = argparse.ArgumentParser(prog="xinm-store")
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("catalog")
    c.add_argument("--catalog", default=CATALOG_URL)
    c.set_defaults(func=cmd_catalog)

    i = sub.add_parser("install")
    i.add_argument("id", nargs="?")
    i.add_argument("--package")
    i.add_argument("--version")
    i.add_argument("--arch", default="x86_64")
    i.add_argument("--catalog", default=CATALOG_URL)
    i.add_argument("--prefix", default=str(DEFAULT_PREFIX))
    i.add_argument("--public-key", default=str(DEFAULT_PUBKEY))
    i.add_argument("--keep-package", action="store_true")
    i.set_defaults(func=cmd_install)

    v = sub.add_parser("verify")
    v.add_argument("package")
    v.add_argument("--public-key", default=str(DEFAULT_PUBKEY))
    v.set_defaults(func=cmd_verify)

    l = sub.add_parser("list")
    l.add_argument("--prefix", default=str(DEFAULT_PREFIX))
    l.set_defaults(func=cmd_list)

    r = sub.add_parser("remove")
    r.add_argument("id")
    r.add_argument("--prefix", default=str(DEFAULT_PREFIX))
    r.add_argument("--all", action="store_true")
    r.set_defaults(func=cmd_remove)

    u = sub.add_parser("update")
    u.add_argument("--catalog", default=CATALOG_URL)
    u.add_argument("--prefix", default=str(DEFAULT_PREFIX))
    u.add_argument("--public-key", default=str(DEFAULT_PUBKEY))
    u.add_argument("--arch", default="x86_64")
    u.set_defaults(func=cmd_update)

    args = ap.parse_args()
    if args.cmd == "install" and not args.package and not args.id:
        die("install needs an app id or --package")
    args.func(args)


if __name__ == "__main__":
    main()
