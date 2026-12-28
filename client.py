"""SupaBird REST API client (standard library only). Docs: https://api.supabird.io/v1/docs

The API key is sent to API_BASE and nowhere else: upload links get no Authorization header and
redirects are never followed.
"""

import http.client
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

API_BASE = "https://api.supabird.io"
USER_AGENT = "comfyui-supabird/1.0.0"
TIMEOUT = 120
CHUNK = 1024 * 1024


class SupaBirdError(Exception):
    """An error with a message that can be shown to the user.

    `uncertain` means the request may have reached SupaBird, so it must not be repeated blindly.
    """

    def __init__(self, message, code="error", status=None, uncertain=False):
        super().__init__(message)
        self.code = code
        self.status = status
        self.uncertain = uncertain


MESSAGES = {
    "invalid_api_key": "This API key is not valid. Create a new one in SupaBird under Profile, API & Apps.",
    "missing_credentials": "This API key is not valid. Create a new one in SupaBird under Profile, API & Apps.",
    "plan_required": "SupaBird Pro or a trial is needed. SupaBird is a paid app with a free trial; there is no free plan.",
    "credits_exhausted": "Your SupaBird credits are used up.",
    "social_set_required": "Your account has several social sets. Fill in social_set (see the SupaBird Social Sets node).",
    "social_set_not_found": "That social set was not found. Check social_set (see the SupaBird Social Sets node).",
    "social_set_paused": "This social set is paused. Reactivate it in SupaBird, or save a draft.",
    "no_free_slot": "No free posting slot in the next 8 days. Pick a date and time, or save a draft.",
    "media_expired": "The upload expired. Run the node again.",
}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _send(method, url, headers, data=None):
    """One HTTP request. Returns (status, headers, body bytes)."""
    req = urllib.request.Request(url, data=data, method=method, headers={"User-Agent": USER_AGENT, **headers})
    try:
        with _opener.open(req, timeout=TIMEOUT) as res:
            return res.status, res.headers, res.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()
    except (urllib.error.URLError, http.client.HTTPException, OSError) as e:
        reason = getattr(e, "reason", e)
        raise SupaBirdError(f"Could not reach SupaBird ({reason}).", "network", uncertain=True) from None


def _error(status, headers, body):
    try:
        data = json.loads(body)
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    raw = data.get("error") if isinstance(data.get("error"), str) else ""
    code = raw if raw and raw.replace("_", "").isalnum() else "error"
    message = MESSAGES.get(code)
    if code == "rate_limited" or status == 429:
        message = f"Too many requests. Try again in {headers.get('Retry-After') or 60} seconds."
    if not message:
        message = data.get("message") or (raw if code == "error" else "") or f"SupaBird returned HTTP {status}."
    return SupaBirdError(message, code, status, uncertain=status >= 500)


def _parse(status, headers, body):
    if not 200 <= status < 300:
        raise _error(status, headers, body)
    try:
        return json.loads(body) if body else {}
    except ValueError:
        raise SupaBirdError("SupaBird sent an answer that could not be read.", status=status, uncertain=True) from None


