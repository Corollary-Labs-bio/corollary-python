// The API from Node 18+, with no dependencies.
//   COROLLARY_API_KEY=cor_sk_… node examples/node.mjs
const BASE = "https://corollary-labs.com/api/v1";
const H = { Authorization: `Bearer ${process.env.COROLLARY_API_KEY}`, "Content-Type": "application/json" };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function api(path, init = {}) {
  const res = await fetch(path.startsWith("http") ? path : `${BASE}${path}`, { ...init, headers: H });
  const body = await res.json();
  if (body?.error?.type) throw new Error(`${body.error.type}: ${body.error.message}`);
  return body;
}

// Run one model. A long run answers with a poll_url: read it until it is done.
let fold = await api("/models/esmfold2/runs", {
  method: "POST",
  body: JSON.stringify({ inputs: { sequence: "MKTAYIAKQRQISFVKSHFSRQLEERLGLIEVQ" } }),
});
while (fold.status === "running") {
  await sleep(5000);
  fold = await api(fold.poll_url);
}
console.log(fold.status, Object.keys(fold.outputs ?? {}));

// Ask the research agent and wait for the answer.
let run = await api("/runs", {
  method: "POST",
  body: JSON.stringify({ input: "What does a mean pLDDT of 62 tell me about this fold?", approvals: "auto" }),
});
while (run.status === "running" || run.status === "cancelling") {
  await sleep(3000);
  run = await api(`/runs/${run.id}`);
}
console.log(run.output.text);
