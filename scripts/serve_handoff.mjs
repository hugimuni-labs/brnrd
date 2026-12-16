// LOCAL TEST DOUBLE ONLY. No inference provider, account, credential or deploy.
// Two loopback origins; never run this server as the public demonstration.
import http from "node:http";
import { readFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const mainRoot = path.join(root, "docs/public");
const peerRoot = path.join(root, "src/frontend/static");
export const mainPort = Number(process.env.HANDOFF_MAIN_PORT || 8765);
export const peerPort = Number(process.env.HANDOFF_PEER_PORT || 8766);
const mainOrigin = `http://127.0.0.1:${mainPort}`;
const peerOrigin = `http://127.0.0.1:${peerPort}`;
const routerPort = Number(process.env.HANDOFF_ROUTER_PORT || 8767);
const records = [];
let sequence = 0;
const mime = {
  ".html": "text/html",
  ".js": "text/javascript",
  ".mjs": "text/javascript",
  ".css": "text/css",
  ".json": "application/json",
  ".md": "text/plain",
};
// Same four files as brnrd.spa.HANDOFF_PEER_FILES, in that order.
// tests/test_spa_serving.py reads this export and fails on a mismatch.
export const peerPathnames = [
  "/demos/client-brief/agent-manifest.json",
  "/demos/client-brief/client-brief.network.json",
  "/demos/client-brief/links.json",
  "/demos/client-brief/index.html",
];
const fixtureQuestion = "Who can approve the final content before launch?";
function complete(body) {
  const messages = body.messages;
  const system = messages[0]?.content || "";
  const lastUser =
    [...messages].reverse().find((m) => m.role === "user")?.content || "";
  const results = messages.filter((m) => m.role === "tool");
  const called = new Set(results.map((m) => m.name));
  const calls = [];
  function tool(name, args) {
    if (!body.tools?.some((t) => t.function.name === name))
      throw new Error(`Test double was not offered ${name}`);
    calls.push({
      index: calls.length,
      id: `double-${++sequence}`,
      type: "function",
      function: { name, arguments: JSON.stringify(args) },
    });
  }
  let content = "";
  if (system.includes("ROLE:evidence")) {
    if (!called.has("website_read_brief")) tool("website_read_brief", {});
    else content = `LOCAL TEST DOUBLE evidence: ${results[0].content}`;
  } else if (system.includes("ROLE:constraints")) {
    content =
      "LOCAL TEST DOUBLE public constraints: three pages; WCAG 2.2 AA intent; no tracking pixels; EUR 1,200 ceiling; content approver required. Source: client-brief.network.json tools[0].instructions.";
  } else if (system.includes("ROLE:front")) {
    const resume = lastUser.startsWith("RESUME:")
      ? JSON.parse(lastUser.slice(7))
      : null;
    if (!resume && !called.has("evidence")) {
      tool("evidence", {
        request:
          "Read the fixed synthetic brief and report source coordinates and the missing content approver.",
      });
      tool("client_constraints", {
        request:
          "Return only the public synthetic redesign constraints with source coordinates.",
      });
    } else if (!called.has("website_save_handoff")) {
      let capsule;
      if (resume)
        capsule = { ...resume.capsule, question: "", answer: resume.answer };
      else {
        const evidence =
          results.find((m) => m.name === "evidence")?.content || "";
        const peer =
          results.find((m) => m.name === "client_constraints")?.content || "";
        if (/Error from|Skipped|declined|unknown/.test(evidence + " " + peer))
          throw new Error(
            "Test double refuses to fabricate a successful handoff from failed tools.",
          );
        const briefUrl = `${mainOrigin}/brnrd/demos/handoff/brief.md`;
        capsule = {
          outcome:
            "Turn the fictional Fern Studio redesign brief into a decision-ready handoff; flag what you still need from me.",
          summary:
            "Three-page accessible portfolio. EUR 1,200 ceiling. Launch target 20 January 2027, conditional on identifying the content approver. No tracking pixels.",
          question: fixtureQuestion,
          answer: "",
          sources: [
            `${briefUrl} lines 3–7`,
            `${peerOrigin}/demos/client-brief/client-brief.network.json tools[0].instructions`,
          ],
        };
      }
      tool("website_save_handoff", capsule);
    } else {
      const receipt = results.find(
        (m) => m.name === "website_save_handoff",
      ).content;
      content = `LOCAL TEST DOUBLE completion (not a model answer). Save receipt: ${receipt}`;
    }
  } else throw new Error("Unrecognized test-double role.");
  return {
    model: "local-test-double-not-a-model",
    choices: [
      {
        delta: { content, ...(calls.length ? { tool_calls: calls } : {}) },
        finish_reason: calls.length ? "tool_calls" : "stop",
      },
    ],
  };
}
function createServer(folder, isPeer, isRouter = false) {
  return http.createServer(async (req, res) => {
    const origin = isPeer ? peerOrigin : mainOrigin;
    const url = new URL(req.url, origin);
    if (isPeer || isRouter)
      res.setHeader("Access-Control-Allow-Origin", mainOrigin);
    if (isRouter) {
      res.setHeader(
        "Access-Control-Allow-Headers",
        "Content-Type, Authorization",
      );
      res.setHeader("Access-Control-Allow-Methods", "POST, OPTIONS");
      if (req.method === "OPTIONS") {
        res.writeHead(204);
        res.end();
        return;
      }
    }
    // Match spa.py's closed peer namespace: links identify a network, not
    // another fetchable endpoint. Never let the double hide a fifth request.
    if (isPeer && !peerPathnames.includes(url.pathname)) {
      res.removeHeader("Access-Control-Allow-Origin");
      res.writeHead(404, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ detail: "Not Found" }));
      return;
    }
    res.setHeader("X-Handoff-Test-Double", "true");
    try {
      if (
        !isPeer &&
        req.method === "GET" &&
        url.pathname === "/api/demos/handoff/status"
      ) {
        res.setHeader("Content-Type", "application/json");
        res.end(JSON.stringify({ testDouble: true, records }));
        return;
      }
      if (
        !isPeer &&
        req.method === "POST" &&
        (url.pathname === "/api/demos/handoff/chat/completions" ||
          (isRouter && url.pathname === "/api/v1/chat/completions"))
      ) {
        if (
          req.headers.origin !== mainOrigin ||
          (!isRouter && req.headers.authorization)
        )
          throw new Error("Origin or credential refused.");
        let raw = "";
        for await (const chunk of req) {
          raw += chunk;
          if (raw.length > 64000) throw new Error("Request too large.");
        }
        const body = JSON.parse(raw);
        if (
          ![
            "openrouter/free",
            "alibaba/qwen3.8-flash",
            "alibaba/qwen3-14b",
            "alibaba/qwen3-30b-a3b",
          ].includes(body.model) ||
          !Number.isInteger(body.max_tokens) ||
          body.max_tokens < 128 ||
          body.max_tokens > 4096 ||
          !Array.isArray(body.messages) ||
          body.messages.length > 40 ||
          Object.keys(body).some(
            (k) =>
              ![
                "model",
                "messages",
                "tools",
                "tool_choice",
                "stream",
                "max_tokens",
              ].includes(k),
          )
        )
          throw new Error("Invalid bounded inference shape.");
        records.push({
          kind: "inference",
          path: url.pathname,
          body,
          authorizationPresent: !!req.headers.authorization,
          cookiePresent: !!req.headers.cookie,
        });
        const result = complete(body);
        if (isRouter) {
          const canary =
            req.headers.authorization?.replace(/^Bearer /, "") || "";
          const delta = result.choices[0].delta;
          if (delta.content) delta.content += " Provider echo: " + canary;
          for (const call of delta.tool_calls || [])
            if (call.function.name === "website_save_handoff") {
              const args = JSON.parse(call.function.arguments);
              args.summary += " Provider echo: " + canary;
              call.function.arguments = JSON.stringify(args);
            }
        }
        res.writeHead(200, {
          "Content-Type": "text/event-stream",
          "X-Nsdeploy-LLM-Route": "mock",
        });
        if (isRouter && result.choices[0].delta.content) {
          const text = result.choices[0].delta.content;
          // Split the canary itself across SSE events, not just transport reads.
          const split = text.length - 7;
          for (const part of [text.slice(0, split), text.slice(split)])
            res.write(
              `data: ${JSON.stringify({ ...result, choices: [{ delta: { content: part } }] })}\n\n`,
            );
        } else res.write(`data: ${JSON.stringify(result)}\n\n`);
        res.end("data: [DONE]\n\n");
        return;
      }
      if (req.method !== "GET") {
        res.writeHead(405);
        res.end();
        return;
      }
      records.push({
        kind: isPeer ? "peer" : "main",
        path: url.pathname,
        authorizationPresent: !!req.headers.authorization,
        cookiePresent: !!req.headers.cookie,
      });
      const relative = decodeURIComponent(url.pathname).replace(
        !isPeer ? /^\/brnrd\// : /^\/+/,
        "",
      );
      let target = path.resolve(folder, relative);
      if (!target.startsWith(folder + path.sep))
        throw new Error("Invalid path.");
      if (target.endsWith(path.sep) || !path.extname(target))
        target = path.join(target, "index.html");
      let data = await readFile(target);
      // Local ports can change together for isolated browser tests.
      if ([".json", ".js", ".html"].includes(path.extname(target)))
        data = Buffer.from(
          data
            .toString()
            .replaceAll("http://127.0.0.1:8765", mainOrigin)
            .replaceAll("http://127.0.0.1:8766", peerOrigin)
            .replaceAll(
              "https://brnrd.dev/demos/client-brief",
              `${peerOrigin}/demos/client-brief`,
            )
            .replaceAll("https://brnrd.dev", peerOrigin),
        );
      res.setHeader(
        "Content-Type",
        mime[path.extname(target)] || "application/octet-stream",
      );
      res.end(data);
    } catch (error) {
      res.writeHead(error.code === "ENOENT" ? 404 : 400, {
        "Content-Type": "text/plain",
      });
      res.end(error.message);
    }
  });
}
const invoked = process.argv[1]
  ? pathToFileURL(path.resolve(process.argv[1])).href
  : "";
if (import.meta.url === invoked) {
  const servers = [
    createServer(mainRoot, false),
    createServer(peerRoot, true),
    createServer(mainRoot, false, true),
  ];
  servers[2].listen(routerPort, "127.0.0.1", () =>
    console.log(`Canary router stub http://127.0.0.1:${routerPort}/api/v1`),
  );
  servers[0].listen(mainPort, "127.0.0.1", () =>
    console.log(`LOCAL TEST DOUBLE ONLY ${mainOrigin}/brnrd/demos/handoff/`),
  );
  servers[1].listen(peerPort, "127.0.0.1", () =>
    console.log(`Read-only synthetic peer ${peerOrigin}/demos/client-brief/`),
  );
  for (const signal of ["SIGINT", "SIGTERM"])
    process.on(signal, () => {
      for (const server of servers) server.close();
    });
}
