"""Bounded, authenticated access to the two CloudFusion application jobs."""

import base64
import json
import re
from dataclasses import dataclass
from http.client import HTTPException
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

BUILD_JOB = "cloudfusion-build-publish"
DEPLOY_JOB = "cloudfusion-deploy"
RUN_PARAMETER = "CLOUDFUSION_RUN_ID"
ARTIFACTS = {BUILD_JOB: "build-result.json", DEPLOY_JOB: "deployment-result.json"}
MAX_BODY = 256 * 1024
RESULTS = ("SUCCESS", "FAILURE", "UNSTABLE", "ABORTED", "NOT_BUILT")
STAGE_NAMES = (
    "Validate configuration", "Clone repository", "Build image", "Test HTTP application",
    "Publish immutable image", "Load trusted build artifact", "Deploy to selected providers", "Deploy application",
)
STAGE_STATES = (*RESULTS, "IN_PROGRESS", "PAUSED_PENDING_INPUT", "NOT_EXECUTED")
BUILD_TREE = "number,queueId,building,result,timestamp,actions[parameters[name,value]]"
QUEUE_TREE = "id,cancelled,task[name,url],executable[number],actions[parameters[name,value]]"
DETAILS = {
    "cloud_unavailable": "Cloud infrastructure is not configured or ready for the selected providers.",
    "local_unavailable": "The configured local Kind cluster is not ready or reachable from Jenkins.",
    "legacy": "This run predates execution modes. Submit a new validation after it finishes.",
    "access": "Jenkins denied access. Check the service identity and job permissions.",
    "not_found": "The Jenkins job, execution or artifact was not found.",
    "unavailable": "Jenkins is unavailable. Status synchronization will retry.",
    "invalid": "Jenkins returned an invalid or unexpected response.",
    "rejected": "Jenkins rejected the job submission.",
    "ambiguous": "The Jenkins submission could not be confirmed. Checking its run ID before proceeding.",
    "unidentified": "The Jenkins execution could not be identified uniquely. Reconciliation is required.",
    "artifact": "The Jenkins artifact is missing, invalid or does not match this evaluation.",
    "timed_out": "The evaluation preparation deadline expired. Check Jenkins before starting another evaluation.",
    "failed": "Jenkins reported that the pipeline failed.",
    "cancelled": "The Jenkins queue item was cancelled.",
    "aborted": "Jenkins reported that the pipeline was aborted.",
    "partial": "Only some selected providers passed readiness and HTTP health checks.",
}


class JenkinsError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(DETAILS[code])


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def positive_id(value, max_value=2**63 - 1):
    if type(value) is not int or not 0 < value <= max_value:
        raise JenkinsError("invalid")
    return value


def build_number(value):
    # The deployment Jenkinsfile accepts at most six digits.
    return positive_id(value, 999_999)


def mapping(value):
    if not isinstance(value, dict):
        raise JenkinsError("invalid")
    return value


def array(value):
    if not isinstance(value, list):
        raise JenkinsError("invalid")
    return value


def correlations(row):
    return [
        parameter.get("value")
        for action in array(row.get("actions", [])) if isinstance(action, dict)
        for parameter in array(action.get("parameters") or [])
        if isinstance(parameter, dict) and parameter.get("name") == RUN_PARAMETER
    ]


@dataclass(frozen=True)
class Build:
    number: int
    result: str | None
    timestamp_ms: int


@dataclass(frozen=True)
class Execution:
    queue_id: int | None = None
    number: int | None = None
    cancelled: bool = False


