<p align="center">
    <img width="248" height="248" alt="capsule-logo" src="https://github.com/user-attachments/assets/199a40a0-5cbe-42e7-a5db-39dd205ee387" />
</p>


# Capsule

A CLI to manage [devcontainer](https://containers.dev) templates from one place. Add a template once, run it in any project with a single command.
<p align="center">
    <img width="840" alt="capsule_demo(1)" src="https://github.com/user-attachments/assets/d23ae0a3-2dc6-4cb0-b0b6-d511f437c849" />
</p>

```sh
cd ~/projects/myapp
capsule run python    # start the stored "python" template, open a shell inside
```

Need project-specific tweaks? Fork the template into the project in one step:

```sh
capsule init python   # copy "python" into ./.devcontainer/
capsule run           # no name: uses the local .devcontainer/
```

## Contents

- [Installation](#installation)
- [Quick start](#quick-start)
- [How `capsule run` works](#how-capsule-run-works)
- [Configuration](#configuration)
  - [Shell](#shell)
  - [User ID mapping](#user-id-mapping)
- [Command reference](#command-reference)
  - [Global options](#global-options)
- [Troubleshooting](#troubleshooting)

## Installation

### Pre-built binary (recommended)

Linux and macOS (auto-detects OS and architecture, installs to `~/.local/bin`):

```sh
curl -fsSL https://raw.githubusercontent.com/rachartier/capsule/main/install.sh | bash
```

Or download manually from the [releases page](https://github.com/rachartier/capsule/releases).

Then install the devcontainer CLI:

```sh
npm install -g @devcontainers/cli
```

### From source

```sh
uv tool install --editable /path/to/capsule
npm install -g @devcontainers/cli
```

Requires Python 3.13+, [uv](https://github.com/astral-sh/uv), and the [devcontainer CLI](https://github.com/devcontainers/cli).

## Quick start

Pull all shipped templates (`c`, `cpp`, `node`, `python`, `python-qt`, `rust`):

```sh
capsule add gh:rachartier/capsule/templates
```

Then run one from any project directory (in this example a python project):

```sh
capsule run python
```

### Adding individual templates

Point at a single template directory (local, shorthand, or full URL):

```sh
capsule add gh:rachartier/capsule/templates/python
capsule add https://github.com/rachartier/capsule/tree/main/templates/rust
capsule add templates/python                              # local path
capsule add ~/projects/myapp/.devcontainer --name myapp  # local, custom name
```

For generic git remotes use `--subpath` and `--ref`:

```sh
capsule add git@mygitlab.com:team/devcontainers.git --subpath python --ref stable
```

Authentication uses your existing git setup (SSH keys, credential helpers, netrc). No token configuration needed.

## How `capsule run` works

A template name always selects the stored template, used directly with no copy step, even when `.devcontainer/` exists. Without a name, `.devcontainer/devcontainer.json` in the current directory is used; if there is none, capsule asks you to pick a template.

```sh
capsule run python                   # use stored template
capsule run                          # use local .devcontainer/
capsule run --recreate               # destroy and recreate the container so devcontainer.json edits (devices, mounts, runArgs...) apply
capsule run --rebuild                # same, and rebuild the image from its Dockerfile without the build cache
```

Under the hood Capsule calls `devcontainer up` to start the container and run its lifecycle hooks, then `devcontainer exec` to drop you into an interactive shell. Mounts and env from `config.toml` are passed through as flags. Subsequent runs reuse the existing container.

## Configuration

Capsule reads `~/.config/capsule/config.toml` (or `$XDG_CONFIG_HOME/capsule/config.toml`). Generate the file with defaults:

```sh
capsule config init
```

The file is optional; all settings have defaults.

`$VAR` references in `[env]` values and mount source paths are expanded from the host shell at runtime. `~` in source paths is also expanded.

Templates are stored in `~/.config/capsule/templates/`. Logs go to `~/.config/capsule/capsule.log`.

```toml
# capsule configuration
# https://github.com/rachartier/capsule

[volumes]
# mounts = ["~/my-dir:/home/user/my-dir"]

[env]
# MY_VAR = "value"

[run]
# shell = "/bin/bash"  # global shell override; per-template: set customizations.capsule.shell in devcontainer.json
quiet = false
# uid = 1000  # passed as UID env var; defaults to host uid
# gid = 1000  # passed as GID env var; defaults to host gid
```

### `[volumes]`

Bind mounts applied to every container, for personal config files and data alike.

```toml
[volumes]
mounts = [
    "~/.bashrc:/root/.bashrc",
    "~/.gitconfig:/root/.gitconfig",
    "/data:/data",
]
```

Format: `"host_path:container_path"`. For dotfiles, the container path must match the container user's home directory. Microsoft devcontainer images use `/home/vscode`; root-based images use `/root`. Mounts are passed to `devcontainer up` as bind mounts.

The old `[dotfiles]` section is deprecated: its mounts are still added to `[volumes]`, with a warning.

Default: `[]`

Mounts from `config.toml` are always writable: `devcontainer up --mount` accepts no options, so capsule rejects entries such as `"~/.ssh:/root/.ssh:ro"`. Declare read-only mounts in the template's `devcontainer.json` instead:

```json
"mounts": ["source=${localEnv:HOME}/.ssh,target=/root/.ssh,type=bind,readonly"]
```

A mount from `config.toml` is skipped when the template's `devcontainer.json` already mounts the same source or target path. Paths are compared as literal strings, so `${localEnv:HOME}/.ssh` does not match `/home/me/.ssh`.

### `[env]`

Environment variables injected into every container. Accepts any key-value pairs.

```toml
[env]
TERM = "xterm-256color"
DISPLAY = "$DISPLAY"
```

Values are shell-expanded at runtime, so `"$DISPLAY"` forwards whatever the launching shell carries. A `$VAR` that is still undefined after expansion logs a warning.

TOML booleans are passed as lowercase `true` and `false`.

Default: none

### `[run]`

```toml
[run]
# shell = "/bin/bash"
quiet = false
```

| Key | Type | Default | Description |
| --- | --- | --- | --- |
| `shell` | string | none | Shell launched inside the container by `capsule run`. See [Shell](#shell) for the full resolution order. |
| `quiet` | bool | `false` | Suppress `devcontainer up` output while starting. A spinner is shown instead. If the command fails, the captured output is printed so the error is always visible. |
| `uid` | integer | host UID | Passed as `UID` env var. Defaults to `os.getuid()`. |
| `gid` | integer | host GID | Passed as `GID` env var. Defaults to `os.getgid()`. |

### Shell

`capsule run` picks the shell from the first of these that is set:

1. `--shell` on the command line
2. `shell` in the `[run]` section of `config.toml`
3. `customizations.capsule.shell` in the template's `devcontainer.json`
4. `/bin/sh`

To choose a shell for one template, set it in that template's `devcontainer.json`:

```json
"customizations": {
    "capsule": {
        "shell": "/bin/zsh"
    }
}
```

### User ID mapping

Capsule passes `UID` and `GID` as `--remote-env` to every container, defaulting to the host user's IDs so bind-mounted files have correct ownership.

**Global override** (applies to all runs):

```toml
[run]
uid = 1000
gid = 1000
```

**Per-template override** (stored in the template's `capsule.toml`):

```sh
capsule meta python --uid 1000 --gid 1000   # set
capsule meta python                          # view
capsule meta python --uid -1 --gid -1        # unset; reverts to global / host
```

Per-template values take precedence over `config.toml`. The image's `postCreateCommand` is responsible for consuming these vars.

## Command reference

### Global options

| Option | What it does |
| --- | --- |
| `--version`, `-v` | Print the version and exit. |
| `--install-completion` | Install shell completion for the current shell. |
| `--show-completion` | Print the completion script for the current shell, to copy it or customize the installation. |

### Template management

| Command | What it does |
| --- | --- |
| `capsule list` | List stored templates with description and last modified date. |
| `capsule add <source> [--name <n>] [--ref <ref>] [--subpath <dir>]` | Store a template from a local directory, `gh:owner/repo[/subpath]`, or any git URL. `--ref` overrides branch/tag, `--subpath` selects a subdirectory. |
| `capsule view <template>` | Pretty-print a template's `devcontainer.json`. |
| `capsule edit <template>` | Open a template's `devcontainer.json` in `$EDITOR`. |
| `capsule meta <template> [--description <d>] [--author <a>] [--uid <n>] [--gid <n>]` | View or set metadata (description, author, uid, gid) for a template. Pass `-1` to `--uid`/`--gid` to unset a per-template override. |
| `capsule search <keyword>` | Case-insensitive search across all templates' `devcontainer.json`. |
| `capsule update <path> [--name <n>]` | Replace the `devcontainer.json` in a stored template from a folder. |
| `capsule rename <old> <new>` | Rename a stored template. |
| `capsule delete <template> [--force]` | Delete a stored template. |
| `capsule export <template> [--output <dir>]` | Export a template as a `.zip` archive. |
| `capsule pull <template>` | Re-fetch a template from its recorded git source and replace it in the store. |

A template name cannot be empty, be `.` or `..`, or contain a path separator (`/` or `\`).

### Running containers

| Command | What it does |
| --- | --- |
| `capsule init <template> [--output <dir>] [--force]` | Copy a template into the current project as `.devcontainer/`. |
| `capsule run [<template>] [--shell <sh>] [--rebuild] [--recreate] [--dry-run]` | Start the devcontainer and open a shell. `--dry-run` prints the commands without executing. |
| `capsule exec [--quiet] [--rebuild] [--recreate] [<template>] -- <command...>` | Run a one-shot command in the devcontainer. Uses local `.devcontainer/` if present, otherwise the first positional is the template name. Put `--` before the command so its flags are not read as capsule's. |
| `capsule ps` | List all capsule devcontainers (running and stopped). |
| `capsule stop [<workspace>] [--force]` | Stop the devcontainer for the current directory or given workspace path. `--force` removes the container. |

### Configuration and diagnostics

| Command | What it does |
| --- | --- |
| `capsule config` | Show resolved config from `config.toml`. |
| `capsule config init [--force]` | Generate a default `config.toml` in the capsule config directory. |
| `capsule doctor` | Check that the environment is healthy: devcontainer CLI, container runtime, all stored templates, and `config.toml` validity. |

### Template metadata

Annotate stored templates with a description and author:

```sh
capsule meta python --description "Python 3.12 with uv" --author "Alice"
capsule meta python       # view current metadata
capsule list              # description column shown in the listing
```

Metadata is stored in `capsule.toml` inside the template directory alongside git provenance.

### Dry-run mode

Preview the `devcontainer` commands that `capsule run` would execute without starting anything:

```sh
capsule run python --dry-run
```

## Troubleshooting

### X11 graphics on WSL2

Add the X11 socket mount and set `DISPLAY` in `~/.config/capsule/config.toml`.

**WSLg** (Windows 11, built-in X server, `DISPLAY` is always `:0`):

```toml
[volumes]
mounts = ["/tmp/.X11-unix:/tmp/.X11-unix"]

[env]
DISPLAY = ":0"
WAYLAND_DISPLAY = "wayland-0"
XDG_RUNTIME_DIR = "/mnt/wslg/runtime-dir"
```

**Legacy WSL2** (VcXsrv, X410, `DISPLAY` is a dynamic Windows host IP):

```toml
[volumes]
mounts = ["/tmp/.X11-unix:/tmp/.X11-unix"]

[env]
DISPLAY = "$DISPLAY"
```
