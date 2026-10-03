# Security Policy

## Supported versions

| Version | Supported |
|---|---|
| 0.1.x | :white_check_mark: |
| < 0.1 | :x: |

## How to report a vulnerability

Please **do not open a public issue** for a suspected security problem.

Use GitHub's private vulnerability reporting on the
[orchetto repository](https://github.com/bcd00/orchetto/security) (Security
tab → *Report a vulnerability*). This notifies the maintainer privately, and
you will be credited if you wish once a fix ships.

What helps a lot:

- A minimal pipeline definition and `pipeline.py` that reproduces the issue
- Your `orchetto` version (`orchetto version`), Python version, and OS
- Whether anything is persisted in a run/`.orchetto/` directory afterwards

## Scope notes

- **By design:** orchetto executes user-supplied Python, Bash, notebook, and
  SQL code, locally, with the user's privileges. Arbitrary code execution of
  the workspace's own pipeline code is intended behaviour and not a
  vulnerability in isolation.
- **In scope:** anything that lets pipeline *input* files, fetched through the
  normal `load()`, `--module` definition path, or migration path escape the
  workspace (e.g. path traversal outside the workspace), persisted state
  escaping `.orchetto/`, or unsafe defaults in executors/subprocess handling.
- Multi-user or networked deployments are out of scope for the current
  architecture; orchetto is explicitly a local-first, single-operator tool.
