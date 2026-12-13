# Reference runtime patches

Base: `cognizant-ai-labs/agentic-web` at `c664b0f2a7b8bb9a7d2a82468dfe474c4725001a`, Apache 2.0. Upstream headers, licence and README are retained. The local adapter owns policy; it does not replace the agent interpreter.

- `runtime/engine.js`: `_compile` accepts `validatedText` so the strict host preflight and reference parser execute the same fetched bytes. Published links fetch refuses redirects, omits cookies and has a 10-second timeout.
- `runtime/remote.js`: manifest/text fetches refuse redirects, omit cookies and have 10-second timeouts. Redirects are rejected rather than contacting a newly unapproved origin.

Every other copied file is byte-identical to the lock's upstream SHA-256. Optional UI/BYOK/OAuth/LangChain code is not copied. The engine still contains an optional dynamic import for the absent LangChain bundle; the adapter never enables it. Coded tools are rejected by policy before dispatch, so the copied worker is unused. Keeping the sandbox code preserves the reference import closure, not a claim that its serving CSP is configured.
