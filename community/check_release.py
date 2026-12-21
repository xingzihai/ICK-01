"""Check the source bundle in a Git checkout or extracted source archive (Python 3.11+)."""

import argparse
from collections import Counter
from fnmatch import fnmatchcase
from hashlib import sha256
from pathlib import Path
import re
import subprocess
import sys
import tomllib

ROOT = Path(__file__).resolve().parents[1]
INVENTORY = "community/source-files.txt"
# Only reviewed stills are binary. Do not exempt artwork by extension.
COVERS = {
    "docs/film/cover.jpg": "d94ebb7909d7e38c5405beb2786ffd7788b3428e51896d4c554d4129e9ac6de7",
    "docs/film/cover-en.jpg": "cfd4c6d0f2277f9809efd61772622a0a3d76dd2ff5799b2c354f5db78169d7db",
}
# Unmodified text files from https://github.com/spdx/license-list-data/tree/v3.27.0/text
LICENSES = {
    "CERN-OHL-S-2.0": "d6475a84171f0cf7ff52667dea714df268fc65cea42f0bf328b0b70d4cd0ebab",
    "Apache-2.0": "074e6e32c86a4c0ef8b3ed25b721ca23aca83df277cd88106ef7177c354615ff",
    "CC-BY-4.0": "d557539df68e771cc1eedcc91d13f70fca930e508d11eedcafa4b15db49e3744",
}
REQUIRED = {"AGENTS.md", "REUSE.toml", "LICENSE", "LICENSING.md", "THIRD_PARTY.md", "COMMERCIAL.md",
            "README.md", "README.zh-CN.md", "CLA.md", "CONTRIBUTING.md", "SECURITY.md",
            INVENTORY, "community/check_release.py", "community/smoke.py",
            ".github/workflows/cla.yml", "community/cla.py", "tests/test_cla.py",
            "docs/assets/ick-architecture.svg", "rtl/ick_pipe_array.sv", "results/pipe_summary.json",
            "rtl/ick_spine_array.sv", "results/spine.json", "results/spine_grid.json",
            "CODE_OF_CONDUCT.md", "community/RELEASE.md", "community/film_check.py",
            *COVERS, "docs/film/ICK-01-EN.srt", "docs/film/README.md", "docs/film/ICK-01.en.srt", "docs/film/ICK-01.zh.srt"}
# Deliberately narrow. A match needs review. Never print matched content to a log.
REVIEW = re.compile(
    r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----|(?:github_pat_|gh[pousr]_)[A-Za-z0-9_]{28,}"
    r"|https?://[^/\s:@]+:[^/\s@]+@|/(?:home|Users)/[\w.-]+/|^version https://git-lfs.github.com/spec/",
    re.MULTILINE,
)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def tracked():
    raw = subprocess.check_output(["git", "ls-files", "-z", "--cached"], cwd=ROOT)
    return sorted(raw.decode().rstrip("\0").split("\0"))


def source_paths(refresh=False):
    """Return only reviewed relative paths. Never crawl local build trees."""
    inventory = ROOT / INVENTORY
    require(not (ROOT / "community").is_symlink() and not inventory.is_symlink(), "linked inventory")
    if refresh:
        require((ROOT / ".git").exists(), "--refresh requires a Git checkout")
        names = sorted(set(tracked()) | {INVENTORY})
    else:
        names = inventory.read_text(encoding="utf-8").splitlines()
        if (ROOT / ".git").exists():
            require(names == tracked(), "inventory differs from the Git index. Review staged paths and run --refresh")
    require(names == sorted(set(names)), "duplicate or unsorted inventory")
    required = REQUIRED | {f"LICENSES/{name}.txt" for name in LICENSES}
    require(required <= set(names), f"missing release files: {sorted(required - set(names))}")
    paths = []
    for name in names:
        require(re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", name)
                and all(not part.startswith(".") or part in {".github", ".gitignore", ".gitattributes"}
                        for part in name.split("/"))
                and not name.startswith("build/"), f"unapproved path: {name!r}")
        path = ROOT / name
        require(path.resolve() == path, f"link in release path: {name}")
        if not (refresh and name == INVENTORY):
            require(path.is_file() and path.stat().st_size <= 4 * 1024**2, f"missing or oversized: {name}")
        paths.append(path)
    return paths


