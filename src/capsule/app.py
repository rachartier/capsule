"""The capsule CLI: the root command and its command groups."""

import importlib.metadata
from typing import Annotated

import typer

from capsule import console as con
from capsule.cli import add, config, containers, doctor, run, templates
from capsule.config import set_stderr_logging

app = typer.Typer(no_args_is_help=True)
for group in (templates, add, config, containers, doctor, run):
    app.add_typer(group.app)


@app.callback(invoke_without_command=True)
def _app_callback(
    ctx: typer.Context,
    show_version: Annotated[
        bool,
        typer.Option("-v", "--version", is_eager=True, help="Print version and exit."),
    ] = False,
    agent: Annotated[
        bool,
        typer.Option(
            "--agent",
            envvar="CAPSULE_AGENT",
            help="Compact plain output with no prompts, for LLM agents.",
        ),
    ] = False,
) -> None:
    con.set_agent_mode(agent)
    # Agent mode already prints errors on stdout; keep them off stderr.
    set_stderr_logging(not agent)

    if show_version:
        try:
            print(importlib.metadata.version("capsule"))
        except importlib.metadata.PackageNotFoundError:
            print("unknown")
        raise typer.Exit

    if ctx.invoked_subcommand is None:
        print(ctx.get_help())
