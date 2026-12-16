"""Command-line entry point."""

from __future__ import annotations

import logging
import re
import shutil
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Annotated

import typer
from rich import print
from rich.console import Console
from rich.table import Table

from . import agent, classifier, github_client, log_parser, reporter, sandbox, store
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


def _setup_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s",
                        datefmt="%H:%M:%S")
    # httpx logs every request URL at INFO; GitHub's log downloads redirect to signed URLs.
    logging.getLogger("httpx").setLevel(logging.WARNING)


class _Run:
    """Collects one `fix` run's facts; `finish` logs it to SQLite and optionally reports it."""

    def __init__(self, repo: str, run_id: int, provider: str | None, db: str, report: bool):
        self.started = time.monotonic()
        self.db, self.report = db, report
        self.fields: dict = {"repo": repo, "run_id": run_id,
                             "provider": provider or settings.llm_provider}
        self.job: github_client.FailedJob | None = None
        self.signature = self.excerpt = ""

    def comment(self, reason: str, attempts: list[agent.Attempt] | None = None) -> None:
        """Post a diagnosis comment (only with --report)."""
        job = self.job
        if not self.report or job is None:
            return
        body = reporter.diagnosis_comment(
            failure_type=self.fields.get("failure_type", ""), signature=self.signature,
            error_excerpt=self.excerpt,
            attempts=[(a.number, a.outcome, a.explanation) for a in attempts or []],
            reason=reason, run_url=job.run_url, model=self.fields.get("model", ""))
        try:
            url = github_client.comment(job.repo, body, sha=job.head_sha,
                                        pull_number=job.pull_number)
            self.fields["comment_url"] = url
            print(f"[bold]Diagnosis posted:[/bold] {url}")
        except github_client.GitHubError as e:
            print(f"[red]Could not post the diagnosis: {e}[/red]")

    def finish(self, outcome: str, notes: str = "") -> None:
        self.fields.update(outcome=outcome, fixed=outcome == "fixed",
                           seconds=round(time.monotonic() - self.started, 1))
        if notes:
            self.fields["notes"] = notes[:500]
        if not self.db:
            return
        try:
            with closing(store.connect(self.db)) as conn:
                store.record_run(conn, **self.fields)
        except (sqlite3.Error, ValueError) as e:  # logging must never hide the real result
            print(f"[yellow]Could not log the run to {self.db}: {e}[/yellow]")


_DIFF_PATH = re.compile(r"^(?:---|\+\+\+) [ab]/(.+?)\s*$", re.MULTILINE)


def _pr_files(repo_path: str, diff: str) -> dict[str, str | None]:
    """Only the files the verified diff touches: sandbox runs can leave other files behind."""
    wanted = set(_DIFF_PATH.findall(diff))
    return {p: text for p, text in github_client.read_changes(repo_path).items() if p in wanted}


def _verification(command: str, baseline: set[str] | None) -> str:
    if command.strip() in sandbox._SUITE_COMMANDS:
        return f"`{command}` (the full test suite) passes in the sandbox."
    suite = ("the whole test suite passes" if baseline is None else
             f"the test suite has no new failures ({len(baseline)} test(s) were already "
             "failing before the patch)")
    return f"`{command}` passes in the sandbox, and {suite}."


@app.command()
def fix(
    repo: str,
    run_id: Annotated[int, typer.Option("--run-id")],
    provider: Annotated[str | None, typer.Option(help="ollama | gemini | groq")] = None,
    model: Annotated[str | None, typer.Option()] = None,
    max_attempts: Annotated[int, typer.Option()] = settings.max_attempts,
    force: Annotated[bool, typer.Option(help="repair even if the reproduction differs")] = False,
    report: Annotated[bool, typer.Option(
        "--report", help="open a PR with the fix, or post a diagnosis comment")] = False,
    db: Annotated[str, typer.Option(help="SQLite run log ('' to disable)")] = settings.db_path,
) -> None:
    """Diagnose -> reproduce in Docker -> repair loop. With --report: open a PR / comment."""
    _setup_logging()
    log = _Run(repo, run_id, provider, db, report)
    try:
        _fix(log, github_client.get_failed_job(repo, run_id), provider, model, max_attempts,
             force)
    except typer.Exit:
        raise
    except (github_client.GitHubError, sandbox.SandboxError, LLMError) as e:
        print(f"[red]{e}[/red]")
        log.finish("error", notes=str(e))
        raise typer.Exit(1)