class SupaBirdClient:
    def __init__(self, api_key, base_url=None, poll_seconds=2.0, sleep=time.sleep):
        self._key = api_key
        self.base = base_url or API_BASE
        self.poll_seconds = poll_seconds
        self.sleep = sleep

    def call(self, method, path, body=None):
        headers = {"Authorization": f"Bearer {self._key}", "Accept": "application/json"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode()
        for attempt in range(3):
            status, res_headers, res_body = _send(method, self.base + path, headers, data)
            if status == 429 and attempt < 2:
                # A 429 means nothing was done, so the same request can be sent again.
                try:
                    wait = int(res_headers.get("Retry-After") or 5)
                except ValueError:
                    wait = 5
                if wait <= 65:
                    self.sleep(wait)
                    continue
            break
        result = _parse(status, res_headers, res_body)
        if status == 202 and result.get("job_id"):
            return self._wait_for_job(result["job_id"])
        return result

    def _wait_for_job(self, job_id):
        for _ in range(150):
            self.sleep(self.poll_seconds)
            try:
                job = self.call("GET", "/v1/jobs/" + urllib.parse.quote(str(job_id), safe=""))
            except SupaBirdError as e:
                e.uncertain = True
                raise
            if job.get("status") == "running":
                continue
            result = job.get("result") or {}
            status = job.get("http_status") or 200
            if job.get("status") == "completed" and status < 300:
                return result
            message = result.get("message") or job.get("error") or "SupaBird could not finish the request."
            raise SupaBirdError(message, result.get("error") or "request_failed", status, uncertain=status >= 500)
        raise SupaBirdError("SupaBird is still working on it.", "job_timeout", uncertain=True)

    def social_sets(self):
        return self.call("GET", "/v1/social-sets").get("data") or []

    def create_draft(self, body):
        return self.call("POST", "/v1/drafts", body)

    def create_post(self, body):
        return self.call("POST", "/v1/posts", body)

    def _check_link(self, url):
        parts = urllib.parse.urlparse(str(url))
        local_test = self.base.startswith("http://127.0.0.1:") and parts.hostname == "127.0.0.1"
        if parts.scheme != "https" and not (local_test and parts.scheme == "http"):
            raise SupaBirdError("SupaBird gave an unsafe upload link.")
        return str(url)

    def upload(self, images, video=None):
        """Upload files as one upload and return its id once SupaBird reports it ready.

        images: list of (filename, content_type, bytes). video: (path, duration_seconds) of an MP4, or None.
        """
        first = ("video.mp4", "video/mp4") if video else images[0][:2]
        upload = self.call(
            "POST",
            "/v1/media",
            {"type": "video" if video else "image", "filename": first[0], "content_type": first[1]},
        )
        if not upload.get("upload_url"):
            raise SupaBirdError("SupaBird gave no upload link.")
        upload_url = self._check_link(upload["upload_url"])
        fields = []
        if video:
            fields.append(("video_r2_key", self._upload_video(upload_url, *video)))

        boundary = f"----supabird{uuid.uuid4().hex}"
        body = bytearray()
        for name, value in fields:
            body += f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
        for filename, content_type, data in images:
            body += (
                f'--{boundary}\r\nContent-Disposition: form-data; name="images"; filename="{filename}"\r\n'
                f"Content-Type: {content_type}\r\n\r\n"
            ).encode()
            body += data
            body += b"\r\n"
        body += f"--{boundary}--\r\n".encode()
        _parse(*_send(
            "POST",
            upload_url,
            {"Accept": "application/json", "Content-Type": f"multipart/form-data; boundary={boundary}"},
            bytes(body),
        ))

        path = "/v1/media/" + urllib.parse.quote(str(upload["id"]), safe="")
        for _ in range(150):
            if self.call("GET", path).get("status") == "ready":
                return upload["id"]
            self.sleep(self.poll_seconds)
        raise SupaBirdError("The upload did not finish in time. Run the node again.")

    def _upload_video(self, upload_url, path, duration):
        size = os.path.getsize(path)
        target = _parse(*_send(
            "POST",
            upload_url + "/video-url",
            {"Accept": "application/json", "Content-Type": "application/json"},
            json.dumps({"filename": "video.mp4", "mimeType": "video/mp4", "size": size, "duration": duration}).encode(),
        ))
        headers = dict(target.get("headers") or {"Content-Type": "video/mp4"})
        headers["Content-Length"] = str(size)
        with open(path, "rb") as f:
            status, _, _ = _send(target.get("method") or "PUT", self._check_link(target.get("uploadUrl")), headers, f)
        if not 200 <= status < 300:
            raise SupaBirdError(f"The video upload failed (HTTP {status}).", status=status)
        return target["r2_key"]
