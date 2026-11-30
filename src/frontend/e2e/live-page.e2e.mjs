// A page's sandbox is the whole safety case. The script tries the three things an
// agent-written page must not be able to do, and the server sets a cookie and
// answers /v1 so a missing sandbox would show a leak. No CORS header: a missing
// sandbox must be able to fetch /v1, or the failure would be CORS instead.
//
// The shipped header keeps default-src 'none', which blocks this fetch with or
// without the sandbox, so it would prove nothing about the sandbox. The probe
// drops that one directive. Pytest asserts the real header, default-src included.
import { readFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { dirname, join } from 'node:path';
import { after, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { match } from 'node:assert/strict';
import { chromium } from 'playwright';

const source = readFileSync(
	join(dirname(fileURLToPath(import.meta.url)), '../../brr/loom/runtime/pages.py'),
	'utf8'
);
const headers = Object.fromEntries(
	[...source.matchAll(/\("([^"]+)", "([^"]+)"\)/g)]
		.filter(
			([line]) =>
				line.includes('Content-Security-Policy') ||
				line.includes('X-Content') ||
				line.includes('Content-Type') ||
				line.includes('Cache-Control') ||
				line.includes('Referrer')
		)
		.map(([, key, value]) => [key, value])
);
// Drop default-src so the fetch fails only because the sandbox gives the page an opaque origin.
if (headers['Content-Security-Policy']) {
	headers['Content-Security-Policy'] = headers['Content-Security-Policy'].replace(
		/default-src 'none'; /,
		''
	);
}

const html = `<!doctype html>
<meta charset="utf-8">
<pre id="out">pending</pre>
<script>
const out = [];
try { out.push(document.cookie ? "leaked" : "empty"); }
catch (e) { out.push("failed"); }
try { localStorage.setItem("k", "v"); out.push("stored"); }
catch (e) { out.push("failed"); }
fetch("/v1/loom/index").then(function () {
  out.push("leaked");
  document.getElementById("out").textContent = out.join(" ");
}).catch(function () {
  out.push("failed");
  document.getElementById("out").textContent = out.join(" ");
});
</script>`;

const server = createServer((req, res) => {
	if (req.url === '/v1/loom/index') {
		res.writeHead(200, { 'Content-Type': 'application/json' });
		res.end('{"ok":true}');
		return;
	}
	res.writeHead(200, { ...headers, 'Set-Cookie': 'secret=1' });
	res.end(html);
});

let browser;
test('a live page cannot read the cookie, storage, or /v1', async () => {
	await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
	const { port } = server.address();
	browser = await chromium.launch();
	const page = await browser.newPage();
	const errors = [];
	page.on('pageerror', (err) => errors.push(String(err)));
	await page.goto(`http://127.0.0.1:${port}/p/tok`);
	try {
		await page.waitForFunction(() => document.getElementById('out').textContent !== 'pending');
	} catch (err) {
		throw new Error(`out=${await page.textContent('#out')} errors=${errors.join(' | ')}`, {
			cause: err
		});
	}
	// cookie is empty or thrown; storage and /v1 must fail. "leaked" or "stored" is a hole.
	match(await page.textContent('#out'), /^(empty|failed) failed failed$/);
});

after(async () => {
	await browser?.close();
	server.close();
});