MIN_FREE_GB = 5  # bench stops below this much free disk


def _fix(log: _Run, job: github_client.FailedJob, provider: str | None, model: str | None,
         max_attempts: int, force: bool, install_cmd: str | None = None,
         python_version: str | None = None, trim: bool = True,
         feedback: bool = True, pin_date: str = "") -> None:
    """The whole pipeline for one failed job; `install_cmd`/`python_version` override the log.

    `pin_date` (benchmark only) installs packages as they were on that date.
    """
    log.job = job
    text = log_parser.extract_error_context(job.log)
    ftype = classifier.classify(text)
    expected = log_parser.error_signature(text)
    log.signature, log.excerpt = expected, text
    log.fields.update(sha=job.head_sha, run_url=job.run_url, failure_type=ftype.value)
    print(f"[bold]{job.repo}[/bold] run {job.run_id} / {job.job_name} / "
          f"{job.failed_step or '-'} @ {job.head_sha[:7]}")
    print(f"[bold]Type:[/bold] {ftype.value}  [bold]Signature:[/bold] ", end="")
    _plain.print(expected or "-")
    if job.branch.startswith(github_client.BRANCH_PREFIX):
        print("[yellow]This run is on a CI Doctor branch: not fixing my own fix.[/yellow]")
        log.finish("skipped", notes="ci-doctor branch")
        raise typer.Exit(0)
    if not classifier.should_attempt(ftype):
        print(f"[yellow]Not attempting a fix for '{ftype.value}' failures.[/yellow]")
        log.finish("skipped")
        raise typer.Exit(0)

    command = log_parser.failing_command(job.log)
    if not command:
        print("[red]The failed step is a `uses:` action; can't reproduce it yet.[/red]")
        log.comment("Not attempted: the failing step is a `uses:` action, which CI Doctor "
                    "can't reproduce yet.")
        log.finish("not_reproduced", notes="uses: step")
        raise typer.Exit(1)
    sandbox.check_docker()
    path = sandbox.prepare(job.repo, job.head_sha)
    installs = log_parser.install_commands(job.log)
    if command in installs:  # the install itself failed: verify a fix with the tests
        command = "python -m pytest -q"
    install_cmd = install_cmd or " && ".join(installs) or None
    if pin_date:
        from .bench import pin_to_date
        install_cmd = pin_to_date(install_cmd or sandbox.default_install_command(path), pin_date)
    pyver = python_version or log_parser.python_version(job.log)
    install_cmd = sandbox.with_system_tools(path, command, install_cmd)
    print(f"[bold]Sandbox:[/bold] python {pyver}, install: {install_cmd or '(default)'}")
    print(f"[bold]Command:[/bold] {command}")

    image, run = sandbox.reproduce(path, command, install_cmd, pyver)
    got = log_parser.error_signature(log_parser.extract_error_context(run.output))
    print(f"[bold]Reproduced:[/bold] {run.phase} exit={run.exit_code} in {run.seconds:.1f}s, "
          f"signature: ", end="")
    _plain.print(got or "-")
    if run.exit_code == 0:
        print("[yellow]The step passes in the sandbox: can't reproduce, stopping.[/yellow]")
        sandbox.cleanup_image(image)
        log.comment("Not attempted: the failing step passes in a clean sandbox, so this "
                    "looks flaky or environment-specific. Try re-running the job.")
        log.finish("not_reproduced", notes="passes in sandbox")
        raise typer.Exit(1)
    # A formatter check often leaves no error line in CI; the same lint command failing is enough.
    same_lint = not expected and ftype is classifier.FailureType.LINT and run.phase == "test"
    if same_lint:
        print("[dim]No CI signature; the same lint command fails in the sandbox.[/dim]")
    if not (same_lint or log_parser.signatures_match(expected, got)) and not force:
        print("[yellow]Different error in the sandbox than in CI: stopping "
              "(use --force to repair anyway).[/yellow]")
        sandbox.cleanup_image(image)
        log.comment("Not attempted: the sandbox shows a different error than CI did.")
        log.finish("not_reproduced", notes=f"sandbox signature: {got}")
        raise typer.Exit(1)
    log.fields["reproduced"] = True

    baseline = sandbox.suite_baseline(path, image)
    print("[bold]Baseline:[/bold] " + (
        "unknown (whole suite must pass)" if baseline is None
        else "skipped (no pytest in this job's environment)"
        if isinstance(baseline, sandbox.NoSuite)
        else f"{len(baseline)} test(s) already failing before the patch"))
    try:
        result = agent.repair(
            path, image, text if trim else job.log, command, llm=get_llm(provider, model),
            failure_type=ftype.value, install_cmd=install_cmd, python_version=pyver,
            max_attempts=max_attempts, baseline=baseline, feedback=feedback)
    finally:
        sandbox.cleanup_image(image)
    sandbox.cleanup_image(result.image)
    log.fields.update(attempts=result.attempts, cheat_rejections=result.cheat_rejections,
                      model=result.model, prompt_tokens=result.prompt_tokens,
                      completion_tokens=result.completion_tokens)

    table = Table("#", "outcome", "prompt chars", "tokens in/out", "llm s", "test s")
    for a in result.history:
        table.add_row(str(a.number), a.outcome, str(a.prompt_chars),
                      f"{a.prompt_tokens}/{a.completion_tokens}", f"{a.llm_seconds:.1f}",
                      f"{a.test_seconds:.1f}")
    Console().print(table)
    total = time.monotonic() - log.started
    if not result.fixed:
        for a in result.history:
            _plain.print(f"--- attempt {a.number} ({a.outcome}): {a.explanation}\n{a.diff}"
                         f"{a.feedback[:1500]}\n")
        print(f"[red bold]Not fixed[/red bold] after {result.attempts} attempt(s), {total:.0f}s "
              f"({result.cheat_rejections} tampering rejection(s)).")
        log.comment(f"No verified fix after {result.attempts} attempt(s).", result.history)
        log.finish("not_fixed")
        raise typer.Exit(2)

    print(f"[green bold]Fixed[/green bold] in {result.attempts} attempt(s), {total:.0f}s, "
          f"model {result.model}. Patched checkout: {path}")
    _plain.print(f"EXPLANATION: {result.explanation}\n\n{result.diff}")
    if log.report:
        title = reporter.pr_title(ftype.value, result.explanation)
        body = reporter.pr_body(
            explanation=result.explanation, failure_type=ftype.value, attempts=result.attempts,
            model=result.model, run_url=job.run_url, command=command,
            verification=_verification(command, baseline), diff=result.diff,
            prompt_tokens=result.prompt_tokens, completion_tokens=result.completion_tokens,
            cheat_rejections=result.cheat_rejections)
        try:
            url = github_client.open_fix_pr(
                job.repo, job.branch, job.head_sha, _pr_files(path, result.diff), title,
                body, modes=github_client.file_modes(path, result.diff), branch=f"{github_client.BRANCH_PREFIX}fix-{job.run_id}")
        except github_client.GitHubError as e:
            print(f"[red]Fixed, but could not open the PR: {e}[/red]")
            log.finish("fixed", notes=f"PR failed: {e}")
            raise typer.Exit(1)
        log.fields["pr_url"] = url
        print(f"[green bold]Pull request:[/green bold] {url}")
    log.finish("fixed", notes="autofix (formatter's own fix, no LLM)" if result.autofix else "")


