"""Ask the research agent, watch it work, answer its questions, keep the files.

    export COROLLARY_API_KEY=cor_sk_…
    python examples/ask_agent.py "Fold this sequence and report its pLDDT: MKTAYIAKQRQISFVKSHFSRQ"
"""

import json
import sys

from corollary import Corollary

question = " ".join(sys.argv[1:]) or "Fold this sequence and report its pLDDT: MKTAYIAKQRQISFVKSHFSRQ"
client = Corollary()


def show_tool(event):
    if event.event == "tool.started":
        print(f"\n  → {event.data['tool']}", file=sys.stderr)


run = client.ask(question, wait=False)
while True:
    run = client.stream(run["id"], on_text=lambda text: print(text, end="", flush=True), on_tool=show_tool)
    if run["status"] != "requires_action":
        break
    # The agent stopped for a decision: a plan to approve, or a choice between routes.
    action = run["required_action"]
    print(f"\n\nThe agent asks ({action['tool']}):\n{json.dumps(action['input'], indent=2)}")
    if action["tool"] == "ask_choice":
        answer = json.loads(input('Your answer as JSON, e.g. {"decision": "chosen", "chosen": ["<option id>"]}: '))
    else:
        answer = {"approved": input("Approve? [y/N] ").strip().lower().startswith("y")}
    run = client.respond(run["id"], answer, call_id=action["call_id"], wait=False)

print(f"\n\n{run['status']} · thread {run['thread_id']}")
for path in client.download_all(run, "results"):
    print("saved", path)
