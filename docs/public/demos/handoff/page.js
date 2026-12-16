import {
  readSetup,
  saveSetup,
  forgetSetup,
  readTryFree,
  saveTryFree,
  forgetTryFree,
  withoutKey,
  defaultMaxTokens,
  EU_OTARI,
  OTARI,
  MODEL,
  RELAY_URL,
} from "./settings.js";
import { ActionRegistry } from "./runtime/actions.js";
import { registerActions } from "./actions.js";
import {
  HandoffEngine,
  storedState,
  markdown,
  OUTCOME,
  STATE_KEY,
  BUDGET_KEY,
} from "./adapter.js";
import { reviewActions } from "./runtime/action-transport.js";
const $ = (id) => document.getElementById(id);
let engine;
let setup = readSetup();
const tryFree = readTryFree() && !setup;
const VISITOR_KEY = "brnrd-handoff-visitor-v1";
const RUN_KEY = "brnrd-handoff-run-v1";
function opaqueId(storage, name) {
  let id = storage.getItem(name);
  if (!id || !/^[A-Za-z0-9_-]{8,64}$/.test(id)) {
    id = crypto.randomUUID();
    storage.setItem(name, id);
  }
  return id;
}
const harness =
  new URLSearchParams(location.search).get("harness") === "1" &&
  ["127.0.0.1", "localhost"].includes(location.hostname);
const isReplay = () => !setup && !harness && !tryFree;
const prefix = () =>
  isReplay()
    ? "SCRIPTED REPLAY · "
    : harness
      ? "LOCAL TEST DOUBLE · "
      : tryFree
        ? "TRY IT FREE · shared relay · "
        : "";