@app.command()
def stats(db: Annotated[str, typer.Option(help="SQLite run log")] = settings.db_path) -> None:
    """Print fix rate, cheat rate, attempts, time and tokens from the run log."""
    if not Path(db).exists():
        print(f"[yellow]No run log at {db} yet: run `ci-doctor fix` first.[/yellow]")
        raise typer.Exit(1)
    with closing(store.connect(db)) as conn:
        s = store.summary(conn)
    print(f"[bold]Runs:[/bold] {s['runs']}  [bold]attempted:[/bold] {s['attempted']}  "
          f"[bold]fixed:[/bold] {s['fixed']} ({s['fix_rate']:.0%})  "
          f"[bold]cheat rate:[/bold] {s['cheat_rate']:.0%}")
    print(f"[bold]Avg attempts (fixed):[/bold] {s['avg_attempts_fixed']}  "
          f"[bold]median time:[/bold] {s['median_seconds']}s  "
          f"[bold]tokens in/out:[/bold] {s['prompt_tokens']}/{s['completion_tokens']}")
    table = Table("failure type", "attempted", "fixed")
    for ftype, row in sorted(s["by_type"].items()):
        table.add_row(ftype, str(row["runs"]), str(row["fixed"]))
    Console().print(table)
    print("[bold]Outcomes:[/bold] " + ", ".join(f"{k} {v}" for k, v in s["by_outcome"].items()))


