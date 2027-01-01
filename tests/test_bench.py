import shutil
import subprocess
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "bench"


@pytest.fixture
def bench(monkeypatch, tmp_path):
    """The script as a module, with short waits and its temporary folders in tmp_path."""
    monkeypatch.setattr("sys.dont_write_bytecode", True)
    loader = SourceFileLoader("bench", str(SCRIPT))
    module = module_from_spec(spec_from_loader("bench", loader))
    loader.exec_module(module)
    module.SETTLE, module.IDLE = 0.5, 1
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    # Not under tmp_path: a socket's path may only have about 100 characters.
    made, real = [], module.tempfile.mkdtemp
    monkeypatch.setattr(module.tempfile, "mkdtemp", lambda **kw: made.append(real(**kw)) or made[-1])
    yield module
    assert not any(Path(folder).exists() for folder in made)


@pytest.mark.parametrize("old, new, expected", [
    (range(100, 110), range(50, 60), "48% faster"),
    (range(50, 60), range(100, 110), "92% slower"),
    (range(100, 200, 10), range(110, 210, 10), "no clear difference"),
    (range(100, 110), [90, 95, 100, 105, 112, 120, 130, 140, 150, 160], "no clear difference"),
    ([100.0] * 10, [100.1] * 10, "no clear difference"),
    ([100] * 9, [50] * 10, "too few runs"),
    (range(100, 110), [], ""),
    ([], range(100, 110), ""),
])
def test_a_gap_counts_when_it_is_wider_than_the_middle_half_of_either_versions_runs(bench, old, new, expected):
    assert bench.difference(old, new, "faster", "slower") == expected


def test_a_list_without_every_session_isnt_timed(bench):
    version = bench.Version.__new__(bench.Version)
    version.run = lambda *args: (0.001, "  ● now  4K  Task 001\n")
    with pytest.raises(bench.Failed, match="1 of 300"):
        version.list(0)


def rows(out):
    """The table's rows by what they time: the two versions' cells and the difference."""
    found = [[cell.strip() for cell in line.strip("|").split("|")] for line in out.splitlines() if line.startswith("|")]
    return {row[0]: row[1:] for row in found if not row[0].startswith("---")}


@pytest.mark.skipif(not shutil.which("tmux"), reason="needs tmux")
def test_it_compares_a_commit_with_the_clone_and_leaves_out_what_one_cant_do(bench, capsys, monkeypatch):
    real = bench.Version.statusline

    def statusline(version, n):
        if version.name == "HEAD":
            raise bench.Failed("no such command")
        return real(version, n)
    monkeypatch.setattr(bench.Version, "statusline", statusline)

    bench.main(["HEAD", "--runs", "1"])

    out, err = capsys.readouterr()
    table = rows(out)
    assert table.pop("") == ["HEAD", "this clone", "Difference"]
    assert len(table) == len(bench.TIMED)
    old, new, difference = table.pop("Claude's status line")
    assert (old, difference) == ("", "") and "ms" in new
    assert err == "bench: Claude's status line, HEAD: no such command\n"
    assert all(all(cells) for cells in table.values())


def test_each_version_goes_first_as_often_as_the_other_while_idle_too(bench, monkeypatch, capsys):
    first = []
    monkeypatch.setattr(bench.Version, "__init__", lambda v, ref, folder: vars(v).update(
        name=folder.name, runs={what: [1] for what in bench.TIMED}, failed={}, env=None))
    monkeypatch.setattr(bench.Version, "close", lambda v: None)
    monkeypatch.setattr(bench, "one_run", lambda versions, n, idle: first.append((versions[0].name, bool(idle))))
    monkeypatch.setattr(bench, "report", lambda *args: None)
    with pytest.raises(SystemExit):  # nothing was timed
        bench.main(["--runs", "20"])
    assert sorted(first[1:]) == sorted([("a", True), ("b", True), ("a", False), ("b", False)] * 5)


def test_a_version_that_breaks_only_loses_its_own_cell(bench):
    version = bench.Version.__new__(bench.Version)
    version.runs, version.failed = {"key": [0.1]}, {}

    def breaks():
        raise OSError("gone")
    version.record("key", breaks)
    version.record("key", lambda: 0.1)
    assert version.runs == {"key": []} and version.failed == {"key": "gone"}


def test_an_unknown_version_is_refused(bench):
    with pytest.raises(SystemExit) as stopped:
        bench.main(["no-such-branch"])
    assert "no-such-branch" in str(stopped.value)


def test_the_help_says_how_to_run_it():
    out = subprocess.run(["python3", str(SCRIPT), "--help"], capture_output=True, text=True)
    assert "python3 scripts/bench" in out.stdout
