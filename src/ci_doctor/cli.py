"""Command-line entry point."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich import print
from rich.console import Console
from rich.table import Table

from . import classifier, github_client, log_parser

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
def fix(repo: str, run_id: int) -> None:
    """Full pipeline: diagnose -> reproduce -> repair -> PR. (TODO: Week 2-3)"""
    raise typer.Exit("Not implemented yet")


@app.command()
def bench(dataset: str = "long-code-arena") -> None:
    """Run the agent on a benchmark. (TODO: Week 4)"""
    raise typer.Exit("Not implemented yet")


if __name__ == "__main__":
    app()
