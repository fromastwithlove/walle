"""Prepare a release in the current clone, for release.yml, which pushes it, tests it and creates the GitHub release.

  python3 .github/release.py bump patch|minor|major
      bump the last vX.Y.Z tag, write the version into pyproject.toml and src/walle/__init__.py and commit it, without
      a tag; the first release takes pyproject.toml's version as it is, and a version commit an earlier run left
      untagged is released as it is
  python3 .github/release.py tag VERSION NOTES_FILE
      tag HEAD, which has to say VERSION, once its tests passed
  python3 .github/release.py notes TAG NOTES_FILE
      only the notes, for a tag a failed run left without its GitHub release
  python3 .github/release.py last
      the last vX.Y.Z tag, if there is one
  python3 .github/release.py before VERSION
      the last one before VERSION, if there is one

The notes: $RELEASE_NOTES, the commit subjects since the release before, then $RELEASE_BENCH, the table of scripts/bench.
bump prints the version, tag and notes the tag."""

import os
import re
import subprocess
import sys
from pathlib import Path

RELEASE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
FILES = {"pyproject.toml": re.compile(r'^(version = ")([^"]+)(")', re.M),
         "src/walle/__init__.py": re.compile(r'^(__version__ = ")([^"]+)(")', re.M)}


def git(*args):
    r = subprocess.run(["git", *args], capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"git {' '.join(args)}: {(r.stderr or r.stdout).strip()}")
    return r.stdout.strip()


def versions():
    found = {}
    for name, pattern in FILES.items():
        m = pattern.search(Path(name).read_text())
        if not m:
            sys.exit(f"no version in {name}")
        found[name] = m.group(2)
    return found


def bumped(tag, part):
    major, minor, patch = (int(n) for n in RELEASE.match(tag).groups())
    return {"major": f"{major + 1}.0.0", "minor": f"{major}.{minor + 1}.0", "patch": f"{major}.{minor}.{patch + 1}"}[part]


def releases():
    return sorted((t for t in git("tag", "--list", "v*").split() if RELEASE.match(t)),
                  key=lambda t: tuple(int(n) for n in RELEASE.match(t).groups()))


def notes(last, tag, head="HEAD"):
    lines = [os.environ.get("RELEASE_NOTES", "").strip()]
    if last:
        subjects = git("log", "--format=%s", f"{last}..{head}").splitlines()
        lines.append("\n".join(f"- {s.removeprefix('[AI] ')}" for s in subjects if not s.startswith("Release ")))
        bench = os.environ.get("RELEASE_BENCH", "").strip()
        lines.append(bench and f"### Speed\n\n{bench}")
        repo = os.environ.get("GITHUB_REPOSITORY")
        if repo:
            lines.append(f"All changes: https://github.com/{repo}/compare/{last}...{tag}")
    else:
        lines.append("The first release.")
    return "\n\n".join(line for line in lines if line) + "\n"


def notes_only(tag, notes_file):
    if tag not in releases():
        sys.exit(f"{tag} isn't a release tag")
    Path(notes_file).write_text(notes(before(tag[1:]), tag, head=tag))
    print(tag)


def number(version):
    m = RELEASE.match(f"v{version}")
    return tuple(int(n) for n in m.groups()) if m else None


def before(version):
    return next((t for t in reversed(releases()) if number(t[1:]) < number(version)), None)


def bump(part):
    found = versions()
    last = (releases() or [None])[-1]
    if not last:
        if len(set(found.values())) != 1:
            sys.exit(f"the versions disagree: {found}")
        return print(found["pyproject.toml"])
    wrong = {name: v for name, v in found.items() if v != last[1:]}
    if not wrong:
        version = bumped(last, part)
        for name, pattern in FILES.items():
            path = Path(name)
            path.write_text(pattern.sub(rf"\g<1>{version}\g<3>", path.read_text(), count=1))
        git("commit", "--quiet", "-m", f"Release {version}", *FILES)
        return print(version)
    version = found["pyproject.toml"]
    # An earlier run's version commit whose tests failed: release it with the fixes since, rather than skip a version.
    left = (len(set(found.values())) == 1 and number(version) and number(version) > number(last[1:])
            and f"Release {version}" in git("log", "--format=%s", f"{last}..HEAD").splitlines())
    if not left:
        sys.exit(f"the last release is {last}, but {', '.join(f'{n} says {v}' for n, v in wrong.items())}")
    print(version)


def tag(version, notes_file):
    found = versions()
    if set(found.values()) != {version}:
        sys.exit(f"HEAD isn't {version}: {', '.join(f'{n} says {v}' for n, v in found.items())}")
    name = f"v{version}"
    Path(notes_file).write_text(notes((releases() or [None])[-1], name))
    git("tag", "-a", name, "-m", f"walle {version}")
    print(name)


def main():
    args = sys.argv[1:]
    if args[:1] == ["bump"] and len(args) == 2 and args[1] in ("patch", "minor", "major"):
        return bump(args[1])
    if args[:1] == ["tag"] and len(args) == 3:
        return tag(*args[1:])
    if args[:1] == ["notes"] and len(args) == 3:
        return notes_only(*args[1:])
    if args == ["last"]:
        return print((releases() or [""])[-1])
    if args[:1] == ["before"] and len(args) == 2 and number(args[1]):
        return print(before(args[1]) or "")
    sys.exit(__doc__)


if __name__ == "__main__":
    main()
