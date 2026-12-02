"""Fold one protein with ESMFold and save what comes back.

    export COROLLARY_API_KEY=cor_sk_…
    python examples/fold_protein.py MKTAYIAKQRQISFVKSHFSRQLEERLGLIEVQ
"""

import json
import sys
from pathlib import Path

from corollary import Corollary

sequence = sys.argv[1] if len(sys.argv) > 1 else "MKTAYIAKQRQISFVKSHFSRQLEERLGLIEVQ"
client = Corollary()

# What does the model take, and what does it return?
model = client.model("esmfold2")
print(model["name"], "takes", [f["name"] for f in model["inputs"]], "and returns", [f["name"] for f in model["outputs"]])

run = client.run_model("esmfold2", sequence=sequence)
if run["status"] != "succeeded":
    raise SystemExit(f"{run['status']}: {run['error']}")

out = Path("fold")
out.mkdir(exist_ok=True)
for name, value in run["outputs"].items():
    if isinstance(value, str) and len(value) > 200:      # a structure, as text
        (out / f"{name}.pdb").write_text(value)
        print(f"{name}: saved to {out / (name + '.pdb')}")
    else:
        print(f"{name}: {json.dumps(value)[:120]}")
(out / "outputs.json").write_text(json.dumps(run["outputs"], indent=2))
