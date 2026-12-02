"""A small client for the Corollary developer API.

Standard library only. Everything here is a thin layer over the HTTP API
documented at https://corollary-labs.com/developers: methods return the
API's own JSON as dictionaries, so the documentation describes what you get.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, Optional, Union

DEFAULT_BASE_URL = "https://corollary-labs.com/api/v1"
USER_AGENT = "corollary-python/0.1"

#: Statuses that mean a research run is still going.
ACTIVE = ("running", "cancelling")


class CorollaryError(Exception):
    """The API refused a request. Branch on ``type``, not on ``message``."""

    def __init__(self, status: int, type: str, message: str, body: Any = None, retry_after: Optional[float] = None):
        super().__init__(f"{type} ({status}): {message}")
        self.status = status
        self.type = type
        self.message = message
        self.body = body
        self.retry_after = retry_after


@dataclass
class Event:
    """One server-sent event from a research run."""

    id: int
    event: str
    data: Any


class Corollary:
    """The Corollary API with one key.

    >>> client = Corollary()                      # reads COROLLARY_API_KEY
    >>> run = client.run_model("esmfold2", sequence="MKTAYIAKQRQISFVKSHFSRQLEERLGLIEVQ")
    >>> run["status"], list(run["outputs"])
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        *,
        base_url: Optional[str] = None,
        timeout: float = 330.0,
        max_retries: int = 3,
    ):
        self.api_key = api_key or os.environ.get("COROLLARY_API_KEY")
        if not self.api_key:
            raise ValueError("No API key. Pass api_key=… or set COROLLARY_API_KEY. Keys are made at https://corollary-labs.com/developers/keys")
        self.base_url = (base_url or os.environ.get("COROLLARY_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
        self.timeout = timeout
        self.max_retries = max_retries

    # ------------------------------------------------------------------ transport

    def _url(self, path: str) -> str:
        """An API path or an absolute URL from a response. The key only ever goes to the API's own origin."""
        if path.startswith(("http://", "https://")):
            ours, theirs = urllib.parse.urlsplit(self.base_url), urllib.parse.urlsplit(path)
            if (ours.scheme, ours.netloc.removeprefix("www.")) != (theirs.scheme, theirs.netloc.removeprefix("www.")):
                raise ValueError(f"Refusing to send the API key to {theirs.netloc}: it is not {ours.netloc}.")
            return path
        return f"{self.base_url}/{path.lstrip('/')}"

    def _open(self, method: str, path: str, *, body: Any = None, headers: Optional[dict] = None, params: Optional[dict] = None, retry: bool = True):
        url = self._url(path)
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        send = {"Authorization": f"Bearer {self.api_key}", "User-Agent": USER_AGENT, "Accept": "application/json", **(headers or {})}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            send["Content-Type"] = "application/json"
        attempt = 0
        while True:
            try:
                return urllib.request.urlopen(urllib.request.Request(url, data=data, headers=send, method=method), timeout=self.timeout)
            except urllib.error.HTTPError as err:
                error = _error_from(err)
                # 429 and 503 are refusals made before any work started, so sending again is safe.
                if retry and err.code in (429, 503) and attempt < self.max_retries:
                    attempt += 1
                    time.sleep(min(error.retry_after if error.retry_after is not None else 2.0 * attempt, 60.0))
                    continue
                raise error from None

    def _json(self, method: str, path: str, **kwargs) -> Any:
        with self._open(method, path, **kwargs) as res:
            raw = res.read()
        return json.loads(raw) if raw else None

    # ------------------------------------------------------------------ account

    def me(self) -> dict:
        """The key's account: plan and credits. Free to call."""
        return self._json("GET", "me")

    # ------------------------------------------------------------------ models

    def model(self, model_id: str) -> dict:
        """What a model takes and returns."""
        return self._json("GET", f"models/{urllib.parse.quote(model_id, safe='')}")

    def run_model(
        self,
        model_id: str,
        inputs: Optional[dict] = None,
        *,
        mode: Optional[str] = None,
        wait: bool = True,
        poll_interval: float = 5.0,
        max_wait: Optional[float] = 3600.0,
        **more_inputs: Any,
    ) -> dict:
        """Run one model and return the model run.

        Inputs go in ``inputs`` or as keyword arguments. Fast models answer
        with their outputs at once; long ones are polled until they finish
        unless ``wait=False``, in which case the run comes back ``running``
        with a ``poll_url``. A run that fails is returned, with ``status``
        ``failed`` and its ``error``, not raised: it is a result.
        """
        body: dict = {"inputs": {**(inputs or {}), **more_inputs}}
        if mode is not None:
            body["mode"] = mode
        try:
            run = self._json("POST", f"models/{urllib.parse.quote(model_id, safe='')}/runs", body=body)
        except CorollaryError as err:
            # A run that started and failed carries the run object in the body.
            if isinstance(err.body, dict) and err.body.get("object") == "model_run":
                return err.body
            raise
        return self.wait_for_model_run(run, poll_interval=poll_interval, max_wait=max_wait) if wait else run

    def model_run(self, run_id: str) -> dict:
        """Read a long model run. Reading is also what collects its result."""
        return self._json("GET", f"model-runs/{urllib.parse.quote(run_id, safe='')}")

    def wait_for_model_run(self, run: dict, *, poll_interval: float = 5.0, max_wait: Optional[float] = 3600.0) -> dict:
        deadline = None if max_wait is None else time.monotonic() + max_wait
        while run.get("status") == "running":
            if deadline is not None and time.monotonic() > deadline:
                raise TimeoutError(f"Model run {run.get('id')} was still running after {max_wait:.0f} s. Read it later with model_run().")
            time.sleep(poll_interval)
            run = self.model_run(run["id"])
        return run

    # ------------------------------------------------------------------ research runs

    def ask(
        self,
        input: str,
        *,
        thread_id: Optional[str] = None,
        approvals: Optional[str] = None,
        timezone: Optional[str] = None,
        idempotency_key: Optional[str] = None,
        wait: bool = True,
        poll_interval: float = 3.0,
        max_wait: Optional[float] = None,
    ) -> dict:
        """Put a question to the research agent and return the run.

        With ``wait=True`` the run is followed until it stops: ``completed``,
        ``failed``, ``cancelled``, or ``requires_action`` when the agent is
        waiting for a decision (answer it with :meth:`respond`). Pass
        ``approvals="auto"`` for unattended work that should never stop to ask.
        """
        body: dict = {"input": input}
        if thread_id:
            body["thread_id"] = thread_id
        if approvals:
            body["approvals"] = approvals
        if timezone:
            body["timezone"] = timezone
        # An idempotency key makes the retry of a lost request return the same run instead of starting a second.
        run = self._json("POST", "runs", body=body, headers={"Idempotency-Key": idempotency_key or str(uuid.uuid4())})
        return self.wait_for_run(run, poll_interval=poll_interval, max_wait=max_wait) if wait else run

    def run(self, run_id: str) -> dict:
        """Read a research run as it stands."""
        return self._json("GET", f"runs/{urllib.parse.quote(run_id, safe='')}")

    def wait_for_run(self, run: dict, *, poll_interval: float = 3.0, max_wait: Optional[float] = None) -> dict:
        deadline = None if max_wait is None else time.monotonic() + max_wait
        while run.get("status") in ACTIVE:
            if deadline is not None and time.monotonic() > deadline:
                raise TimeoutError(f"Run {run.get('id')} was still going after {max_wait:.0f} s. Read it later with run().")
            time.sleep(poll_interval)
            run = self.run(run["id"])
        return run

    def events(self, run_id: str, *, after: int = -1) -> Iterator[Event]:
        """Follow a research run as server-sent events until it stops.

        Yields every event in order, reconnecting where the server ends the
        connection. The last event yielded is ``run`` with the run in a state
        that is no longer going.
        """
        failures = 0
        while True:
            finished = False
            try:
                with self._open("GET", f"runs/{urllib.parse.quote(run_id, safe='')}/events", params={"after": after}, headers={"Accept": "text/event-stream"}) as res:
                    for event in _parse_sse(res):
                        failures = 0
                        if event.id >= 0:
                            after = event.id
                        if event.event == "run" and isinstance(event.data, dict) and event.data.get("status") in ACTIVE:
                            break  # this connection is over; the run is not
                        yield event
                        if event.event == "run":
                            finished = True
                            break
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                failures += 1
                if failures > self.max_retries:
                    raise
            if finished:
                return
            time.sleep(min(1.0 + failures * 2.0, 10.0))

    def stream(self, run_id: str, *, on_text: Optional[Callable[[str], None]] = None, on_tool: Optional[Callable[[Event], None]] = None) -> dict:
        """Follow a run, calling ``on_text`` with each piece of the answer, and return the finished run."""
        last: dict = {}
        for event in self.events(run_id):
            if event.event == "text.delta" and on_text:
                on_text(event.data.get("text", ""))
            elif event.event in ("tool.started", "tool.result") and on_tool:
                on_tool(event)
            elif event.event == "run":
                last = event.data
        return last

    def respond(self, run_id: str, answer: dict, *, call_id: Optional[str] = None, approvals: Optional[str] = None, idempotency_key: Optional[str] = None, wait: bool = True, poll_interval: float = 3.0) -> dict:
        """Answer the question a run stopped on. Returns the new run that carries on from it."""
        body: dict = {"answer": answer}
        if call_id:
            body["call_id"] = call_id
        if approvals:
            body["approvals"] = approvals
        run = self._json("POST", f"runs/{urllib.parse.quote(run_id, safe='')}/respond", body=body, headers={"Idempotency-Key": idempotency_key or str(uuid.uuid4())})
        return self.wait_for_run(run, poll_interval=poll_interval) if wait else run

    def cancel(self, run_id: str) -> dict:
        return self._json("POST", f"runs/{urllib.parse.quote(run_id, safe='')}/cancel")

    # ------------------------------------------------------------------ threads

    def threads(self, *, cursor: Optional[str] = None) -> dict:
        """One page of the account's threads, newest first. Pass ``next_cursor`` back for the next."""
        return self._json("GET", "threads", params={"cursor": cursor})

    def thread(self, thread_id: str) -> dict:
        return self._json("GET", f"threads/{urllib.parse.quote(thread_id, safe='')}")

    def delete_thread(self, thread_id: str) -> None:
        self._json("DELETE", f"threads/{urllib.parse.quote(thread_id, safe='')}")

    # ------------------------------------------------------------------ files

    def download(self, file: Union[str, dict], dest: Union[str, Path, None] = None) -> Path:
        """Save a file a run made. ``file`` is a ``files[]`` entry, its ``url`` or an ``art_…`` id.

        ``dest`` is a directory, where the file keeps its own name, or a file
        path. A path with no extension that does not exist yet is taken as a
        directory.
        """
        if isinstance(file, dict):
            target, hint = file.get("url") or f"files/{file['id']}", file.get("name") or file.get("id")
        elif file.startswith(("http://", "https://")):
            target, hint = file, file.rstrip("/").rsplit("/", 1)[-1]
        else:
            target, hint = f"files/{urllib.parse.quote(file, safe='')}", file
        with self._open("GET", target, headers={"Accept": "*/*"}) as res:
            name = _filename(res.headers.get("Content-Disposition")) or hint or "download"
            data = res.read()
        path = Path(dest) if dest is not None else Path(".")
        if path.is_dir() or str(dest).endswith(("/", os.sep)) or (not path.exists() and not path.suffix):
            path.mkdir(parents=True, exist_ok=True)
            path = path / _safe_name(name)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def download_all(self, run: dict, dest: Union[str, Path] = ".") -> list[Path]:
        """Save every file a finished research run's tools produced."""
        seen: set[str] = set()
        saved = []
        Path(dest).mkdir(parents=True, exist_ok=True)
        for result in (run.get("output") or {}).get("tool_results") or []:
            for f in result.get("files") or []:
                if f.get("id") in seen:
                    continue
                seen.add(f.get("id"))
                saved.append(self.download(f, Path(dest)))
        return saved


# ---------------------------------------------------------------------- helpers


def _error_from(err: urllib.error.HTTPError) -> CorollaryError:
    raw = err.read()
    body: Any = None
    try:
        body = json.loads(raw)
    except ValueError:
        pass
    detail = body.get("error") if isinstance(body, dict) else None
    if isinstance(detail, dict):
        kind, message = detail.get("type") or "error", detail.get("message") or ""
    else:
        kind, message = (detail if isinstance(detail, str) else "error"), raw.decode("utf-8", "replace")[:300]
    retry_after: Optional[float] = None
    try:
        retry_after = float(err.headers.get("Retry-After"))
    except (TypeError, ValueError):
        pass
    return CorollaryError(err.code, kind, message, body, retry_after)


def _parse_sse(lines) -> Iterator[Event]:
    """Server-sent events from an iterable of byte lines."""
    event_id, name, data = -1, "message", []
    for raw in lines:
        line = raw.decode("utf-8").rstrip("\r\n")
        if not line:
            if data:
                text = "\n".join(data)
                try:
                    payload = json.loads(text)
                except ValueError:
                    payload = text
                yield Event(event_id, name, payload)
            event_id, name, data = -1, "message", []
        elif line.startswith(":"):
            continue
        else:
            field, _, value = line.partition(":")
            value = value[1:] if value.startswith(" ") else value
            if field == "id":
                try:
                    event_id = int(value)
                except ValueError:
                    pass
            elif field == "event":
                name = value
            elif field == "data":
                data.append(value)


def _filename(disposition: Optional[str]) -> Optional[str]:
    if not disposition:
        return None
    star = re.search(r"filename\*\s*=\s*(?:UTF-8|utf-8)''([^;]+)", disposition)
    if star:
        return urllib.parse.unquote(star.group(1).strip())
    plain = re.search(r'filename\s*=\s*"?([^";]+)"?', disposition)
    return plain.group(1).strip() if plain else None


def _safe_name(name: str) -> str:
    """A file name from a response header, kept inside the directory it is saved to."""
    name = name.replace("\\", "/").rsplit("/", 1)[-1].strip().lstrip(".")
    return name or "download"
