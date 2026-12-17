// Verify the interactive bundle is copied verbatim to Pages, never to the account host.
import { readdirSync, readFileSync, existsSync } from "node:fs";
import { join } from "node:path";
const source = new URL("../public/demos/handoff/", import.meta.url).pathname;
const built = new URL("../dist/demos/handoff/", import.meta.url).pathname;
let count = 0;
function check(dir, rel = "") {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const name = join(rel, entry.name);
    if (entry.isDirectory()) check(join(dir, entry.name), name);
    else {
      if (
        !readFileSync(join(source, name)).equals(
          readFileSync(join(built, name)),
        )
      )
        throw new Error(`Pages handoff copy differs: ${name}`);
      count++;
    }
  }
}
check(source);
if (
  existsSync(
    new URL("../../src/frontend/static/demos/handoff/", import.meta.url),
  )
)
  throw new Error(
    "Interactive handoff must not ship on the signed-in board origin",
  );
console.log(`Pages handoff: ${count} files byte-identical`);
