import httpx
import pytest

from ci_doctor import github_client as gh


@pytest.fixture(autouse=True)
def _fake_token(monkeypatch):
    monkeypatch.setattr(gh, "_token", lambda: "tok")


def _transport(routes: dict[str, httpx.Response]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer tok"
        return routes.get(request.url.path, httpx.Response(404, json={"message": "Not Found"}))

    return httpx.MockTransport(handler)


def test_list_failed_runs():
    run = {"id": 1, "name": "CI", "head_sha": "abc", "head_branch": "main", "event": "push",
           "created_at": "2026-01-01T00:00:00Z", "html_url": "u", "extra": "dropped"}
    t = _transport({"/repos/o/r/actions/runs": httpx.Response(200, json={"workflow_runs": [run]})})
    runs = gh.list_failed_runs("o/r", limit=5, transport=t)
    assert runs == [{k: v for k, v in run.items() if k != "extra"}]


def test_get_failed_job_picks_job_step_and_log():
    jobs = {"jobs": [
        {"id": 10, "name": "lint", "conclusion": "success", "steps": []},
        {"id": 11, "name": "test", "conclusion": "failure", "steps": [
            {"name": "Set up", "conclusion": "success"},
            {"name": "Run pytest", "conclusion": "failure"},
        ]},
    ]}
    t = _transport({
        "/repos/o/r/actions/runs/7": httpx.Response(200, json={"head_sha": "abc", "head_branch": "dev"}),
        "/repos/o/r/actions/runs/7/jobs": httpx.Response(200, json=jobs),
        "/repos/o/r/actions/jobs/11/logs": httpx.Response(200, text="boom log"),
    })
    job = gh.get_failed_job("o/r", 7, transport=t)
    assert (job.job_id, job.job_name, job.failed_step) == (11, "test", "Run pytest")
    assert (job.head_sha, job.branch, job.log) == ("abc", "dev", "boom log")


def test_no_failed_job():
    t = _transport({
        "/repos/o/r/actions/runs/7": httpx.Response(200, json={}),
        "/repos/o/r/actions/runs/7/jobs": httpx.Response(
            200, json={"jobs": [{"id": 1, "name": "x", "conclusion": "success"}]}),
    })
    with pytest.raises(gh.GitHubError, match="No failed job"):
        gh.get_failed_job("o/r", 7, transport=t)


def test_http_error_message():
    t = _transport({})
    with pytest.raises(gh.GitHubError, match="404.*Not Found"):
        gh.list_failed_runs("o/r", transport=t)


def test_logs_need_token(monkeypatch):
    monkeypatch.setattr(gh, "_token", lambda: "")
    with pytest.raises(gh.GitHubError, match="GITHUB_TOKEN"):
        gh.get_failed_job("o/r", 7)
