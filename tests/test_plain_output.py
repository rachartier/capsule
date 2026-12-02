import contextlib
import logging
import os
import shutil
import subprocess
import sys
from collections.abc import Generator
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner, Result

import capsule.app as app_module
import capsule.cli.add as add_module
import capsule.cli.doctor as doctor_module
import capsule.cli.run as run_module
import capsule.config as config_module
import capsule.console as console_module
from capsule.cli import context
from capsule.sources import GitSource
from capsule.templates import TemplateStore


class FakePopen:
    """Stands in for subprocess.Popen: emits fixed lines and exits with a status."""

    def __init__(self, lines: list[str], returncode: int) -> None:
        self.stdout = iter(f"{line}\n" for line in lines)
        self.returncode = returncode

    def __enter__(self) -> "FakePopen":
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def wait(self) -> int:
        return self.returncode


@pytest.fixture
def store_dir(tmp_path: Path) -> Path:
    return tmp_path / "templates"


@pytest.fixture
def store(store_dir: Path, monkeypatch: pytest.MonkeyPatch) -> TemplateStore:
    isolated = TemplateStore(store_dir)
    monkeypatch.setattr(context, "store", isolated)
    return isolated


def _add_template(
    store: TemplateStore,
    root: Path,
    name: str,
    description: str = "",
    image: str = "x",
) -> str:
    src = root / f"src-{name}"
    src.mkdir()
    raw = '{\n  "name": "' + name + '",\n  "image": "' + image + '"\n}\n'
    (src / "devcontainer.json").write_text(raw, encoding="utf-8")
    store.add(src, name)
    if description:
        store.save_meta(name, description, None)

    return raw


@pytest.fixture
def local_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    monkeypatch.setattr(run_module, "CONFIG_FILE", tmp_path / "config.toml")
    monkeypatch.setattr(run_module.shutil, "which", lambda cmd: f"/usr/bin/{cmd}")
    return project


def _add_local_devcontainer(project: Path) -> None:
    dc = project / ".devcontainer"
    dc.mkdir()
    (dc / "devcontainer.json").write_text("{}", encoding="utf-8")


def _invoke(*args: str, env: dict[str, str] | None = None) -> Result:
    return CliRunner().invoke(app_module.app, list(args), env=env)


def _terminal(isatty: bool) -> SimpleNamespace:
    return SimpleNamespace(isatty=lambda: isatty)


def _stdout_is_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app_module, "sys", SimpleNamespace(stdout=_terminal(True)))


def _stdin_is_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(console_module, "sys", SimpleNamespace(stdin=_terminal(True)))


def test_list_prints_tsv(store: TemplateStore, tmp_path: Path) -> None:
    _add_template(store, tmp_path, "alpha", "first")
    _add_template(store, tmp_path, "beta", "second")

    result = _invoke("list")

    lines = result.output.splitlines()
    assert result.exit_code == 0
    assert lines[0] == "Name\tDescription\tLast Modified"
    assert [line.split("\t")[:2] for line in lines[1:]] == [
        ["alpha", "first"],
        ["beta", "second"],
    ]
    for banned in ("|", "-+-", "items"):
        assert banned not in result.output


def test_list_keeps_a_value_with_tab_and_newline_on_one_line(
    store: TemplateStore, tmp_path: Path
) -> None:
    _add_template(store, tmp_path, "alpha", "one\ttwo\nthree")

    lines = _invoke("list").output.splitlines()

    assert len(lines) == 2
    assert lines[1].split("\t")[:2] == ["alpha", "one two three"]


def test_list_empty_prints_only_the_message(store: TemplateStore) -> None:
    result = _invoke("list")

    assert result.output == "No templates found. Use 'capsule add' to create one.\n"


