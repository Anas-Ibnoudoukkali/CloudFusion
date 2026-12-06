import io
import json
from unittest.mock import Mock
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.services.jenkins import (
    BUILD_JOB, MAX_BODY, RUN_PARAMETER, Build, Execution, JenkinsClient, JenkinsError, NoRedirect,
)


def response(data=None, *, location=None, body=None):
    result = io.BytesIO(body if body is not None else json.dumps(data).encode())
    result.headers = {"Location": location} if location else {}
    result.status = 201 if location else 200
    return result


def error(status):
    return HTTPError("http://localhost/ignored", status, "private-token", {}, io.BytesIO(b"private-token"))


@pytest.fixture
def client():
    opener = Mock()
    return JenkinsClient("https://jenkins.example/ci/", "svc", "private-token", 3, opener=opener, retry_delay=0)


def actions(run_id):
    return [{"parameters": [{"name": RUN_PARAMETER, "value": str(run_id)}]}]


def test_authentication_parameterized_post_and_location(client):
    run_id = uuid4()
    client.opener.open.return_value = response(location="http://127.0.0.1:8080/ci/queue/item/42/")
    assert client.trigger(BUILD_JOB, {RUN_PARAMETER: str(run_id), "APPLICATION_CONFIG": "{}"}) == 42
    request = client.opener.open.call_args.args[0]
    assert request.get_method() == "POST"
    assert request.full_url == "https://jenkins.example/ci/job/cloudfusion-build-publish/buildWithParameters"
    assert request.get_header("Authorization") == "Basic c3ZjOnByaXZhdGUtdG9rZW4="
    assert parse_qs(request.data.decode()) == {RUN_PARAMETER: [str(run_id)], "APPLICATION_CONFIG": ["{}"]}
    assert client.opener.open.call_args.kwargs == {"timeout": 3}


def test_queue_waits_resolves_cancels_and_checks_ownership(client):
    run_id = uuid4()
    entry = {"task": {"name": BUILD_JOB, "url": "/ci/job/cloudfusion-build-publish/"},
             "actions": actions(run_id), "id": 21}
    client.opener.open.side_effect = [
        response(entry), response(entry | {"executable": {"number": 14, "url": "https://other.example/"}}),
        response(entry | {"cancelled": True}), response(entry | {"actions": actions(uuid4())}),
    ]
    assert client.queue(BUILD_JOB, 21, run_id) == Execution(21)
    assert client.queue(BUILD_JOB, 21, run_id) == Execution(21, 14)
    assert client.queue(BUILD_JOB, 21, run_id) == Execution(21, cancelled=True)
    assert client.queue(BUILD_JOB, 21, run_id) is None


@pytest.mark.parametrize("result", [None, "SUCCESS", "FAILURE", "ABORTED", "UNSTABLE", "NOT_BUILT"])
def test_build_result_and_correlation(client, result):
    run_id = uuid4()
    build = {"number": 3, "timestamp": 2000, "result": result, "building": result is None,
             "actions": actions(run_id)}
    client.opener.open.return_value = response(build)
    assert client.build(BUILD_JOB, 3, run_id) == Build(3, result, 2000)
    client.opener.open.return_value = response(build)
    with pytest.raises(JenkinsError, match="identified"):
        client.build(BUILD_JOB, 3, uuid4())


def test_reconcile_distinguishes_duplicate_matches_and_ignores_other_jobs(client):
    run_id = uuid4()
    queue = {"items": [
        {"id": 8, "task": {"name": "cloudfusion-infrastructure"}, "actions": actions(run_id)},
        {"id": 9, "task": {"name": BUILD_JOB}, "actions": actions(run_id)},
    ]}
    build = {"number": 10, "queueId": 9, "actions": actions(run_id)}
    client.opener.open.side_effect = [response(queue), response({"builds": [build]})]
    assert client.reconcile(BUILD_JOB, run_id) == Execution(9, 10)
    client.opener.open.side_effect = [
        response(queue), response({"builds": [build, build | {"queueId": 11, "number": 12}]}),
    ]
    with pytest.raises(JenkinsError, match="identified"):
        client.reconcile(BUILD_JOB, run_id)
    params = parse_qs(urlsplit(client.opener.open.call_args.args[0].full_url).query)
    assert params["tree"][0].endswith("{0,30}")


@pytest.mark.parametrize(("problem", "code", "calls"), [
    (URLError("private-token"), "unavailable", 2),
    (error(403), "access", 1),
    (error(401), "access", 1),
    (error(404), "not_found", 1),
    (error(302), "invalid", 1),
    (error(503), "unavailable", 2),
    (response(body=b"invalid private-token"), "invalid", 1),
    (response(body=b" " * (MAX_BODY + 1)), "invalid", 1),
])
def test_read_errors_are_bounded_and_redacted(client, problem, code, calls):
    if isinstance(problem, Exception):
        client.opener.open.side_effect = problem
    else:
        client.opener.open.return_value = problem
    with pytest.raises(JenkinsError) as exc:
        client.artifact(BUILD_JOB, 2)
    assert exc.value.code == code
    assert "private-token" not in str(exc.value)
    assert client.opener.open.call_count == calls


@pytest.mark.parametrize("problem", [
    URLError("private-token"), error(503), error(302), response(location="/wrong/9/"), response({}),
])
def test_ambiguous_trigger_is_never_retried(client, problem):
    if isinstance(problem, Exception):
        client.opener.open.side_effect = problem
    else:
        client.opener.open.return_value = problem
    with pytest.raises(JenkinsError) as exc:
        client.trigger(BUILD_JOB, {})
    assert exc.value.code == "ambiguous"
    assert client.opener.open.call_count == 1


def test_only_fixed_jobs_and_safe_stage_data(client):
    for job in ("cloudfusion-infrastructure", "../outside"):
        with pytest.raises(JenkinsError):
            client.trigger(job, {})
    assert not client.opener.open.called
    assert NoRedirect().redirect_request(None, None, 302, None, {}, "https://other.example/") is None
    client.opener.open.side_effect = [
        error(404),
        response({"stages": [{"name": "Build image", "status": "SUCCESS", "logs": "private-token"},
                             {"name": "private-token", "status": "SUCCESS"}]}),
    ]
    assert client.stages(BUILD_JOB, 3) is None
    assert client.stages(BUILD_JOB, 3) == [{"name": "Build image", "status": "SUCCESS"}]


def test_config_validation_does_not_print_credentials():
    with pytest.raises(ValidationError) as exc:
        Settings(_env_file=None, JENKINS_ENABLED=True, JENKINS_USERNAME="svc",
                 JENKINS_BASE_URL="http://svc:private-token@example.com", JENKINS_API_TOKEN="private-token")
    assert "JENKINS_BASE_URL" in str(exc.value)
    assert "private-token" not in str(exc.value)
