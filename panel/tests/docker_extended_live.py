#!/usr/bin/env python3
"""Exercise new Docker APIs with only a uniquely labelled, private test object.

Run from the Mac after deployment. No prune operation, image pull, RUN instruction,
host port publication, or action on an existing container is used. The image save
and both API uploads stream through local files with bounded buffers. Credentials,
environment values and raw Docker progress are never written to the report.
"""

import argparse
import datetime as dt
import hashlib
import http.cookiejar
import io
import json
import os
from pathlib import Path
import re
import selectors
import shlex
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request


ROOT = Path(__file__).resolve().parents[1]
MAX_JSON = 4 * 1024 * 1024
MAX_RECORD = 1024 * 1024
MAX_SSH_TEXT = 64 * 1024
MAX_ARCHIVE = 64 * 1024 * 1024 * 1024
IMAGE_ID = re.compile(r"^sha256:[a-f0-9]{64}$")
CONTAINER_ID = re.compile(r"^[a-f0-9]{64}$")
BASE_IMAGE = "rock-panel:current"
TEST_LABEL = "io.rock-panel.test"
TOKEN_LABEL = "io.rock-panel.test-id"
IMAGE_FORMAT = (
    '{"id":{{json .Id}},"token":{{with index .Config "Labels"}}{{json (index . '
    '"io.rock-panel.test-id")}}{{else}}null{{end}},"test":{{with index .Config "Labels"}}'
    '{{json (index . "io.rock-panel.test")}}{{else}}null{{end}},'
    '"tags":{{json .RepoTags}}}'
)
CONTAINER_FORMAT = (
    '{"id":{{json .Id}},"name":{{json .Name}},"token":{{with index .Config "Labels"}}'
    '{{json (index . "io.rock-panel.test-id")}}{{else}}null{{end}},"running":'
    '{{json .State.Running}},"imageId":{{json .Image}}}'
)


class CheckError(RuntimeError):
    """Only non-sensitive, fixed diagnostic messages are used with this type."""


def require(condition, message):
    if not condition:
        raise CheckError(message)


def timestamp():
    return dt.datetime.now(dt.timezone.utc).isoformat()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, newurl):
        return None


class Client:
    def __init__(self, base, timeout):
        self.base = base.rstrip("/") + "/api/v1"
        self.timeout = timeout
        self.csrf = None
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            NoRedirect(), urllib.request.HTTPCookieProcessor(self.jar)
        )

    def open(self, path, body=None, method=None, headers=None):
        request_headers = dict(headers or {})
        method = method or ("POST" if body is not None else "GET")
        if method not in ("GET", "HEAD") and self.csrf:
            request_headers["X-CSRF-Token"] = self.csrf
        request = urllib.request.Request(
            self.base + path, data=body, method=method, headers=request_headers
        )
        try:
            return self.opener.open(request, timeout=self.timeout)
        except urllib.error.HTTPError as error:
            # Consume a bounded amount, without logging a potentially sensitive
            # Engine message, response body, cookie, or submitted configuration.
            error.read(MAX_SSH_TEXT + 1)
            error.close()
            raise CheckError("Panel API returned HTTP " + str(error.code)) from None

    def json(self, path, data=None, method=None):
        body = None if data is None else json.dumps(data).encode()
        with self.open(
            path, body, method, {"Content-Type": "application/json"}
        ) as response:
            raw = response.read(MAX_JSON + 1)
            require(len(raw) <= MAX_JSON, "Panel JSON response exceeded 4 MiB")
            try:
                result = json.loads(raw)
            except (ValueError, UnicodeError):
                raise CheckError("Panel API returned invalid JSON") from None
            require(isinstance(result, dict), "Panel API did not return an object")
            return result

    def stream(self, path, archive, operation):
        size = archive.stat().st_size
        require(0 < size <= MAX_ARCHIVE, "Local archive has an invalid size")
        frames = progress = received = 0
        complete = False
        started = time.monotonic()
        with archive.open("rb") as source:
            with self.open(
                path,
                source,
                "POST",
                {"Content-Type": "application/x-tar", "Content-Length": str(size)},
            ) as response:
                require(
                    "application/x-ndjson" in response.headers.get("Content-Type", ""),
                    "Docker operation did not return NDJSON",
                )
                while True:
                    line = response.readline(MAX_RECORD + 1)
                    if not line:
                        break
                    received += len(line)
                    require(len(line) <= MAX_RECORD, "Docker progress record exceeded 1 MiB")
                    if not line.strip():
                        continue
                    require(not complete, "Docker sent another frame after completion")
                    try:
                        frame = json.loads(line)
                    except (ValueError, UnicodeError):
                        raise CheckError("Docker returned invalid NDJSON") from None
                    require(isinstance(frame, dict), "Docker progress frame is not an object")
                    require(frame.get("operation") == operation, "Docker operation mismatch")
                    frames += 1
                    if frame.get("type") == "error" or frame.get("ok") is False:
                        raise CheckError("Docker operation emitted a terminal error")
                    if frame.get("type") == "complete":
                        require(frame.get("ok") is True, "Docker completion was not successful")
                        complete = True
                    else:
                        require(frame.get("type") == "progress", "Unknown Docker progress frame")
                        event = frame.get("event")
                        require(isinstance(event, dict), "Missing Engine progress event")
                        require(
                            not event.get("error") and not event.get("errorDetail"),
                            "Engine progress contained an error",
                        )
                        progress += 1
                require(complete, "Docker stream ended without complete + ok")
        return {
            "operation": operation,
            "uploadBytes": size,
            "responseBytes": received,
            "frames": frames,
            "progressFrames": progress,
            "terminalComplete": True,
            "durationSeconds": round(time.monotonic() - started, 3),
        }


