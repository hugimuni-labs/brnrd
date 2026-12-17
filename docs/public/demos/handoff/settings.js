// Small first-party panel. No cookies, profile mirroring, URL setup, or OAuth.
export const SETUP_KEY = "brnrd-handoff-router-v1";
export const TRY_FREE_KEY = "brnrd-handoff-try-free-v1";
export const OTARI = "https://api.otari.ai/api/v1";
export const EU_OTARI = "https://eu.api.otari.ai/api/v1";
export const MODEL = "alibaba/qwen3.8-flash";
// The "Try it free" relay: a server on brnrd.dev that forwards this one model
// with the site's key. The browser sends no Authorization header to it.
export const RELAY_URL = "https://brnrd.dev/v1/demos/handoff/relay";
export function readSetup() {
  return JSON.parse(sessionStorage.getItem(SETUP_KEY) || "null");
}
export function readTryFree() {
  return sessionStorage.getItem(TRY_FREE_KEY) === "1";
}
export function saveTryFree() {
  forgetSetup();
  sessionStorage.setItem(TRY_FREE_KEY, "1");
}
export function forgetTryFree() {
  sessionStorage.removeItem(TRY_FREE_KEY);
}
export function saveSetup({ key, router, model, maxTokens }) {
  key = String(key || "").trim();
  if (!key) throw new Error("Paste a visitor key, or choose scripted replay.");
  const url = new URL(
    router || (key.startsWith("otk_v1_eu_") ? EU_OTARI : OTARI),
  );
  const local = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
  if (url.protocol !== "https:" && !(url.protocol === "http:" && local))
    throw new Error(
      "Router requires HTTPS (loopback HTTP is allowed for testing).",
    );
  if (url.href.includes(key) || url.href.includes(encodeURIComponent(key)))
    throw new Error("The key must not appear in the router URL.");
  if (url.username || url.password || url.search || url.hash)
    throw new Error("Router must not contain credentials, query or fragment.");
  if (url.origin === location.origin)
    throw new Error("Choose a direct router, not this site.");
  if (
    !model?.trim() ||
    !Number.isInteger(maxTokens) ||
    maxTokens < 128 ||
    maxTokens > 4096
  )
    throw new Error("Enter a model and max_tokens from 128 to 4096.");
  if (
    key.startsWith("otk_") &&
    url.href.replace(/\/$/, "") !==
      (key.startsWith("otk_v1_eu_") ? EU_OTARI : OTARI)
  )
    throw new Error("Otari key region and /api/v1 router must match.");
  const setup = {
    key,
    router: url.href.replace(/\/$/, ""),
    model: model.trim(),
    maxTokens,
  };
  forgetTryFree();
  sessionStorage.setItem(SETUP_KEY, JSON.stringify(setup));
  return setup;
}
export function forgetSetup() {
  sessionStorage.removeItem(SETUP_KEY);
}
// Providers can echo secrets in errors or generated text. Redact before any
// trace, tool dispatch, save or DOM output. The key itself remains only in setup.
export function withoutKey(value, key) {
  if (!key) return value;
  const encoded = JSON.stringify(value);
  return JSON.parse(
    encoded
      .split(JSON.stringify(key).slice(1, -1))
      .join("[credential redacted]"),
  );
}

// Hold only a suffix that could be the start of a key spanning SSE chunks.
export function redactedStream(key, emit) {
  let pending = "";
  return (chunk, done = false) => {
    pending += chunk;
    pending = key ? pending.split(key).join("[credential redacted]") : pending;
    let held = 0;
    if (key && !done) {
      for (let n = 1; n < key.length && n <= pending.length; n++)
        if (pending.endsWith(key.slice(0, n))) held = n;
    }
    const ready = pending.slice(0, pending.length - held);
    pending = pending.slice(pending.length - held);
    if (ready) emit(ready);
  };
}
// Default output budget per model: the flash model needs 2048 to finish its
// save_handoff tool call; the smaller models stay at the 1024 default.
export function defaultMaxTokens(model) {
  return String(model || "").trim() === "alibaba/qwen3.8-flash" ? 2048 : 1024;
}
