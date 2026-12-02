"""Fold every sequence in a FASTA file and write a table of confidences.

    export COROLLARY_API_KEY=cor_sk_…
    python examples/fold_fasta.py proteins.fasta

Writes folds/<name>.json for each sequence and folds/summary.csv. Each fold
spends credits, so check `corollary me` before a large file.
"""

import csv
import json
import re
import sys
from pathlib import Path

from corollary import Corollary, CorollaryError


def read_fasta(path):
    name, parts = None, []
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if line.startswith(">"):
            if name:
                yield name, "".join(parts)
            name, parts = line[1:].split()[0] if line[1:].split() else "sequence", []
        elif line:
            parts.append(line)
    if name:
        yield name, "".join(parts)


if len(sys.argv) != 2:
    raise SystemExit(__doc__)

client = Corollary()
out = Path("folds")
out.mkdir(exist_ok=True)

with (out / "summary.csv").open("w", newline="") as fh:
    table = csv.writer(fh)
    table.writerow(["name", "residues", "status", "mean_plddt", "error"])
    for name, sequence in read_fasta(sys.argv[1]):
        try:
            run = client.run_model("esmfold2", sequence=sequence)
        except CorollaryError as err:
            if err.type in ("insufficient_credits", "budget_exceeded"):
                raise SystemExit(f"Stopped at {name}: {err.message}")
            run = {"status": "refused", "outputs": None, "error": err.message}
        outputs = run.get("outputs") or {}
        table.writerow([name, len(sequence), run["status"], outputs.get("mean_plddt", ""), run.get("error") or ""])
        fh.flush()
        (out / f"{re.sub(r'[^A-Za-z0-9._-]', '_', name)}.json").write_text(json.dumps(run, indent=2))
        print(name, run["status"], outputs.get("mean_plddt", ""))