function render() {
  const state = storedState();
  $("continuity").hidden = !state;
  $("start").hidden = !!state;
  if (state) {
    $("question").textContent =
      (isReplay() && state.testDouble ? "SCRIPTED REPLAY · " : "") +
      (state.capsule.question || "The missing decision is answered.");
    $("summary").textContent =
      (state.testDouble ? "SCRIPTED REPLAY · " : "") + state.capsule.summary;
    $("sources").replaceChildren(
      ...state.capsule.sources.map((source) => {
        const li = document.createElement("li");
        li.textContent = source;
        return li;
      }),
    );
    $("answer-form").hidden = !state.capsule.question;
    $("answered").textContent = state.capsule.answer
      ? `Your answer: ${state.capsule.answer}`
      : "";
  }
  if (engine)
    $("call-count").textContent =
      `Inference-shaped calls: ${engine.inference.calls}/${engine.inference.limit || 12} across this local run. ${engine.mode === "real" ? "Visitor router; model output." : engine.mode === "funded" ? "Shared free relay; model output." : "Scripted output, not a model answer."}`;
}
export function consent(info) {
  return new Promise((resolve) => {
    const dialog = document.createElement("dialog");
    const title = document.createElement("h2");
    title.textContent = "Read public client constraints?";
    const text = document.createElement("p");
    text.textContent = `Destination: ${info.peerOrigin}. Purpose: ${info.requestText}. This loads a public graph and runs it here with the caller’s inference route. No private context is forwarded.`;
    const yes = document.createElement("button");
    yes.textContent = "Allow this contact";
    const no = document.createElement("button");
    no.textContent = "Decline contact";
    const finish = (value) => {
      dialog.close();
      dialog.remove();
      resolve(value);
    };
    yes.onclick = () => finish("allow");
    no.onclick = () => finish("decline");
    dialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      finish("decline");
    });
    dialog.append(title, text, yes, no);
    document.body.append(dialog);
    dialog.showModal();
  });
}
async function run(text) {
  $("start").disabled = true;
  $("clear").disabled = true;
  $("answer-form").querySelector("button").disabled = true;
  $("status").textContent = prefix() + "Running…";
  try {
    if (isReplay() && storedState()?.testDouble === false)
      throw new Error(
        "Re-enter your visitor key to resume the saved real handoff.",
      );
    const result = isReplay()
      ? await replay(text)
      : await engine.runTurn(withoutKey(text, setup?.key));
    $("status").textContent = prefix() + result.text;
  } catch (error) {
    $("status").textContent =
      `Stopped: ${withoutKey(error.message, setup?.key)}`;
  } finally {
    render();
    $("start").disabled = false;
    $("clear").disabled = false;
    $("answer-form").querySelector("button").disabled = false;
  }
}
$("start").onclick = () => run(OUTCOME);
$("answer-form").onsubmit = (event) => {
  event.preventDefault();
  run(
    `RESUME:${JSON.stringify({ capsule: storedState().capsule, answer: $("answer").value })}`,
  );
};
$("export").onclick = () => {
  const url = URL.createObjectURL(
    new Blob([markdown(storedState())], { type: "text/markdown" }),
  );
  const a = document.createElement("a");
  a.href = url;
  a.download = "client-brief-handoff.md";
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};
$("clear").onclick = () => {
  localStorage.removeItem(STATE_KEY);
  localStorage.removeItem(BUDGET_KEY);
  localStorage.removeItem(RUN_KEY);
  location.reload();
};
window.addEventListener("handoff-saved", render);
async function replay(text) {
  const resumed = text.startsWith("RESUME:") ? JSON.parse(text.slice(7)) : null;
  const capsule = resumed
    ? { ...resumed.capsule, question: "", answer: resumed.answer }
    : {
        outcome: OUTCOME,
        summary:
          "Scripted fixture: three-page portfolio, EUR 1,200 ceiling; content approver missing. No peer was contacted.",
        question: "Who can approve the final content before launch?",
        answer: "",
        sources: [
          new URL("brief.md", import.meta.url).href +
            " lines 3–7 (scripted fixture, not freshly read)",
        ],
      };
  const action = engine.actions
    .catalog({ base: engine.base, network: "handoff" })
    .find((a) => a.name === "save_handoff");
  const plan = engine.actions.prepare({
    kind: "action",
    action: action.ref,
    arguments: capsule,
  });
  const receipts = await engine.actions.execute(
    plan,
    (items) => reviewActions(items, "Save this scripted replay?"),
    crypto.randomUUID(),
  );
  return {
    text: receipts
      ? "Scripted replay saved locally. No model or peer was contacted."
      : "Scripted replay cancelled; nothing saved.",
  };
}
$("settings-form").onsubmit = (event) => {
  event.preventDefault();
  try {
    saveSetup({
      key: $("api-key").value,
      router: $("router").value,
      model: $("model").value,
      maxTokens: Number($("max-tokens").value),
    });
    if (storedState()?.testDouble !== false) {
      localStorage.removeItem(STATE_KEY);
      localStorage.removeItem(BUDGET_KEY);
    }
    location.href = location.pathname;
  } catch (error) {
    $("settings-status").textContent = withoutKey(
      error.message,
      $("api-key").value,
    );
  }
};
let lastModelDefault = defaultMaxTokens($("model").value);
$("model").addEventListener("input", () => {
  const nextDefault = defaultMaxTokens($("model").value);
  if ($("max-tokens").value === String(lastModelDefault))
    $("max-tokens").value = String(nextDefault);
  lastModelDefault = nextDefault;
});
$("api-key").addEventListener("input", () => {
  if ($("api-key").value.startsWith("otk_"))
    $("router").value = $("api-key").value.startsWith("otk_v1_eu_")
      ? EU_OTARI
      : OTARI;
});
$("replay-mode").onclick = () => {
  forgetSetup();
  forgetTryFree();
  localStorage.removeItem(STATE_KEY);
  localStorage.removeItem(BUDGET_KEY);
  localStorage.removeItem(RUN_KEY);
  location.href = location.pathname;
};
$("try-free").onclick = () => {
  saveTryFree();
  localStorage.removeItem(STATE_KEY);
  localStorage.removeItem(BUDGET_KEY);
  localStorage.removeItem(RUN_KEY);
  location.href = location.pathname;
};
try {
  render();
  if (isReplay()) {
    engine = {
      mode: "replay",
      inference: { calls: 0 },
      base: new URL("./", import.meta.url).href.replace(/\/$/, ""),
      actions: new ActionRegistry(),
    };
    registerActions({
      register: (definition) =>
        engine.actions.register(
          { base: engine.base, network: "handoff" },
          definition,
        ),
    });
  } else {
    if (harness) {
      const status = await fetch("/api/demos/handoff/status").then((r) =>
        r.json(),
      );
      if (!status.testDouble) throw new Error("Local harness unavailable.");
    }
    engine = new HandoffEngine({
      originUrl: new URL("./", import.meta.url).href.replace(/\/$/, ""),
      mode: harness ? "harness" : tryFree ? "funded" : "real",
      setup: harness || tryFree ? undefined : setup,
      relayUrl: RELAY_URL,
      model: MODEL,
      visitorId: opaqueId(localStorage, VISITOR_KEY),
      runId: opaqueId(localStorage, RUN_KEY),
    });
    engine.onAnswerDelta = (text) => {
      $("status").textContent += withoutKey(text, setup?.key);
    };
    engine.onConsent = consent;
    engine.onActionConfirm = (items) =>
      reviewActions(items, "Save this handoff in this browser?");
    engine.trace.addEventListener("event", () => {
      $("trace").textContent = JSON.stringify(engine.trace.export(), null, 2);
      render();
    });
  }
  window.handoff = { engine };
  if (engine.loadTop) await engine.loadTop();
  $("mode-label").textContent = isReplay()
    ? "SCRIPTED REPLAY · not a model answer"
    : harness
      ? "LOCAL TEST DOUBLE · not a model answer"
      : tryFree
        ? "TRY IT FREE · shared relay · model output"
        : "VISITOR ROUTER · real inference mode";
  $("mode-detail").textContent = isReplay()
    ? "Scripted fixture, no model or peer contact."
    : harness
      ? "Local integration stub, not a model answer."
      : tryFree
        ? "No key needed: this page calls the shared free relay at brnrd.dev (12 calls per run, a few runs per visitor per day, a daily server-side budget). Peer graphs cannot replace it."
        : `Your browser calls ${setup.router}; peer graphs cannot replace it. A real-provider run is not yet verified by us.`;
  $("try-free").hidden = harness || tryFree;
  if (setup) {
    $("api-key").value = setup.key;
    $("router").value = setup.router;
    $("model").value = setup.model;
    $("max-tokens").value = setup.maxTokens;
    lastModelDefault = defaultMaxTokens(setup.model);
  }
  $("start").disabled = false;
  $("status").textContent = prefix() + "Ready.";
  render();
} catch (error) {
  $("status").textContent =
    "Unavailable: " + withoutKey(error.message, setup?.key);
}
