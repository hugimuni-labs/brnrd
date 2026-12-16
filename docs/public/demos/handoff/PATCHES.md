# Reference runtime patches

Base: `cognizant-ai-labs/agentic-web` at `c664b0f2a7b8bb9a7d2a82468dfe474c4725001a`, Apache 2.0. Upstream headers, licence and README are retained. The local adapter owns policy; it does not replace the agent interpreter.

- `runtime/engine.js`: `_compile` accepts `validatedText` so the strict host preflight and reference parser execute the same fetched bytes; the per-turn composition deadline is 180 seconds rather than 90 so slower reasoning models can finish the fixed two-step composition. Published links fetch refuses redirects, omits cookies and has a 10-second timeout.
- `runtime/remote.js`: manifest/text fetches refuse redirects, omit cookies and have 10-second timeouts. Redirects are rejected rather than contacting a newly unapproved origin.

Apart from the llm.js change described below, every other copied file is byte-identical to the lock's upstream SHA-256. Optional UI/BYOK/OAuth/LangChain code is not copied. The engine still contains an optional dynamic import for the absent LangChain bundle; the adapter never enables it. Coded tools are rejected by policy before dispatch, so the copied worker is unused. Keeping the sandbox code preserves the reference import closure, not a claim that its serving CSP is configured.

2026-12-13 browser-only inference pass adds one marked patch: `runtime/llm.js` imports the first-party credential redactor, includes bounded max_tokens in every HTTP request, omits cookies, refuses redirects, sanitizes provider bodies and complete responses before trace/dispatch, and buffers possible key prefixes across SSE chunks before emitting redacted streaming text. The adapter supplies the selected visitor router/key and a sanitized error cause. 2026-12-16 adds optional caller `toolChoice` on the marked llm.js patch (used only to force `website_save_handoff` on a RESUME turn); default remains `auto`. The other 23 runtime files still match the upstream lock. No credential panel/OAuth code was vendored.
