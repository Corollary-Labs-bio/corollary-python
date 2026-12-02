# corollary-python

Run open scientific AI models and ask [Corollary](https://corollary-labs.com/?utm_source=github&utm_medium=corollary-python)'s research agent from Python or a terminal.

Corollary is an AI research agent for scientific discovery. You ask a question in plain language; it runs the models, the analysis and the database queries, and returns an answer with its sources. This package is a small client for its [developer API](https://corollary-labs.com/developers): one file, standard library only, no dependencies.

```bash
pip install git+https://github.com/Corollary-Labs-bio/corollary-python
export COROLLARY_API_KEY=cor_sk_…   # make one at https://corollary-labs.com/developers/keys
```

A free account includes monthly credits, and the API spends the same balance as the app.

## From a terminal

```bash
corollary me                                   # plan and credits left
corollary describe esmfold2                    # what a model takes and returns
corollary run esmfold2 sequence=MKTAYIAKQRQISFVKSHFSRQLEERLGLIEVQ -o fold/
corollary run esmfold2 sequence=@protein.fasta -o fold/     # read an input from a file

corollary ask "Fold this sequence and report its pLDDT: MKTAYIAKQRQISFVKSHFSRQ" -o results/
corollary ask "Now compare it with the AlphaFold DB entry for P0A7Y4" --thread <thread id>
```

`corollary run` runs one model directly. `corollary ask` puts a question to the agent, prints the answer as it is written, and with `-o` saves every file the run made: structures, figures, tables.

The model id is the last part of the model's page URL: `corollary-labs.com/models/esmfold2` is `esmfold2`. The models that run are listed, by task and with their licences, in [awesome-ai-for-science](https://github.com/Corollary-Labs-bio/awesome-ai-for-science).

Before large or costly work the agent stops and asks you to approve a plan or choose between routes. The command then prints the question and exits with status 3; answer with `corollary respond <run id> '{"approved": true}'`. For unattended work, `corollary ask --auto …` approves plans for you so the run never stops.

## From Python

Run a model:

```python
from corollary import Corollary

client = Corollary()   # reads COROLLARY_API_KEY

run = client.run_model("esmfold2", sequence="MKTAYIAKQRQISFVKSHFSRQLEERLGLIEVQ")
print(run["status"], run["outputs"]["mean_plddt"])
```

Fast models answer at once and long ones are polled until they finish; either way `run_model` returns the finished run. `client.model("esmfold2")` lists the inputs a model takes and the outputs it returns.

Ask the agent, and keep the files:

```python
run = client.ask("Dock aspirin into COX-2 (PDB 5F19) and summarise the best pose.", approvals="auto")

print(run["output"]["text"])               # the answer, as Markdown
for path in client.download_all(run, "results"):
    print("saved", path)
```

Follow a run as it happens:

```python
run = client.ask("Which open models can design a binder for PD-L1, and what do their licences allow?", wait=False)
final = client.stream(run["id"], on_text=lambda text: print(text, end="", flush=True))
```

Answer the agent's questions yourself, instead of `approvals="auto"`:

```python
run = client.ask("Run a virtual screen of these 200 SMILES against EGFR …")
while run["status"] == "requires_action":
    action = run["required_action"]            # {"call_id", "tool", "input"}
    print(action["tool"], action["input"])
    run = client.respond(run["id"], {"approved": True})
```

The answer shapes for each kind of question are in the [research runs guide](https://corollary-labs.com/developers/docs/runs-guide).

## What is in the client

| Method | What it does |
|---|---|
| `me()` | Plan and credits. Free to call. |
| `model(id)` | A model's inputs and outputs. |
| `run_model(id, inputs, **more_inputs)` | Run one model; waits for long runs unless `wait=False`. |
| `model_run(id)` · `wait_for_model_run(run)` | Read or wait for a long model run. |
| `ask(input, thread_id=, approvals=, timezone=)` | Start a research run; waits until it stops unless `wait=False`. |
| `run(id)` · `wait_for_run(run)` | Read or wait for a research run. |
| `events(id)` · `stream(id, on_text=, on_tool=)` | Follow a run as server-sent events, reconnecting as needed. |
| `respond(id, answer)` | Answer a question; returns the run that carries on. |
| `cancel(id)` | Stop a run. |
| `threads()` · `thread(id)` · `delete_thread(id)` | Conversations. |
| `download(file, dest)` · `download_all(run, dest)` | Save the files a run made. |

Methods return the API's own JSON as dictionaries, so the [API reference](https://corollary-labs.com/developers/docs/runs) describes exactly what you get. A refused request raises `CorollaryError` with `.status`, `.type` and `.message`; branch on `.type` (`insufficient_credits`, `rate_limited`, `not_found`, …). Rate limits and brief outages are retried for you, and research runs are sent with an idempotency key so a retry never starts a second run.

A model run that fails is returned with `status: "failed"` and its `error`, not raised: check `run["status"]`.

## Examples

| File | What it shows |
|---|---|
| [`examples/fold_protein.py`](examples/fold_protein.py) | Describe a model, run it, save its outputs |
| [`examples/fold_fasta.py`](examples/fold_fasta.py) | Fold every sequence in a FASTA file and write a confidence table |
| [`examples/ask_agent.py`](examples/ask_agent.py) | Ask the agent, stream the answer, answer its questions at the prompt, save the files |
| [`examples/curl.sh`](examples/curl.sh) | The same calls with curl |
| [`examples/node.mjs`](examples/node.mjs) | The same calls from Node, with no dependencies |

## Good to know

- Use the key from servers, notebooks and pipelines, never from a browser. Revoke one at [developers/keys](https://corollary-labs.com/developers/keys) the moment it may have leaked.
- Files a run makes are kept for thirty days.
- Corollary is a non-commercial research demonstrator, free to use and provided without warranty. It is not for clinical, diagnostic or safety-critical decisions. Each model keeps its own licence, shown on its page.
- Your AI assistant can search the same catalogue with no key over MCP: see [corollary-mcp](https://github.com/Corollary-Labs-bio/corollary-mcp).

## Development

```bash
python -m unittest discover -s tests    # no key and no network needed
```

MIT licence.
