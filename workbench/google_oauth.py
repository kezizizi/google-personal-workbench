"""Read saved authorization and call Google for the one-time import."""

import json
import urllib.error
import urllib.parse as url
import urllib.request

from collect_deadline import call_transport
from onboarding import NoRedirect, credential


ROOTS = {
    "calendar": "https://www.googleapis.com/calendar/v3",
    "tasks": "https://tasks.googleapis.com/tasks/v1",
}


class GoogleHTTPError(OSError):
    def __init__(self, error):
        self.code = getattr(error, "code", 0)
        message = f"Google API request failed ({error.code})"
        with error:
            try:
                body = error.read(4096).decode("utf-8", errors="replace").strip()
            except OSError:
                body = ""
        try:
            payload = json.loads(body)
        except ValueError:
            detail = body
        else:
            payload = payload if isinstance(payload, dict) else {}
            code = payload.get("error")
            if isinstance(code, dict):
                fields = (code.get("status"), code.get("message"))
            else:
                fields = (code, payload.get("error_description"))
            detail = ": ".join(field for field in fields if isinstance(field, str) and field)
        super().__init__(f"{message}: {detail}" if detail else message)


def _request_body(request, timeout):
    def read(budget):
        try:
            with urllib.request.build_opener(NoRedirect()).open(request, timeout=budget) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            raise GoogleHTTPError(exc) from exc

    return call_transport(read, timeout)


def form(data):
    req = urllib.request.Request(
        "https://oauth2.googleapis.com/token", data=url.urlencode(data).encode(),
    )
    return json.loads(_request_body(req, 12))


def saved_bundle():
    try:
        raw = credential("google:bundle")
        if not raw:
            return None
        bundle = json.loads(raw)
        return bundle if isinstance(bundle, dict) else {}
    except (OSError, ValueError):
        return {}


def refresh_saved_token(bundle):
    return form(dict(
        {key: bundle[key] for key in ("client_id", "client_secret", "refresh_token")},
        grant_type="refresh_token",
    ))


def list_items(service, path, params=None, *, token):
    rows = []
    params = dict(params or {})
    while True:
        address = ROOTS[service] + path + ("?" + url.urlencode(params) if params else "")
        request = urllib.request.Request(address, headers={"Authorization": f"Bearer {token}"}, method="GET")
        page = json.loads(_request_body(request, 15))
        rows.extend(page.get("items", []))
        if not page.get("nextPageToken"):
            return rows
        params["pageToken"] = page["nextPageToken"]
