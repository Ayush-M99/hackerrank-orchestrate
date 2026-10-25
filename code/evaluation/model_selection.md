# Model selection — NVIDIA build hosted endpoints (smoke test, 2026-10-25)

All calls through `https://integrate.api.nvidia.com/v1/chat/completions` (OpenAI-compatible) with one
account key injected by the environment's network secret. Test prompts are fixed and tiny:

- **Tool calling:** "What was the state of account_5762 at 2026-09-27T13:00:00Z? Use the tool." with one
  `get_resource_state(resource_id, audit_at)` function. Pass = a correct tool call with both arguments.
- **Vision:** `backup_restore_console_20260429.png` — list every resource id with its row email. Pass =
  `backup_9287` paired with `areed1433@gmail.com` (the subject's record) among the rows.
- **Document parsing:** same screenshot through `markdown_bbox`. Pass = structured output containing the row.

| Model | Role tested | Result | Latency | Notes |
|---|---|---|---|---|
| `nvidia/nemotron-3-ultra-550b-a55b` | agent (tool calling) | PASS | 3.3 s | NVIDIA flagship; chosen agent |
| `openai/gpt-oss-20b` | agent (tool calling) | PASS | 2.0 s | fastest; fallback agent |
| `nvidia/nemotron-3.5-lightning-30b-a3b` | intent / tool calling | PASS | 9.0 s | reasoning model; chosen for intent |
| `z-ai/glm-5.3` | agent (tool calling) | PASS | 6.6 s | comparison row |
| `minimaxai/minimax-m3.1-flash` | agent (tool calling) | PASS | 2.7 s | comparison row |
| `stepfun-ai/step-5-preview` | agent (tool calling) | PASS | 14.2 s | comparison row |
| `nvidia/nemotron-3.5-super-vl-120b-a12b` | vision | PASS | 6.2 s | all four archive rows with correct emails; chosen VLM |
| `nvidia/nemotron-parse` | document parsing | PASS | 6.3 s | 27 layout elements (Table, Section-header, Caption…); table rows intact; chosen parser |
| `nvidia/nemotron-3-super-120b-a12b` | agent | 404 | — | listed, but not enabled for this account |
| `moonshotai/kimi-k2.6` | agent | 404 | — | not enabled for this account |
| `nvidia/nemotron-nano-3-30b-a3b` | agent | 404 | — | not enabled for this account |
| `nvidia/nemotron-parse-2.0` | document parsing | 400 | — | endpoint rejects named tool choice (server-side tool-parser config) |
| `meta/llama-3.2-90b-vision-instruct`, `z-ai/glm-5.3-flash`, `deepseek-ai/deepseek-v4.1-flash` | various | 502 | ~30 s | upstream unavailable at test time |
| `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` | agent | 503 | — | worker request limit (rate limiting) |

Lessons: the public model list says what exists, not what an account can call — every model is
smoke-tested before use; transient 502/503s mean the client needs retries, backoff and a response cache.