@app.command()
def bench(
    provider: Annotated[str | None, typer.Option(help="ollama | gemini | groq")] = None,
    model: Annotated[str | None, typer.Option()] = None,
    max_attempts: Annotated[int, typer.Option()] = settings.max_attempts,
    ids: Annotated[str, typer.Option(help="only these case ids, e.g. 4,21,105")] = "",
    limit: Annotated[int, typer.Option(help="stop after N in-scope cases (0 = all)")] = 0,
    db: Annotated[str, typer.Option(help="SQLite results log")] = "bench.db",
    dry_run: Annotated[bool, typer.Option(help="only show which cases are in scope")] = False,
    no_trim: Annotated[bool, typer.Option(
        "--no-trim", help="ablation: give the LLM the raw log, not the trimmed error")] = False,
    no_feedback: Annotated[bool, typer.Option(
        "--no-feedback", help="ablation: don't feed the new error back after a failed try")]
    = False,
) -> None:
    """Run CI Doctor on Long Code Arena "CI builds repair" (Python), verified locally."""
    from . import bench as lca

    _setup_logging()
    if not lca.DATA.exists():
        print(f"Downloading the dataset to {lca.DATA} (~1.5 MB)...")
        lca.download()
    cases = lca.load()
    wanted = {int(x) for x in ids.split(",") if x.strip()}
    if wanted:
        cases = [c for c in cases if c.id in wanted]
    table = Table("id", "repo", "difficulty", "scope")
    for c in cases:
        table.add_row(str(c.id), c.repo, str(c.difficulty), lca.scope(c) or "in scope")
    Console().print(table)
    in_scope = [c for c in cases if not lca.scope(c)]
    print(f"[bold]{len(in_scope)} of {len(cases)} case(s) in scope.[/bold]")
    if dry_run:
        return
    if limit:
        in_scope = in_scope[:limit]
    sandbox.check_docker()
    sandbox.IMAGE_VARIANT = ""  # full image: old packages may need to compile
    llm_provider = provider or settings.llm_provider
    if not wanted and not limit:  # full run: out-of-scope cases count in the totals too
        with closing(store.connect(db)) as conn:
            for c in cases:
                if reason := lca.scope(c):
                    store.record_run(conn, repo=c.repo, sha=c.sha_fail, run_id=c.id,
                                     provider=llm_provider, outcome="skipped",
                                     notes=f"lca out of scope: {reason}")
    for n, c in enumerate(in_scope, 1):
        free_gb = shutil.disk_usage(".").free / 1e9
        if free_gb < MIN_FREE_GB:  # a full disk wedges Docker Desktop; stop cleanly instead
            print(f"[red]Only {free_gb:.1f} GB free (need {MIN_FREE_GB}): stopping before case "
                  f"{c.id}. Free space (e.g. `docker system prune`) and rerun with --ids.[/red]")
            break
        print(f"\n[bold]=== case {c.id} ({n}/{len(in_scope)}): {c.repo} "
              f"@ {c.sha_fail[:7]} ===[/bold]")
        install_cmd, pyver = lca.workflow_setup(c)
        log = _Run(c.repo, c.id, provider, db, report=False)
        try:
            _fix(log, lca.to_job(c), provider, model, max_attempts, force=False,
                 install_cmd=install_cmd, python_version=pyver, trim=not no_trim,
                 feedback=not no_feedback, pin_date=c.commit_date)
        except typer.Exit:
            pass  # the outcome is already logged
        except (github_client.GitHubError, sandbox.SandboxError, LLMError) as e:
            print(f"[red]{e}[/red]")
            log.finish("error", notes=str(e))
        finally:
            owner, name = c.repo.split("/", 1)
            shutil.rmtree(Path("workdir") / f"{owner}_{name}_{c.sha_fail[:7]}",
                          ignore_errors=True)
    print()
    stats(db)


if __name__ == "__main__":
    app()