class SSH:
    def __init__(self, host, timeout):
        self.host, self.timeout = host, timeout

    def run(self, arguments, destination=None, missing_ok=False):
        # OpenSSH executes a remote shell, so shell-quote every command argument.
        command = [
            "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
            self.host, shlex.join(arguments),
        ]
        with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=destination if destination is not None else output,
                stderr=errors,
            )
            try:
                code = process.wait(timeout=self.timeout)
            except BaseException:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                raise
            if code:
                errors.seek(0)
                message = errors.read(MAX_SSH_TEXT + 1)
                if missing_ok and code != 255 and any(
                    marker in message.lower()
                    for marker in (b"no such image", b"no such object", b"no such container")
                ):
                    return None
                raise CheckError("SSH Docker command failed with exit code " + str(code))
            if destination is not None:
                return None
            require(output.tell() <= MAX_SSH_TEXT, "SSH metadata response exceeded 64 KiB")
            output.seek(0)
            return output.read(MAX_SSH_TEXT).decode("utf-8")

    def metadata(self, kind, reference, missing_ok=False):
        form = IMAGE_FORMAT if kind == "image" else CONTAINER_FORMAT
        raw = self.run(
            ["docker", kind, "inspect", "--format", form, reference],
            missing_ok=missing_ok,
        )
        if raw is None:
            return None
        try:
            value = json.loads(raw)
        except (ValueError, UnicodeError):
            raise CheckError("SSH Docker metadata was invalid") from None
        require(isinstance(value, dict), "SSH Docker metadata was not an object")
        return value

    def save_image(self, tag, destination):
        command = [
            "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
            self.host, shlex.join(["docker", "image", "save", tag]),
        ]
        total, deadline = 0, time.monotonic() + self.timeout
        with tempfile.TemporaryFile() as errors:
            process = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors
            )
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(process.stdout, selectors.EVENT_READ)
                    while True:
                        remaining = deadline - time.monotonic()
                        require(
                            remaining > 0 and selector.select(remaining),
                            "SSH image save exceeded its timeout",
                        )
                        block = os.read(process.stdout.fileno(), 1024 * 1024)
                        if not block:
                            break
                        total += len(block)
                        require(total <= MAX_ARCHIVE, "SSH image archive exceeded 64 GiB")
                        destination.write(block)
                require(
                    process.wait(timeout=max(0.1, deadline - time.monotonic())) == 0,
                    "SSH image save failed",
                )
            except BaseException:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                raise
            finally:
                process.stdout.close()
        return total


def owned_image(ssh, tag, token, base_id, reference=None, missing_ok=False):
    info = ssh.metadata("image", reference or tag, missing_ok=missing_ok)
    if info is None:
        return None
    require(
        IMAGE_ID.fullmatch(info.get("id", "")) is not None
        and info["id"] != base_id
        and info.get("token") == token
        and info.get("test") == "extended",
        "Refusing to change an image without this run's ownership label",
    )
    require(
        set(info.get("tags") or []).issubset({tag}),
        "Refusing to delete a test image that acquired another tag",
    )
    return info