def test_list_in_a_terminal_keeps_the_rich_table(
    store: TemplateStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _add_template(store, tmp_path, "alpha", "first")
    _stdout_is_terminal(monkeypatch)

    result = _invoke("list")

    assert "|" in result.output
    assert "-+-" in result.output
    assert "1 item" in result.output


def test_a_line_over_200_characters_is_not_wrapped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path.joinpath(*(c * 80 for c in "abc"), "project")
    (project / ".devcontainer").mkdir(parents=True)
    (project / ".devcontainer" / "devcontainer.json").write_text("{}", encoding="utf-8")
    monkeypatch.chdir(project)
    monkeypatch.setattr(run_module, "CONFIG_FILE", tmp_path / "config.toml")
    monkeypatch.setattr(run_module.shutil, "which", lambda cmd: f"/usr/bin/{cmd}")

    result = _invoke("run", "--dry-run")

    lines = result.output.splitlines()
    assert result.exit_code == 0
    assert len(lines) == 2
    assert lines[0].startswith("Would run: ")
    assert len(lines[0]) > 200
    assert str(project) in lines[0]


def test_error_has_no_glyph_and_hint_follows_unindented(store: TemplateStore) -> None:
    result = _invoke("view", "unknown")

    first, hint = result.output.splitlines()
    assert result.exit_code == 1
    assert first.startswith("error: ")
    assert hint == "Run `capsule list` to see available templates."


def test_success_has_no_glyph(store: TemplateStore, tmp_path: Path) -> None:
    _add_template(store, tmp_path, "alpha")

    result = _invoke("rename", "alpha", "beta")

    assert result.output == "Renamed 'alpha' to 'beta'.\n"


def test_error_in_a_terminal_keeps_its_glyph(
    store: TemplateStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stdout_is_terminal(monkeypatch)

    result = _invoke("view", "unknown")

    assert result.output.startswith("! ")


def test_view_prints_the_stored_file_exactly(
    store: TemplateStore, tmp_path: Path
) -> None:
    raw = _add_template(store, tmp_path, "alpha", "described", image="x" * 100)

    result = _invoke("view", "alpha")

    assert result.exit_code == 0
    assert result.output == raw


def test_mode_does_not_leak_between_invocations(
    store: TemplateStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _add_template(store, tmp_path, "alpha")

    plain_first = _invoke("list").output
    with monkeypatch.context() as terminal:
        _stdout_is_terminal(terminal)
        rich = _invoke("list").output
    plain_again = _invoke("list").output

    assert "|" not in plain_first
    assert "|" in rich
    assert plain_again == plain_first


def test_exec_streams_the_output_of_up_as_bare_text(
    local_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _add_local_devcontainer(local_project)
    execs: list[list[str]] = []
    monkeypatch.setattr(
        run_module.subprocess,
        "Popen",
        lambda *_, **__: FakePopen(["\x1b[1mup-line-1\x1b[0m", "up-line-2"], 0),
    )
    monkeypatch.setattr(os, "execvp", lambda _, argv: execs.append(argv))

    result = _invoke("exec", "echo", "hi")

    assert result.exit_code == 0
    assert result.output == "up-line-1\nup-line-2\n"
    assert execs[0][-2:] == ["echo", "hi"]


def test_replace_process_execs_when_stdout_and_stderr_are_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    execs: list[list[str]] = []
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setattr(os, "execvp", lambda _, argv: execs.append(argv))

    context.replace_process("echo", ["echo", "hi"])

    assert execs == [["echo", "hi"]]


def test_exec_quiet_hides_the_output_of_a_successful_up(
    local_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _add_local_devcontainer(local_project)
    monkeypatch.setattr(
        run_module.subprocess, "Popen", lambda *_, **__: FakePopen(["up-line"], 0)
    )
    monkeypatch.setattr(os, "execvp", lambda *_: None)

    result = _invoke("exec", "-q", "echo", "hi")

    assert result.exit_code == 0
    assert result.output == ""


def test_exec_quiet_failed_up_prints_the_last_30_lines_then_the_error(
    local_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _add_local_devcontainer(local_project)
    lines = [f"line {n}" for n in range(1, 101)]
    monkeypatch.setattr(
        run_module.subprocess, "Popen", lambda *_, **__: FakePopen(lines, 7)
    )

    result = _invoke("exec", "-q", "echo", "hi")

    assert result.exit_code == 7
    assert result.output.splitlines() == [*lines[70:], "error: devcontainer up failed."]


def test_doctor_prints_every_line_as_bare_text(
    store: TemplateStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _add_template(store, tmp_path, "alpha")
    monkeypatch.setattr(shutil, "which", lambda cmd: f"/usr/bin/{cmd}")
    monkeypatch.setattr(doctor_module, "CONFIG_FILE", tmp_path / "config.toml")

    result = _invoke("doctor")

    lines = result.output.splitlines()
    assert result.exit_code == 0
    assert lines[0] == "devcontainer CLI found in PATH."
    assert "Template 'alpha': OK" in lines


def test_run_without_a_template_lists_them_and_does_not_prompt(
    local_project: Path,
    store: TemplateStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _add_template(store, tmp_path, "alpha")
    _add_template(store, tmp_path, "beta")
    monkeypatch.setattr(console_module, "pick", pytest.fail)

    result = _invoke("run")

    assert result.exit_code == 1
    assert result.output.splitlines() == [
        "error: No template given.",
        "Templates: alpha, beta",
    ]


def test_run_takes_the_only_template(
    local_project: Path, store: TemplateStore, tmp_path: Path
) -> None:
    _add_template(store, tmp_path, "alpha")

    result = _invoke("run", "--dry-run")

    assert result.exit_code == 0
    assert result.output.startswith("Would run: ")


def test_run_with_stdin_on_a_terminal_asks_which_template(
    local_project: Path,
    store: TemplateStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _add_template(store, tmp_path, "alpha")
    _add_template(store, tmp_path, "beta")
    _stdin_is_terminal(monkeypatch)
    monkeypatch.setattr(console_module, "pick", lambda names: names[1])

    result = _invoke("run", "--dry-run")

    assert result.exit_code == 0
    assert "beta" in result.output


def test_delete_without_force_keeps_the_template(
    store: TemplateStore, store_dir: Path, tmp_path: Path
) -> None:
    _add_template(store, tmp_path, "alpha")

    result = _invoke("delete", "alpha")

    assert result.exit_code == 1
    assert result.output.splitlines() == [
        "error: Confirmation required.",
        "Pass --force to delete.",
    ]
    assert (store_dir / "alpha").exists()


def test_delete_with_force_deletes(
    store: TemplateStore, store_dir: Path, tmp_path: Path
) -> None:
    _add_template(store, tmp_path, "alpha")

    result = _invoke("delete", "alpha", "--force")

    assert result.exit_code == 0
    assert not (store_dir / "alpha").exists()


def test_delete_with_stdin_on_a_terminal_asks_for_confirmation(
    store: TemplateStore,
    store_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _add_template(store, tmp_path, "alpha")
    _stdin_is_terminal(monkeypatch)
    monkeypatch.setattr(console_module, "confirm", lambda _: False)

    result = _invoke("delete", "alpha")

    assert result.output == "Aborted.\n"
    assert (store_dir / "alpha").exists()


def test_the_agent_flag_and_variable_are_gone(store: TemplateStore) -> None:
    flag = _invoke("--agent", "list")
    variable = _invoke("list", env={"CAPSULE_AGENT": "1"})

    assert flag.exit_code == 2
    assert "No such option" in flag.output
    assert variable.exit_code == 0
    assert variable.output.startswith("No templates found")


@pytest.fixture
def log_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[Path]:
    path = tmp_path / "capsule.log"
    monkeypatch.setattr(config_module, "LOG_FILE", path)
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield path
    for handler in set(root.handlers) - set(handlers):
        root.removeHandler(handler)
        handler.close()
    root.setLevel(level)


@pytest.mark.parametrize("terminal", [False, True])
def test_error_is_printed_once_and_logged_to_the_file_only(
    terminal: bool,
    store: TemplateStore,
    log_file: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_module.setup_logging()
    if terminal:
        _stdout_is_terminal(monkeypatch)

    result = _invoke("view", "unknown")

    assert result.output.count("Template 'unknown' not found") == 1
    assert capsys.readouterr().err == ""
    assert "[ERROR] Template 'unknown' not found" in log_file.read_text()


@pytest.mark.parametrize("terminal", [False, True])
def test_stderr_keeps_warnings_and_drops_errors_but_the_file_has_both(
    terminal: bool,
    log_file: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_module.setup_logging()
    if terminal:
        _stdout_is_terminal(monkeypatch)
    _invoke("--version")
    capsys.readouterr()
    log = logging.getLogger("capsule.test")

    log.warning("careful")
    log.error("broken")

    err = capsys.readouterr().err
    assert "[WARNING] careful" in err
    assert "broken" not in err
    assert "[WARNING] careful" in log_file.read_text()
    assert "[ERROR] broken" in log_file.read_text()


@pytest.fixture
def fetched() -> list[bool]:
    return []


@pytest.fixture
def fake_materialize(
    fetched: list[bool], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "fetched"
    root.mkdir()
    (root / "devcontainer.json").write_text('{"image": "x"}', encoding="utf-8")

    @contextlib.contextmanager
    def materialize(_source: object, *, interactive: bool) -> Generator[Path]:
        fetched.append(interactive)
        yield root

    monkeypatch.setattr(add_module, "materialize", materialize)


@pytest.mark.usefixtures("fake_materialize")
@pytest.mark.parametrize("stdin_terminal", [False, True])
def test_add_from_git_is_interactive_only_with_stdin_on_a_terminal(
    stdin_terminal: bool,
    store: TemplateStore,
    fetched: list[bool],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if stdin_terminal:
        _stdin_is_terminal(monkeypatch)

    result = _invoke("add", "gh:owner/repo")

    assert result.exit_code == 0
    assert fetched == [stdin_terminal]


@pytest.mark.usefixtures("fake_materialize")
@pytest.mark.parametrize("stdin_terminal", [False, True])
def test_pull_is_interactive_only_with_stdin_on_a_terminal(
    stdin_terminal: bool,
    store: TemplateStore,
    tmp_path: Path,
    fetched: list[bool],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _add_template(store, tmp_path, "alpha")
    source = GitSource(url="https://example.com/y.git", ref=None, subpath=None)
    store.save_provenance("alpha", source)
    if stdin_terminal:
        _stdin_is_terminal(monkeypatch)

    result = _invoke("pull", "alpha")

    assert result.exit_code == 0
    assert fetched == [stdin_terminal]


_FAKE_DEVCONTAINER = """#!/bin/sh
case "$1" in
up) echo "up line 1"; echo "up line 2" ;;
exec)
    while [ "$1" != "--" ]; do shift; done
    shift
    exec "$@"
    ;;
esac
"""


@pytest.mark.parametrize(
    ("command", "exec_output"),
    [(["exec", "--", "echo", "hi"], ["hi"]), (["run", "-s", "true"], [])],
)
def test_streamed_up_lines_reach_a_pipe_before_the_exec(
    command: list[str], exec_output: list[str], tmp_path: Path
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "devcontainer"
    fake.write_text(_FAKE_DEVCONTAINER, encoding="utf-8")
    fake.chmod(0o755)
    (tmp_path / "xdg" / "capsule").mkdir(parents=True)
    project = tmp_path / "project"
    project.mkdir()
    _add_local_devcontainer(project)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "XDG_CONFIG_HOME": str(tmp_path / "xdg"),
    }

    result = subprocess.run(
        [sys.executable, "-m", "capsule", *command],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.stdout.splitlines() == ["up line 1", "up line 2", *exec_output]


def test_closed_stdin_counts_as_not_interactive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(console_module, "sys", SimpleNamespace(stdin=None))

    assert console_module.interactive() is False


def test_closed_stdout_counts_as_not_a_terminal(
    store: TemplateStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_module, "sys", SimpleNamespace(stdout=None))

    result = _invoke("list")

    assert result.exit_code == 0