class JenkinsClient:
    def __init__(self, base_url, username, token, timeout, *, opener=None, retry_delay=0.2):
        self.base_url = base_url.rstrip("/")
        self.prefix = urlsplit(self.base_url).path
        self.timeout = timeout
        self.retry_delay = retry_delay
        # Ignore environment proxy settings and retain the standard HTTPS trust store.
        self.opener = opener or build_opener(ProxyHandler({}), NoRedirect())
        self.authorization = "Basic " + base64.b64encode(f"{username}:{token}".encode()).decode("ascii")

    @staticmethod
    def job_path(job):
        if job not in ARTIFACTS:
            raise JenkinsError("invalid")
        return f"/job/{job}"

    def request(self, path, *, payload=None):
        # Callers construct paths from the fixed job names, validated numbers and fixed API endpoints.
        request = Request(self.base_url + path, data=payload, headers={
            "Authorization": self.authorization,
            "Accept": "application/json",
            **({"Content-Type": "application/x-www-form-urlencoded"} if payload is not None else {}),
        })
        attempts = 1 if payload is not None else 2
        for attempt in range(attempts):
            try:
                deadline = monotonic() + self.timeout
                with self.opener.open(request, timeout=self.timeout) as response:
                    if payload is not None:
                        if response.status != 201:
                            raise JenkinsError("ambiguous")
                        return response.headers.get("Location", "")
                    body = bytearray()
                    while True:
                        if monotonic() >= deadline:
                            raise JenkinsError("unavailable")
                        chunk = response.read1(min(16384, MAX_BODY + 1 - len(body)))
                        if not chunk:
                            break
                        body.extend(chunk)
                        if len(body) > MAX_BODY:
                            raise JenkinsError("invalid")
                    return mapping(json.loads(body))
            except HTTPError as error:
                status = error.code
                error.close()
                if status in (401, 403):
                    code = "access"
                elif status == 404:
                    code = "not_found"
                elif payload is not None:
                    code = "rejected" if status in (400, 405) else "ambiguous"
                else:
                    code = "unavailable" if status in (408, 425, 429) or 500 <= status < 600 else "invalid"
            except (URLError, OSError, HTTPException):
                code = "ambiguous" if payload is not None else "unavailable"
            except (ValueError, RecursionError):
                code = "ambiguous" if payload is not None else "invalid"
            except JenkinsError as error:
                code = error.code
            if code != "unavailable" or attempt + 1 == attempts:
                raise JenkinsError(code) from None
            sleep(self.retry_delay)

    @staticmethod
    def query(path, tree):
        return path + "?" + urlencode({"tree": tree})

    def trigger(self, job, parameters):
        path = self.job_path(job)
        location = self.request(f"{path}/buildWithParameters", payload=urlencode(parameters).encode())
        # Jenkins can advertise its loopback URL. Extract the ID without following Location.
        try:
            parsed = urlsplit(location)
        except ValueError:
            raise JenkinsError("ambiguous") from None
        match = re.fullmatch(rf"{re.escape(self.prefix)}/queue/item/([1-9][0-9]{{0,18}})/?", parsed.path)
        if not match or parsed.query or parsed.fragment:
            raise JenkinsError("ambiguous")
        number = int(match[1])
        if number > 2**63 - 1:
            raise JenkinsError("ambiguous")
        return number

    def queue_execution(self, row, job, run_id):
        task = row.get("task")
        if not isinstance(task, dict):
            return None
        path = self.job_path(job)
        try:
            task_path = urlsplit(task.get("url") or "").path.rstrip("/")
        except (ValueError, TypeError, AttributeError):
            raise JenkinsError("invalid") from None
        if (task_path and task_path != self.prefix + path) or (not task_path and task.get("name") != job):
            return None
        if correlations(row) != [str(run_id)]:
            return None
        queue_id = positive_id(row.get("id"))
        if row.get("cancelled") is True:
            return Execution(queue_id, cancelled=True)
        executable = row.get("executable")
        return Execution(queue_id, build_number(mapping(executable).get("number")) if executable else None)

    def queue(self, job, queue_id, run_id):
        row = self.request(self.query(f"/queue/item/{positive_id(queue_id)}/api/json", QUEUE_TREE))
        if row.get("id") != queue_id:
            raise JenkinsError("invalid")
        return self.queue_execution(row, job, run_id)

    def reconcile(self, job, run_id):
        path = self.job_path(job)
        queued = self.request(self.query("/queue/api/json", f"items[{QUEUE_TREE}]"))
        matches = set()
        for row in array(queued.get("items")):
            found = self.queue_execution(mapping(row), job, run_id)
            if found is not None:
                matches.add(found)
        history = self.request(self.query(path + "/api/json", f"builds[{BUILD_TREE}]{{0,30}}"))
        for row in array(history.get("builds")):
            row = mapping(row)
            if correlations(row) == [str(run_id)]:
                number = build_number(row.get("number"))
                queue_id = row.get("queueId")
                queue_id = queue_id if type(queue_id) is int and 0 < queue_id <= 2**63 - 1 else None
                matches.add(Execution(queue_id, number))
        if len(matches) > 1:
            queued_ids = {item.queue_id for item in matches}
            built = {item for item in matches if item.number is not None}
            if len(queued_ids) == 1 and None not in queued_ids and len(built) == 1 and not any(
                item.cancelled for item in matches
            ):
                return built.pop()
            raise JenkinsError("unidentified")
        return next(iter(matches), None)

    def build(self, job, number, run_id):
        path = self.job_path(job)
        row = self.request(self.query(f"{path}/{build_number(number)}/api/json", BUILD_TREE))
        if row.get("number") != number or correlations(row) != [str(run_id)]:
            raise JenkinsError("unidentified")
        timestamp = positive_id(row.get("timestamp"), 253402300799000)
        if row.get("building") is True:
            return Build(number, None, timestamp)
        if row.get("building") is not False or row.get("result") not in RESULTS:
            raise JenkinsError("invalid")
        return Build(number, row["result"], timestamp)

    def stages(self, job, number):
        path = self.job_path(job)
        try:
            data = self.request(f"{path}/{build_number(number)}/wfapi/describe")
            return [
                {"name": row["name"], "status": row["status"]}
                for row in array(data.get("stages"))[:30]
                if isinstance(row, dict) and row.get("name") in STAGE_NAMES and row.get("status") in STAGE_STATES
            ]
        except JenkinsError:
            return None

    def artifact(self, job, number):
        path = self.job_path(job)
        return self.request(f"{path}/{build_number(number)}/artifact/artifacts/{ARTIFACTS[job]}")
