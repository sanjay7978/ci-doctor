"""Command-line entry point."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Annotated

import typer
from rich import print
from rich.console import Console
from rich.table import Table

from . import agent, classifier, github_client, log_parser, sandbox
from .config import settings
from .llm import LLMError, get_llm

_plain = Console(markup=False, highlight=False)

app = typer.Typer(help="CI Doctor: fix failing GitHub Actions checks.")


def _print_diagnosis(raw_log: str) -> None:
    text = log_parser.extract_error_context(raw_log)
    ftype = classifier.classify(text)
    print(f"[bold]Type:[/bold] {ftype.value}  [bold]Attempt fix:[/bold] {classifier.should_attempt(ftype)}")
    print("[bold]Signature:[/bold]", end=" ")
    _plain.print(log_parser.error_signature(text))
    _plain.print(text)  # raw log text: brackets like [error] must not be parsed as markup


@app.command()
def diagnose_file(log_path: Path) -> None:
    """Trim + classify a saved log file (works offline, good for testing)."""
    _print_diagnosis(log_path.read_text(errors="ignore"))


@app.command()
def runs(repo: str, limit: int = 10) -> None:
    """List recent failed workflow runs of a repo."""
    try:
        found = github_client.list_failed_runs(repo, limit=limit)
    except github_client.GitHubError as e:
        print(f"[red]{e}[/red]")
        raise typer.Exit(1)
    table = Table("run id", "workflow", "branch", "sha", "created")
    for r in found:
        table.add_row(str(r["id"]), r["name"], r["head_branch"], r["head_sha"][:7], r["created_at"])
    Console().print(table)


@app.command()
def diagnose(
    repo: str,
    run_id: Annotated[int, typer.Option("--run-id")],
    save: Annotated[Path | None, typer.Option("--save", help="save the raw log here")] = None,
) -> None:
    """Fetch a failed run from GitHub and diagnose it."""
    try:
        job = github_client.get_failed_job(repo, run_id)
    except github_client.GitHubError as e:
        print(f"[red]{e}[/red]")
        raise typer.Exit(1)
    if save:
        save.write_text(job.log)
    print(f"[bold]Repo:[/bold] {job.repo}  [bold]Run:[/bold] {job.run_id}  "
          f"[bold]Job:[/bold] {job.job_name}  [bold]Failed step:[/bold] {job.failed_step or '-'}")
    _print_diagnosis(job.log)


@app.command()
def fix(
    repo: str,
    run_id: Annotated[int, typer.Option("--run-id")],
    provider: Annotated[str | None, typer.Option(help="ollama | gemini | groq")] = None,
    model: Annotated[str | None, typer.Option()] = None,
    max_attempts: Annotated[int, typer.Option()] = settings.max_attempts,
    force: Annotated[bool, typer.Option(help="repair even if the reproduction differs")] = False,
) -> None:
    """Diagnose -> reproduce in Docker -> repair loop. Prints the patch (no PR yet)."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s",
                        datefmt="%H:%M:%S")
    started = time.monotonic()
    try:
        job = github_client.get_failed_job(repo, run_id)
        text = log_parser.extract_error_context(job.log)
        ftype = classifier.classify(text)
        expected = log_parser.error_signature(text)
        print(f"[bold]{job.repo}[/bold] run {job.run_id} / {job.job_name} / "
              f"{job.failed_step or '-'} @ {job.head_sha[:7]}")
        print(f"[bold]Type:[/bold] {ftype.value}  [bold]Signature:[/bold] ", end="")
        _plain.print(expected or "-")
        if not classifier.should_attempt(ftype):
            print(f"[yellow]Not attempting a fix for '{ftype.value}' failures.[/yellow]")
            raise typer.Exit(0)

        command = log_parser.failing_command(job.log)
        if not command:
            print("[red]The failed step is a `uses:` action; can't reproduce it yet.[/red]")
            raise typer.Exit(1)
        sandbox.check_docker()
        path = sandbox.prepare(job.repo, job.head_sha)
        installs = log_parser.install_commands(job.log)
        if command in installs:  # the install itself failed: verify a fix with the tests
            command = "python -m pytest -q"
        install_cmd = " && ".join(installs) or None
        pyver = log_parser.python_version(job.log)
        print(f"[bold]Sandbox:[/bold] python {pyver}, install: {install_cmd or '(default)'}")
        print(f"[bold]Command:[/bold] {command}")

        image, run = sandbox.reproduce(path, command, install_cmd, pyver)
        got = log_parser.error_signature(log_parser.extract_error_context(run.output))
        print(f"[bold]Reproduced:[/bold] {run.phase} exit={run.exit_code} in {run.seconds:.1f}s, "
              f"signature: ", end="")
        _plain.print(got or "-")
        if run.exit_code == 0:
            print("[yellow]The step passes in the sandbox: can't reproduce, stopping.[/yellow]")
            raise typer.Exit(1)
        if not log_parser.signatures_match(expected, got) and not force:
            print("[yellow]Different error in the sandbox than in CI: stopping "
                  "(use --force to repair anyway).[/yellow]")
            sandbox.cleanup_image(image)
            raise typer.Exit(1)

        baseline = sandbox.suite_baseline(path, image)
        print("[bold]Baseline:[/bold] " + (
            "unknown (whole suite must pass)" if baseline is None
            else f"{len(baseline)} test(s) already failing before the patch"))
        result = agent.repair(
            path, image, text, command, llm=get_llm(provider, model),
            failure_type=ftype.value, install_cmd=install_cmd, python_version=pyver,
            max_attempts=max_attempts, baseline=baseline)
        sandbox.cleanup_image(result.image)
    except (github_client.GitHubError, sandbox.SandboxError, LLMError) as e:
        print(f"[red]{e}[/red]")
        raise typer.Exit(1)

    table = Table("#", "outcome", "prompt chars", "tokens in/out", "llm s", "test s")
    for a in result.history:
        table.add_row(str(a.number), a.outcome, str(a.prompt_chars),
                      f"{a.prompt_tokens}/{a.completion_tokens}", f"{a.llm_seconds:.1f}",
                      f"{a.test_seconds:.1f}")
    Console().print(table)
    total = time.monotonic() - started
    if result.fixed:
        print(f"[green bold]Fixed[/green bold] in {result.attempts} attempt(s), {total:.0f}s, "
              f"model {result.model}. Patched checkout: {path}")
        _plain.print(f"EXPLANATION: {result.explanation}\n\n{result.diff}")
    else:
        for a in result.history:
            _plain.print(f"--- attempt {a.number} ({a.outcome}): {a.explanation}\n{a.diff}"
                         f"{a.feedback[:1500]}\n")
        print(f"[red bold]Not fixed[/red bold] after {result.attempts} attempt(s), {total:.0f}s "
              f"({result.cheat_rejections} tampering rejection(s)).")
        raise typer.Exit(2)


@app.command()
def bench(dataset: str = "long-code-arena") -> None:
    """Run the agent on a benchmark. (TODO: Week 4)"""
    raise typer.Exit("Not implemented yet")


if __name__ == "__main__":
    app()
