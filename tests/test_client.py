"""The client against a stand-in server that speaks the documented API.

    python -m unittest discover -s tests

No key and no network: every response here is one the documentation at
https://corollary-labs.com/developers describes.
"""

import io
import json
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from corollary import Corollary, CorollaryError  # noqa: E402
from corollary import cli  # noqa: E402
from corollary.client import _filename, _parse_sse, _safe_name  # noqa: E402

KEY = "cor_sk_test"
ESMFOLD = {
    "id": "esmfold2",
    "object": "model",
    "name": "ESMFold",
    "summary": "Folds a protein.",
    "licence": "MIT",
    "url": "https://corollary-labs.com/models/esmfold2",
    "inputs": [
        {"name": "sequence", "type": "sequence", "label": "Sequence", "required": True},
        {"name": "recycles", "type": "number", "label": "Recycles", "required": False},
        {"name": "image", "type": "file", "label": "Image", "required": False},
    ],
    "outputs": [{"name": "pdb", "type": "structure", "description": "The structure."}],
}


class Server:
    """Records what it was sent and answers from a script the test sets."""

    def __init__(self):
        self.requests = []
        self.state = {"polls": 0, "rate_limited": 0, "event_connections": 0}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, status, body=None, headers=None, raw=None, content_type="application/json"):
                payload = raw if raw is not None else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(payload)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(payload)

            def _handle(self, method):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                outer.requests.append({"method": method, "path": self.path, "body": body, "headers": dict(self.headers)})
                if self.headers.get("Authorization") != f"Bearer {KEY}":
                    return self._send(401, {"error": {"type": "invalid_api_key", "message": "That API key is not valid."}})
                path = self.path.split("?")[0]
                s = outer.state

                if path == "/api/v1/me":
                    if s["rate_limited"] > 0:
                        s["rate_limited"] -= 1
                        return self._send(429, {"error": {"type": "rate_limited", "message": "Slow down."}}, {"Retry-After": "0"})
                    return self._send(200, {"object": "account", "key": {"id": "k", "name": "test"}, "plan": {"id": "free", "name": "Free", "monthly_credits": 30000}, "credits": {"available": 28410, "reserved": 0}})
                if path == "/api/v1/models/esmfold2":
                    return self._send(200, ESMFOLD)
                if path == "/api/v1/models/nope":
                    return self._send(404, {"error": {"type": "not_found", "message": 'No model "nope".'}})
                if path == "/api/v1/models/esmfold2/runs":
                    if body["inputs"].get("sequence") == "BROKEN":
                        return self._send(502, {"id": "job_failed01", "object": "model_run", "model": "esmfold2", "status": "failed", "outputs": None, "error": "The model could not fold this.", "reason": "run_failed"})
                    if body.get("mode") == "async":
                        return self._send(202, {"id": "job_long0001", "object": "model_run", "model": "esmfold2", "status": "running", "outputs": None, "poll_url": f"http://{self.headers['Host']}/api/v1/model-runs/job_long0001"})
                    return self._send(200, {"id": "job_x7k2p9q4", "object": "model_run", "model": "esmfold2", "status": "succeeded", "outputs": {"pdb": "ATOM      1  N   MET A   1\n" * 20, "mean_plddt": 71.2}, "error": None, "credits": 170, "poll_url": None})
                if path == "/api/v1/model-runs/job_long0001":
                    s["polls"] += 1
                    done = s["polls"] >= 2
                    return self._send(200, {"id": "job_long0001", "object": "model_run", "model": "esmfold2", "status": "succeeded" if done else "running", "outputs": {"pdb": "ATOM"} if done else None, "error": None})
                if path == "/api/v1/runs" and method == "POST":
                    return self._send(201, {"object": "run", "id": "run-1", "thread_id": "thread-1", "status": "running", "output": {"text": "", "tool_results": []}})
                if path == "/api/v1/runs/run-1":
                    s["polls"] += 1
                    return self._send(200, outer.finished_run() if s["polls"] >= 2 else {"object": "run", "id": "run-1", "thread_id": "thread-1", "status": "running", "output": {"text": "Fol", "tool_results": []}})
                if path == "/api/v1/runs/run-1/events":
                    s["event_connections"] += 1
                    if s["event_connections"] == 1:
                        # The first connection ends while the run is still going.
                        text = 'id: 0\nevent: text.delta\ndata: {"text": "Fol"}\n\n' 'id: 1\nevent: tool.started\ndata: {"call_id": "c1", "tool": "fold_protein", "input": {}, "requires_action": false}\n\n' 'event: run\ndata: {"object": "run", "id": "run-1", "status": "running"}\n\n'
                    else:
                        text = ': keep-alive\n\nid: 2\nevent: text.delta\ndata: {"text": "ded."}\n\n' f"event: run\ndata: {json.dumps(outer.finished_run())}\n\n"
                    return self._send(200, raw=text.encode(), content_type="text/event-stream")
                if path == "/api/v1/runs/run-2/respond":
                    return self._send(201, {"object": "run", "id": "run-3", "thread_id": "thread-1", "status": "completed", "output": {"text": "Done.", "tool_results": []}})
                if path == "/api/v1/runs/run-1/cancel":
                    return self._send(200, {"object": "run", "id": "run-1", "status": "cancelling"})
                if path == "/api/v1/files/art_k3m9x2q7":
                    return self._send(200, raw=b"ATOM\n", content_type="chemical/x-pdb", headers={"Content-Disposition": 'attachment; filename="../../query.pdb"'})
                if path == "/api/v1/threads":
                    return self._send(200, {"object": "list", "data": [], "next_cursor": None})
                return self._send(404, {"error": {"type": "not_found", "message": "No such thing."}})

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

            def do_DELETE(self):
                self._handle("DELETE")

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}/api/v1"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def finished_run(self):
        return {
            "object": "run",
            "id": "run-1",
            "thread_id": "thread-1",
            "status": "completed",
            "output": {
                "text": "Folded.",
                "tool_results": [{"type": "tool_result", "tool": "fold_protein", "status": "succeeded", "files": [{"id": "art_k3m9x2q7", "role": "structureId", "url": f"{self.base}/files/art_k3m9x2q7"}]}],
            },
        }

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class ClientTest(unittest.TestCase):
    def setUp(self):
        self.server = Server()
        self.addCleanup(self.server.close)
        self.client = Corollary(KEY, base_url=self.server.base)
        patcher = mock.patch("time.sleep", lambda *_: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_needs_a_key(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(ValueError):
                Corollary()

    def test_me_sends_the_key(self):
        self.assertEqual(self.client.me()["credits"]["available"], 28410)
        self.assertEqual(self.server.requests[0]["headers"]["Authorization"], f"Bearer {KEY}")

    def test_bad_key_is_an_error_with_a_type(self):
        with self.assertRaises(CorollaryError) as caught:
            Corollary("wrong", base_url=self.server.base).me()
        self.assertEqual((caught.exception.status, caught.exception.type), (401, "invalid_api_key"))

    def test_rate_limit_is_retried(self):
        self.server.state["rate_limited"] = 2
        self.assertEqual(self.client.me()["object"], "account")
        self.assertEqual(len(self.server.requests), 3)

    def test_rate_limit_gives_up(self):
        self.server.state["rate_limited"] = 99
        with self.assertRaises(CorollaryError) as caught:
            self.client.me()
        self.assertEqual(caught.exception.type, "rate_limited")
        self.assertEqual(len(self.server.requests), 1 + self.client.max_retries)

    def test_run_model_inline(self):
        run = self.client.run_model("esmfold2", sequence="MKT")
        self.assertEqual(run["status"], "succeeded")
        self.assertEqual(self.server.requests[-1]["body"], {"inputs": {"sequence": "MKT"}})

    def test_run_model_polls_a_long_run(self):
        run = self.client.run_model("esmfold2", {"sequence": "MKT"}, mode="async")
        self.assertEqual((run["status"], run["outputs"]), ("succeeded", {"pdb": "ATOM"}))
        self.assertEqual(self.server.state["polls"], 2)

    def test_run_model_without_waiting(self):
        run = self.client.run_model("esmfold2", sequence="MKT", mode="async", wait=False)
        self.assertEqual(run["status"], "running")

    def test_failed_model_run_is_returned_not_raised(self):
        run = self.client.run_model("esmfold2", sequence="BROKEN")
        self.assertEqual((run["status"], run["error"]), ("failed", "The model could not fold this."))

    def test_unknown_model(self):
        with self.assertRaises(CorollaryError) as caught:
            self.client.model("nope")
        self.assertEqual(caught.exception.type, "not_found")

    def test_ask_sends_an_idempotency_key_and_waits(self):
        run = self.client.ask("Fold this", approvals="auto")
        self.assertEqual(run["status"], "completed")
        post = self.server.requests[0]
        self.assertEqual(post["body"], {"input": "Fold this", "approvals": "auto"})
        self.assertTrue(post["headers"].get("Idempotency-Key"))

    def test_events_reconnect_until_the_run_stops(self):
        events = list(self.client.events("run-1"))
        self.assertEqual([e.event for e in events], ["text.delta", "tool.started", "text.delta", "run"])
        self.assertEqual(events[-1].data["status"], "completed")
        second = [r for r in self.server.requests if "/events" in r["path"]][1]
        self.assertIn("after=1", second["path"])

    def test_stream_collects_text(self):
        pieces = []
        run = self.client.stream("run-1", on_text=pieces.append)
        self.assertEqual(("".join(pieces), run["status"]), ("Folded.", "completed"))

    def test_respond_returns_the_new_run(self):
        run = self.client.respond("run-2", {"approved": True})
        self.assertEqual(run["id"], "run-3")
        self.assertEqual(self.server.requests[0]["body"], {"answer": {"approved": True}})

    def test_download_keeps_the_file_inside_the_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.client.download("art_k3m9x2q7", Path(tmp) / "out/")
            self.assertEqual(path, Path(tmp) / "out" / "query.pdb")
            self.assertEqual(path.read_bytes(), b"ATOM\n")
            saved = self.client.download_all(self.server.finished_run(), Path(tmp) / "all")
            self.assertEqual([p.name for p in saved], ["query.pdb"])
            named = self.client.download("art_k3m9x2q7", Path(tmp) / "mine.pdb")
            self.assertEqual(named.name, "mine.pdb")

    def test_key_is_never_sent_to_another_host(self):
        with self.assertRaises(ValueError):
            self.client.download("https://example.com/api/v1/files/art_k3m9x2q7")

    def test_threads(self):
        self.assertEqual(self.client.threads()["data"], [])


class HelperTest(unittest.TestCase):
    def test_sse(self):
        lines = [b"id: 4\n", b"event: text.delta\n", b'data: {"text": "a"}\n', b"\n", b": ping\n", b"\n", b"event: run\n", b'data: {"status": "completed"}\n', b"\n"]
        events = list(_parse_sse(lines))
        self.assertEqual([(e.id, e.event) for e in events], [(4, "text.delta"), (-1, "run")])

    def test_filenames(self):
        self.assertEqual(_filename('attachment; filename="a b.pdb"'), "a b.pdb")
        self.assertEqual(_filename("attachment; filename*=UTF-8''r%C3%A9sum%C3%A9.csv"), "résumé.csv")
        self.assertIsNone(_filename(None))
        self.assertEqual(_safe_name("../../etc/passwd"), "passwd")
        self.assertEqual(_safe_name(".."), "download")

    def test_inputs_are_typed_by_the_model(self):
        fields = ESMFOLD["inputs"]
        self.assertEqual(cli.parse_inputs(["sequence=1234", "recycles=3"], fields), {"sequence": "1234", "recycles": 3})
        self.assertEqual(cli.parse_inputs(["sequence=A=B"], fields), {"sequence": "A=B"})
        for bad in (["recycles=3"], ["sequence=MK", "nope=1"], ["sequence=MK", "recycles=many"], ["sequence=MK", "image=@x.png"], ["sequence"]):
            with self.assertRaises(SystemExit):
                cli.parse_inputs(bad, fields)

    def test_input_from_a_file(self):
        with tempfile.NamedTemporaryFile("w", suffix=".fasta", delete=False) as fh:
            fh.write("MKTAYIAK")
        self.assertEqual(cli.parse_inputs([f"sequence=@{fh.name}"], ESMFOLD["inputs"]), {"sequence": "MKTAYIAK"})


class CliTest(unittest.TestCase):
    def setUp(self):
        self.server = Server()
        self.addCleanup(self.server.close)
        for patcher in (mock.patch("time.sleep", lambda *_: None), mock.patch.dict("os.environ", {"COROLLARY_API_KEY": KEY, "COROLLARY_BASE_URL": self.server.base})):
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_me(self):
        code, out, _ = self.run_cli("me")
        self.assertEqual(code, 0)
        self.assertIn("28,410 credits available", out)

    def test_describe(self):
        code, out, _ = self.run_cli("describe", "esmfold2")
        self.assertEqual(code, 0)
        self.assertIn("sequence  (sequence, required)", out)

    def test_run_saves_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out, err = self.run_cli("run", "esmfold2", "sequence=MKT", "-o", tmp)
            self.assertEqual(code, 0)
            self.assertIn("mean_plddt: 71.2", out)
            self.assertTrue((Path(tmp) / "pdb.pdb").read_text().startswith("ATOM"))
            self.assertEqual(json.loads((Path(tmp) / "outputs.json").read_text())["mean_plddt"], 71.2)

    def test_failed_run_exits_nonzero(self):
        code, _, err = self.run_cli("run", "esmfold2", "sequence=BROKEN")
        self.assertEqual(code, 1)
        self.assertIn("could not fold", err)

    def test_ask_streams_the_answer_and_saves_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out, err = self.run_cli("ask", "Fold this", "-o", tmp)
            self.assertEqual(code, 0)
            self.assertIn("Folded.", out)
            self.assertIn("fold_protein", err)
            self.assertTrue((Path(tmp) / "query.pdb").exists())

    def test_api_error_is_reported(self):
        code, _, err = self.run_cli("describe", "nope")
        self.assertEqual(code, 1)
        self.assertIn("not_found", err)


if __name__ == "__main__":
    unittest.main()
