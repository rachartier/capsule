import contextlib
import logging
import shutil
from collections.abc import Generator, Iterator
from pathlib import Path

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


@pytest.fixture(autouse=True)
def reset_agent_mode() -> Iterator[None]:
    yield
    console_module.set_agent_mode(False)


@pytest.fixture
def store_dir(tmp_path: Path) -> Path:
    return tmp_path / "templates"


@pytest.fixture
def store(store_dir: Path, monkeypatch: pytest.MonkeyPatch) -> TemplateStore:
    isolated = TemplateStore(store_dir)
    monkeypatch.setattr(context, "store", isolated)
    return isolated


def _add_template(
    store: TemplateStore, root: Path, name: str, description: str = ""
) -> str:
    src = root / f"src-{name}"
    src.mkdir()
    raw = '{\n  "name": "' + name + '",\n  "image": "x"\n}\n'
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


@pytest.mark.parametrize(
    ("args", "env"),
    [(["--agent", "list"], None), (["list"], {"CAPSULE_AGENT": "1"})],
)
def test_list_prints_tsv(
    args: list[str], env: dict[str, str] | None, store: TemplateStore, tmp_path: Path
) -> None:
    _add_template(store, tmp_path, "alpha", "first")
    _add_template(store, tmp_path, "beta", "second")

    result = _invoke(*args, env=env)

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

    lines = _invoke("--agent", "list").output.splitlines()

    assert len(lines) == 2
    assert lines[1].split("\t")[:2] == ["alpha", "one two three"]


def test_list_empty_prints_only_the_message(store: TemplateStore) -> None:
    result = _invoke("--agent", "list")

    assert result.output.startswith("No templates found")
    assert "\t" not in result.output


def test_error_has_no_glyph_and_hint_follows_unindented(store: TemplateStore) -> None:
    result = _invoke("--agent", "view", "unknown")

    first, hint = result.output.splitlines()
    assert result.exit_code == 1
    assert first.startswith("error: ")
    assert hint == "Run `capsule list` to see available templates."


def test_success_has_no_glyph(store: TemplateStore, tmp_path: Path) -> None:
    _add_template(store, tmp_path, "alpha")

    result = _invoke("--agent", "rename", "alpha", "beta")

    assert result.output == "Renamed 'alpha' to 'beta'.\n"


def test_view_prints_the_stored_file(store: TemplateStore, tmp_path: Path) -> None:
    raw = _add_template(store, tmp_path, "alpha", "described")

    result = _invoke("--agent", "view", "alpha")

    assert result.exit_code == 0
    assert result.output.rstrip() == raw.rstrip()