def owned_container(ssh, name, token, container_id=None, missing_ok=False):
    info = ssh.metadata("container", name, missing_ok=missing_ok)
    if info is None:
        return None
    require(
        CONTAINER_ID.fullmatch(info.get("id", "")) is not None
        and info.get("name") == "/" + name
        and info.get("token") == token
        and (container_id is None or info["id"] == container_id),
        "Refusing to change a container without this run's ownership label",
    )
    return info


def image_in_api(client, tag):
    items = client.json("/docker/images").get("items")
    require(isinstance(items, list), "Docker image list was invalid")
    found = [item for item in items if tag in (item.get("tags") or [])]
    require(len(found) <= 1, "Docker returned duplicate image tags")
    return found[0] if found else None


def wait_state(client, container_id, running):
    deadline = time.monotonic() + 12
    consecutive = 0
    while time.monotonic() < deadline:
        info = client.json("/docker/containers/" + container_id + "/inspect")
        state = info.get("state") or {}
        if state.get("Running") is running:
            consecutive += 1
            if consecutive == 2:
                return info
        else:
            consecutive = 0
        time.sleep(0.5)
    raise CheckError("Test container did not reach its expected running state")


def file_digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while block := source.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def temporary_tar(prefix):
    folder = ROOT / ".build"
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(prefix=prefix, suffix=".tar", dir=folder, delete=False) as handle:
        return Path(handle.name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://192.168.50.100:12345")
    parser.add_argument("--ssh-host", default="rock5bplus")
    parser.add_argument("--password-file", type=Path, default=ROOT / ".secrets/password")
    parser.add_argument("--output", type=Path, default=ROOT / "reports/docker-extended-live.json")
    parser.add_argument("--timeout", type=int, default=600, help="HTTP idle and per-SSH-command timeout")
    args = parser.parse_args()
    parsed = urllib.parse.urlsplit(args.base)
    require(
        parsed.scheme in ("http", "https") and parsed.netloc
        and not parsed.username and not parsed.password
        and parsed.path in ("", "/") and not parsed.query and not parsed.fragment,
        "Invalid panel base URL",
    )
    require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@:-]*", args.ssh_host), "Invalid SSH host")
    require(30 <= args.timeout <= 3600, "Timeout must be between 30 and 3600 seconds")

    token = str(time.time_ns())
    tag, name = "rkp-extended-check:" + token, "rkp-extended-check-" + token
    client, ssh = Client(args.base, args.timeout), SSH(args.ssh_host, args.timeout)
    report = {
        "status": "failed", "startedAt": timestamp(), "endpoint": args.base,
        "testTag": tag, "testContainerName": name,
        "checked": [], "streams": [], "cleanup": {}, "limits": {
            "progressRecordBytes": MAX_RECORD, "jsonResponseBytes": MAX_JSON,
            "sshMetadataBytes": MAX_SSH_TEXT, "archiveBytes": MAX_ARCHIVE,
        },
        "workload": "FROM local rock-panel:current + unique LABEL; no RUN, pull, published ports or prune",
    }
    context = archive = None
    base_id = image_id = container_id = None
    stage = "login"
    failed = authenticated = False
    started = time.monotonic()
    try:
        password = args.password_file.read_text().strip()
        try:
            session = client.json("/login", {"password": password})
        finally:
            password = None
        require(
            session.get("authenticated") is True
            and isinstance(session.get("csrf"), str) and session["csrf"],
            "Login returned no authenticated session or CSRF token",
        )
        client.csrf, authenticated = session["csrf"], True
        report["checked"].append("login and CSRF")

        stage = "local base-image preflight"
        base = ssh.metadata("image", BASE_IMAGE)
        base_id = base.get("id", "")
        require(IMAGE_ID.fullmatch(base_id), "Base image returned an invalid image ID")
        require(BASE_IMAGE in (base.get("tags") or []), "Local base-image tag is missing")
        require(image_in_api(client, BASE_IMAGE)["id"] == base_id, "API base-image identity mismatch")
        require(ssh.metadata("image", tag, missing_ok=True) is None, "Unique image tag already exists")
        require(ssh.metadata("container", name, missing_ok=True) is None, "Unique container name already exists")
        report["baseImageId"] = base_id
        report["checked"].append("existing local base image and unused unique test names")

        stage = "build"
        context = temporary_tar("docker-extended-context-" + token + "-")
        dockerfile = (
            "FROM rock-panel:current\n"
            'LABEL io.rock-panel.test="extended" io.rock-panel.test-id="' + token + '"\n'
        ).encode()
        with tarfile.open(context, "w", format=tarfile.USTAR_FORMAT) as tar:
            member = tarfile.TarInfo("Dockerfile")
            member.size, member.mode, member.mtime = len(dockerfile), 0o644, int(time.time())
            tar.addfile(member, io.BytesIO(dockerfile))
        query = urllib.parse.urlencode({
            "tag": tag, "dockerfile": "Dockerfile", "pull": "false", "nocache": "false",
        })
        report["streams"].append(client.stream("/docker/build?" + query, context, "build"))
        image_id = owned_image(ssh, tag, token, base_id)["id"]
        require(image_in_api(client, tag)["id"] == image_id, "Built tag is missing from the API")
        report["testImageId"] = image_id
        report["checked"].append("raw TAR context build and terminal complete + ok")

        stage = "stream image save to Mac"
        archive = temporary_tar("docker-extended-image-" + token + "-")
        with archive.open("wb") as destination:
            saved_bytes = ssh.save_image(tag, destination)
        size = archive.stat().st_size
        require(0 < size <= MAX_ARCHIVE and size == saved_bytes, "Saved image archive has an invalid size")
        report["archiveBytes"], report["archiveSHA256"] = size, file_digest(archive)
        report["checked"].append("SSH image save streamed into a unique Mac TAR")

        stage = "delete only the new image through API"
        require(owned_image(ssh, tag, token, base_id)["id"] == image_id, "Test image identity changed")
        require(client.json("/docker/images/" + image_id[7:], method="DELETE").get("ok") is True, "Image deletion was not acknowledged")
        require(image_in_api(client, tag) is None, "Deleted test image still appears in the API")
        require(ssh.metadata("image", tag, missing_ok=True) is None, "Deleted test tag still exists")
        report["checked"].append("API deleted only the unique new image ID")

        stage = "offline raw image import from Mac"
        report["streams"].append(client.stream("/docker/images/load", archive, "load"))
        restored = owned_image(ssh, tag, token, base_id)
        require(restored["id"] == image_id, "Imported image identity changed")
        require(image_in_api(client, tag)["id"] == image_id, "Imported test tag was not restored")
        report["checked"].append("raw Mac TAR import restored tag and exact image ID")

        stage = "create and start private test container"
        config = {
            "Image": tag, "Cmd": ["web"], "User": "10001:10000",
            "Env": [
                "PANEL_LISTEN=127.0.0.1:12345", "GOMEMLIMIT=16MiB",
                "PANEL_PASSWORD_FILE=/run/secrets/password",
            ],
            "Labels": {TEST_LABEL: "extended", TOKEN_LABEL: token},
            "HostConfig": {
                "NetworkMode": "none", "Memory": 32 * 1024 * 1024, "PidsLimit": 32,
                "ReadonlyRootfs": True, "CapDrop": ["ALL"],
                "SecurityOpt": ["no-new-privileges:true"],
                "Binds": ["/data/rock-panel/secrets/password:/run/secrets/password:ro"],
            },
        }
        created = client.json("/docker/containers/create", {"name": name, "start": True, "config": config})
        container_id = created.get("id", "")
        require(
            CONTAINER_ID.fullmatch(container_id)
            and created.get("created") is True and created.get("started") is True,
            "Container create/start was not acknowledged",
        )
        owned = owned_container(ssh, name, token, container_id)
        require(owned["imageId"] == image_id, "Container was created from the wrong image")
        report["testContainerId"] = container_id
        info = wait_state(client, container_id, True)
        require(info.get("id") == container_id and info.get("protected") is False, "Unexpected container inspection identity")
        copied = info.get("config") or {}
        host = copied.get("HostConfig") or {}
        require(
            info.get("envRedacted") is True and copied.get("Env") == []
            and {"PANEL_LISTEN", "GOMEMLIMIT", "PANEL_PASSWORD_FILE"}.issubset(info.get("envKeys") or []),
            "Container inspection did not redact environment values",
        )
        require(
            copied.get("User") == "10001:10000" and host.get("NetworkMode") == "none"
            and host.get("Memory") == 32 * 1024 * 1024 and host.get("PidsLimit") == 32
            and host.get("ReadonlyRootfs") is True and "ALL" in (host.get("CapDrop") or [])
            and (copied.get("Labels") or {}).get("io.rock-panel.business") == "true",
            "Container inspection did not preserve required configuration",
        )
        report["checked"].append("API create + start with isolated network and resource limits")
        report["checked"].append("running inspection, business label and environment-value redaction")

        for action, running in (("restart", True), ("stop", False)):
            stage = "container " + action
            owned_container(ssh, name, token, container_id)
            require(client.json("/docker/containers/" + container_id + "/" + action, {}).get("ok") is True, "Lifecycle action was not acknowledged")
            wait_state(client, container_id, running)
            report["checked"].append("API " + action + " and confirmed state")
        stage = "container remove"
        owned_container(ssh, name, token, container_id)
        require(client.json("/docker/containers/" + container_id + "/remove", {}).get("ok") is True, "Container removal was not acknowledged")
        require(ssh.metadata("container", name, missing_ok=True) is None, "Removed test container still exists")
        report["cleanup"]["testContainerRemoved"] = True
        report["checked"].append("API removed stopped test container without deleting volumes")

        stage = "final test image deletion"
        require(owned_image(ssh, tag, token, base_id)["id"] == image_id, "Final test image identity changed")
        require(client.json("/docker/images/" + image_id[7:], method="DELETE").get("ok") is True, "Final image deletion was not acknowledged")
        require(ssh.metadata("image", tag, missing_ok=True) is None, "Final test image tag remains")
        require(image_in_api(client, tag) is None, "Final test tag remains in API")
        report["cleanup"]["testImageRemoved"] = True
        require(ssh.metadata("image", BASE_IMAGE)["id"] == base_id, "Base image identity changed during test")
        report["checked"].append("API deleted test image last; base image identity unchanged")
        report["status"] = "passed"
    except BaseException as error:
        failed = True
        report["failure"] = {
            "stage": stage, "type": type(error).__name__,
            # Only our fixed diagnostics are safe to display. Never stringify a
            # foreign exception that might include a request or an environment.
            "message": str(error) if isinstance(error, CheckError) else "Operation failed; raw details omitted",
        }
    finally:
        cleanup_errors = []
        try:
            own = owned_container(ssh, name, token, container_id, missing_ok=True)
            if own is not None:
                ssh.run(["docker", "container", "rm", "--force", own["id"]])
            report["cleanup"]["testContainerRemoved"] = True
        except BaseException:
            cleanup_errors.append("Could not confirm cleanup of this run's container")
        if base_id is not None:
            try:
                own = owned_image(ssh, tag, token, base_id, missing_ok=True)
                if own is None and image_id:
                    own = owned_image(ssh, tag, token, base_id, reference=image_id, missing_ok=True)
                if own is not None:
                    # No force and no parent-image pruning; never operate on a
                    # base image, a foreign tag, or an unrelated container.
                    reference = tag if tag in (own.get("tags") or []) else own["id"]
                    ssh.run(["docker", "image", "rm", "--no-prune", reference])
                report["cleanup"]["testImageRemoved"] = True
            except BaseException:
                cleanup_errors.append("Could not confirm cleanup of this run's image")
        for label, path in (("localBuildContextDeleted", context), ("localArchiveDeleted", archive)):
            try:
                if path is not None:
                    path.unlink(missing_ok=True)
                report["cleanup"][label] = True
            except OSError:
                cleanup_errors.append("Could not delete a local temporary TAR")
        if authenticated:
            try:
                require(
                    client.json("/logout", {}).get("authenticated") is False,
                    "Logout was not acknowledged",
                )
                report["cleanup"]["loggedOut"] = True
                client.csrf, authenticated = None, False
            except BaseException:
                cleanup_errors.append("Temporary panel session logout failed")
        if cleanup_errors:
            failed = True
            report["status"], report["cleanup"]["errors"] = "failed", cleanup_errors
        report["finishedAt"] = timestamp()
        report["durationSeconds"] = round(time.monotonic() - started, 3)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({
        "status": report["status"], "report": str(args.output),
        "checked": len(report["checked"]), "cleanup": report["cleanup"],
        **({"failure": report["failure"]} if "failure" in report else {}),
    }, ensure_ascii=False))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