def matches(name, pattern):
    # REUSE.toml uses only literal paths and single-component wildcards.
    return name.count("/") == pattern.count("/") and fnmatchcase(name, pattern)


def check_links(path, text, included):
    """Check repository links including local headings and Issue form names."""
    for link in re.findall(r"\]\(([^\s)]+)\)", text):
        target, _, fragment = link.partition("#")
        form = "https://github.com/xingzihai/ICK-01/issues/new?template="
        if target.startswith(form):
            require(ROOT / ".github/ISSUE_TEMPLATE" / target[len(form):] in included,
                    f"missing issue form: {link}")
        if target.startswith(("https://", "http://", "mailto:")):
            continue
        dest = (path.parent / target).resolve() if target else path
        require(dest in included or any(dest in p.parents and dest.is_relative_to(ROOT)
                                        for p in included), f"missing link: {path.name} -> {target}")
        if fragment and dest.suffix == ".md":
            # The docs use unique ATX headings and simple fragment identifiers.
            headings = re.findall(r"^#{1,6} +(.+)$", dest.read_text(encoding="utf-8"), re.MULTILINE)
            anchors = {re.sub(r"[^\w -]", "", h.lower()).strip().replace(" ", "-") for h in headings}
            require(fragment in anchors, f"missing heading: {path.name} -> {link}")


def check(refresh=False):
    paths = source_paths(refresh)
    names = [path.relative_to(ROOT).as_posix() for path in paths]
    listing = "".join(name + "\n" for name in names)
    metadata = tomllib.loads((ROOT / "REUSE.toml").read_text(encoding="utf-8"))
    require(metadata["version"] == 1, "unsupported REUSE.toml version")
    rules = metadata["annotations"]
    for rule in rules:
        require(rule["SPDX-FileCopyrightText"] and rule["SPDX-License-Identifier"] in LICENSES,
                "invalid license assignment")
        for pattern in rule["path"]:
            require(any(matches(n, pattern) for n in names), f"stale license pattern: {pattern}")
    totals = Counter()
    included = set(paths)
    for path, name in zip(paths, names, strict=True):
        if name.startswith("LICENSES/"):
            require(name == f"LICENSES/{path.stem}.txt" and path.stem in LICENSES and
                    sha256(path.read_bytes()).hexdigest() == LICENSES[path.stem], f"license text drift: {name}")
            continue
        if name in COVERS:
            require(sha256(path.read_bytes()).hexdigest() == COVERS[name],
                    f"unreviewed cover: {name}")
        else:
            text = listing if refresh and name == INVENTORY else path.read_text(encoding="utf-8")
            require("\x00" not in text and not REVIEW.search(text), f"review content before packaging: {name}")
            if path.suffix == ".md":
                check_links(path, text, included)
        if name in {"LICENSE", "REUSE.toml"}:
            continue
        licenses = [rule["SPDX-License-Identifier"] for rule in rules
                    if any(matches(name, pat) for pat in rule["path"])]
        require(len(licenses) == 1, f"expected one license for {name}, found {licenses}")
        if path.suffix in {".sv", ".svh", ".tcl", ".sdc"}:
            require(licenses[0] == "CERN-OHL-S-2.0", f"review hardware terms: {name}")
        totals[licenses[0]] += 1
    if refresh:
        (ROOT / INVENTORY).write_text(listing, encoding="utf-8")
    print(f"Checked {len(paths)} files including license texts and notices. Assignments: {dict(totals)}")
    return paths


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true", help="update the inventory from the Git index")
    try:
        check(parser.parse_args().refresh)
    except (ValueError, OSError, subprocess.CalledProcessError, KeyError) as exc:
        sys.exit(f"Source check failed: {exc}")
