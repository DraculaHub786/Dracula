# Local Model Integration Contract (`dracula-local`)

Dracula supports plugging in a local model server (`llama.cpp` server, `Ollama`, `LM Studio`,
or any local OpenAI-compatible HTTP endpoint) without modifying the orchestrator.

## 1. Capability Contract (`src/dracula/providers/local.py`)

`LocalModelCapabilities` declares:
- `tool_calling`: `bool` — whether the loaded model outputs OpenAI-compatible function calls reliably.
- `json_mode`: `bool` — whether `response_format={"type":"json_object"}` is supported cleanly.
- `ctx`: `int` — effective context window tokens (used to size history trimming).
- `modalities`: `tuple[str, ...]` — e.g. `["text"]` or `["text", "vision"]`.
- `tasks`: `tuple[str, ...]` — task classes explicitly owned by this local model (`intent`, `stt`, `wake_verify`, `summarise`, `chat`).

**Default:** `tasks=[]` so zero traffic shifts away from verified providers until a model is explicitly enabled and benchmarked.

## 2. How to Add a Local Server

1. Start an OpenAI-compatible endpoint (e.g. `llama-server -m model.gguf --port 8080`).
2. Add or configure a custom provider / `dracula-local` endpoint in **Settings -> Keys / Providers** (`http://127.0.0.1:8080/v1`), or pin `lmstudio`/`ollama` in `routing`.
3. Set capability `tasks` once verified against the acceptance bar below.

## 3. Acceptance Bar & Benchmarking

Before claiming a local model (7B–14B quantized GGUF/MLX) owns a task class:
1. Run `scripts/model_sweep.py` / `dracula.eval.harness` on the English & Hindi golden packs.
2. **English task success bar:** >= 80% end-to-end tool/intent accuracy on `eval/manifest.yaml` (cloud Gemini baseline = 100% EN / 100% HI intent).
3. **Tool-call latency target:** < 5.0 s end-to-end for structured tool calls (`chat`/`intent` first token <= 2.5 s; `summarise` <= 10 s).
4. **Memory budget:** peak VRAM + RSS fits within machine RAM leaving >= 2 GB free for OS + browser/UIA helpers.
5. **Known limits of 7B–14B quantized local models:** multi-step argument JSON repairs, Hinglish Devanagari/Latin code-switching, and ambiguous long tool schemas fall below cloud baselines; `ModelLadder` only escalates a task class to local once that class passes the bar above (`tasks=[]` by default).
