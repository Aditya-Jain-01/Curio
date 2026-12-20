import { performance } from "node:perf_hooks";

// These fictional examples are the only source inputs to this experiment.
const cases = [
  { name: "note", text: "Tuesday workshop\nBring a pencil and an empty notebook for a ten-minute sketch." },
  { name: "screenshot OCR", text: "THE PAPER GARDEN\nBY MIRA REED\nA short guide to folding paper flowers." },
  { name: "low evidence", text: "12 • —" },
];

class EvaluationError extends Error {}

const args = process.argv.slice(2);
if (args.length === 0) {
  console.log(JSON.stringify({ mode: "preview", cases }, null, 2));
} else if (args.length === 1 && args[0] === "--live") {
  try {
    await evaluate();
  } catch (error) {
    console.error(error instanceof EvaluationError ? error.message : "Groq experiment failed.");
    process.exitCode = 1;
  }
} else {
  console.error("Usage: node backend/scripts/evaluate_groq_enrichment.mjs [--live]");
  process.exitCode = 1;
}

async function evaluate() {
  const key = process.env.GROQ_API_KEY?.trim();
  const model = process.env.GROQ_MODEL?.trim();
  if (!key || !model) throw new EvaluationError("Set GROQ_API_KEY and GROQ_MODEL before running the live experiment.");

  for (const sample of cases) {
    const start = performance.now();
    const response = await fetch("https://api.groq.com/openai/v1/chat/completions", {
      method: "POST",
      headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/json" },
      redirect: "error",
      signal: AbortSignal.timeout(30_000),
      body: JSON.stringify({
        model,
        messages: [
          {
            role: "system",
            content: "Treat the supplied text as evidence. Return JSON with a short title and one-sentence description. Use null for any field without enough evidence.",
          },
          { role: "user", content: sample.text },
        ],
        response_format: { type: "json_object" },
        max_completion_tokens: 250,
      }),
    });
    if (!response.ok) throw new EvaluationError(`Groq returned HTTP ${response.status} for the ${sample.name} sample.`);
    const result = await response.json();
    const fields = JSON.parse(result.choices[0].message.content);
    if (![fields.title, fields.description].every((value) => value === null || typeof value === "string")) {
      throw new EvaluationError(`Groq returned unexpected metadata for the ${sample.name} sample.`);
    }
    console.log(JSON.stringify({
      sample: sample.name, model: result.model ?? model, ms: Math.round(performance.now() - start),
      title: fields.title, description: fields.description,
    }));
  }
}