def test_exec_hides_the_output_of_a_successful_up(
    local_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _add_local_devcontainer(local_project)
    execs: list[list[str]] = []
    monkeypatch.setattr(
        run_module.subprocess,
        "Popen",
        lambda *_, **__: FakePopen(["up-line-1", "up-line-2"], 0),
    )
    monkeypatch.setattr(run_module.os, "execvp", lambda _, argv: execs.append(argv))

    result = _invoke("--agent", "exec", "echo", "hi")

    assert result.exit_code == 0
    assert result.output == ""
    assert execs[0][-2:] == ["echo", "hi"]


def test_exec_failed_up_prints_the_last_30_lines_then_the_error(
    local_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _add_local_devcontainer(local_project)
    lines = [f"line {n}" for n in range(1, 101)]
    monkeypatch.setattr(
        run_module.subprocess, "Popen", lambda *_, **__: FakePopen(lines, 7)
    )

    result = _invoke("--agent", "exec", "echo", "hi")

    assert result.exit_code == 7
    assert result.output.splitlines() == [*lines[70:], "error: devcontainer up failed."]


def test_doctor_prints_only_ok_when_healthy(
    store: TemplateStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _add_template(store, tmp_path, "alpha")
    monkeypatch.setattr(shutil, "which", lambda cmd: f"/usr/bin/{cmd}")
    monkeypatch.setattr(doctor_module, "CONFIG_FILE", tmp_path / "config.toml")

    result = _invoke("--agent", "doctor")

    assert result.exit_code == 0
    assert result.output == "ok\n"


def test_doctor_prints_only_failing_lines(
    store: TemplateStore,
    store_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _add_template(store, tmp_path, "good")
    _add_template(store, tmp_path, "bad")
    (store_dir / "bad" / "devcontainer.json").write_text("{nope", encoding="utf-8")
    monkeypatch.setattr(shutil, "which", lambda cmd: f"/usr/bin/{cmd}")
    monkeypatch.setattr(doctor_module, "CONFIG_FILE", tmp_path / "config.toml")

    result = _invoke("--agent", "doctor")

    assert result.exit_code == 1
    assert result.output.startswith("error: Template 'bad':")
    assert len(result.output.splitlines()) == 1


def test_run_without_a_template_lists_them_and_does_not_prompt(
    local_project: Path,
    store: TemplateStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _add_template(store, tmp_path, "alpha")
    _add_template(store, tmp_path, "beta")
    monkeypatch.setattr(console_module, "pick", pytest.fail)

    result = _invoke("--agent", "run")

    assert result.exit_code == 1
    assert result.output.splitlines() == [
        "error: No template given.",
        "Templates: alpha, beta",
    ]


def test_run_takes_the_only_template(
    local_project: Path, store: TemplateStore, tmp_path: Path
) -> None:
    _add_template(store, tmp_path, "alpha")

    result = _invoke("--agent", "run", "--dry-run")

    assert result.exit_code == 0
    assert result.output.startswith("Would run: ")


def test_delete_without_force_keeps_the_template(
    store: TemplateStore, store_dir: Path, tmp_path: Path
) -> None:
    _add_template(store, tmp_path, "alpha")

    result = _invoke("--agent", "delete", "alpha")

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

    result = _invoke("--agent", "delete", "alpha", "--force")

    assert result.exit_code == 0
    assert not (store_dir / "alpha").exists()


def test_mode_does_not_leak_between_invocations(
    store: TemplateStore, tmp_path: Path
) -> None:
    _add_template(store, tmp_path, "alpha")

    agent = _invoke("--agent", "list").output
    normal = _invoke("list").output

    assert "|" not in agent
    assert "|" in normal
    assert "1 item" in normal


def test_error_without_the_flag_keeps_its_glyph(store: TemplateStore) -> None:
    result = _invoke("view", "unknown")

    assert result.output.startswith("! ")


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


def test_agent_error_is_not_logged_to_stderr_but_is_in_the_log_file(
    store: TemplateStore, log_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_module.setup_logging()

    result = _invoke("--agent", "view", "unknown")

    assert result.output.count("Template 'unknown' not found") == 1
    assert capsys.readouterr().err == ""
    assert "[ERROR] Template 'unknown' not found" in log_file.read_text()


def test_error_without_agent_mode_is_logged_to_stderr(
    store: TemplateStore, log_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_module.setup_logging()
    _invoke("--agent", "view", "unknown")
    capsys.readouterr()

    _invoke("view", "unknown")

    assert "[ERROR] Template 'unknown' not found" in capsys.readouterr().err


def test_agent_stderr_keeps_warnings_and_drops_errors_but_the_file_has_both(
    log_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_module.setup_logging()
    config_module.set_stderr_errors(False)
    log = logging.getLogger("capsule.test")

    log.warning("careful")
    log.error("broken")

    err = capsys.readouterr().err
    assert "[WARNING] careful" in err
    assert "broken" not in err
    assert "[WARNING] careful" in log_file.read_text()
    assert "[ERROR] broken" in log_file.read_text()


def test_stderr_errors_come_back_when_re_enabled(
    log_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_module.setup_logging()
    config_module.set_stderr_errors(False)
    config_module.set_stderr_errors(True)

    logging.getLogger("capsule.test").error("broken")

    assert "[ERROR] broken" in capsys.readouterr().err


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
@pytest.mark.parametrize(("flags", "interactive"), [(["--agent"], False), ([], True)])
def test_add_from_git_passes_interactive_only_outside_agent_mode(
    flags: list[str],
    interactive: bool,
    store: TemplateStore,
    fetched: list[bool],
) -> None:
    result = _invoke(*flags, "add", "gh:owner/repo")

    assert result.exit_code == 0
    assert fetched == [interactive]


@pytest.mark.usefixtures("fake_materialize")
@pytest.mark.parametrize(("flags", "interactive"), [(["--agent"], False), ([], True)])
def test_pull_passes_interactive_only_outside_agent_mode(
    flags: list[str],
    interactive: bool,
    store: TemplateStore,
    tmp_path: Path,
    fetched: list[bool],
) -> None:
    _add_template(store, tmp_path, "alpha")
    source = GitSource(url="https://example.com/y.git", ref=None, subpath=None)
    store.save_provenance("alpha", source)

    result = _invoke(*flags, "pull", "alpha")

    assert result.exit_code == 0
    assert fetched == [interactive]
