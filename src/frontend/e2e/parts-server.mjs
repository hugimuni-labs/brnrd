// A loopback loom made of recorded parts: GET /v1/loom/{index,thread/<id>,beads,topics,unthreaded} from a directory of
// <name>.json files (a thread's slash is `__`), /v1/loom/events as an SSE stream that names the index hash,
// POST /v1/loom/letters kept in memory. `node e2e/parts-server.mjs <dir> <port>`. Given an object ({ name: json }, as
// fixture.mjs makes) instead of a directory, `set(parts)` swaps it and sends the new index hash to every open stream.
// `consent` (the cloud's /v1/loom/consent state) is absent unless given, as on a loopback loom; a POST moves it.
import { createServer } from 'node:http';
import { readFileSync, existsSync } from 'node:fs';
import { join } from 'node:path';

// board.window's cut: the newest `most` letters older than `before`, reaching back to `until`.
export function cut(part, q, most = 200) {
	const ids = (part.letters || []).map((l) => l.id);
	const b = ids.indexOf(q.get('before')),
		u = ids.indexOf(q.get('until'));
	const end = b >= 0 ? b : ids.length;
	let start = Math.max(0, end - most);
	if (u >= 0) start = Math.min(start, u);
	return { ...part, letters: part.letters.slice(start, end), more: start > 0 };
}

export function partsServer(
	dir,
	port = 0,
	consent = null,
	site = null,
	lag = null,
	respond = null
) {
	const drafts = [],
		sent = [],
		uploads = [],
		answers = [],
		seen = [],
		streams = new Set(),
		beadDeltas = {};
	let mem = typeof dir === 'string' ? null : dir;
	const noteDelta = (parts) => {
		const d = parts?.index?.beads_delta;
		if (d?.since) beadDeltas[d.since] = d;
		for (const [k, v] of Object.entries(parts?.index?.beads_deltas || {})) beadDeltas[k] = v;
	};
	if (mem) noteDelta(mem);
	const compose = (since, current) => {
		if (!current) return null;
		if (since === current) return { since, hash: current, set: {}, drop: [] };
		const set = {},
			drop = new Set();
		let cur = since;
		const seen = new Set();
		while (cur !== current) {
			if (seen.has(cur)) return null;
			seen.add(cur);
			const d = beadDeltas[cur];
			if (!d) return null;
			for (const [k, v] of Object.entries(d.set || {})) {
				set[k] = v;
				drop.delete(k);
			}
			for (const k of d.drop || []) {
				drop.add(k);
				delete set[k];
			}
			cur = d.hash;
			if (!cur) return null;
		}
		return { since, hash: current, set, drop: [...drop] };
	};
	const read = (name) => {
		if (mem) return name in mem ? JSON.stringify(mem[name]) : null;
		const f = join(dir, name.replaceAll('/', '__') + '.json');
		return existsSync(f) ? readFileSync(f) : null;
	};
	const ping = (res) =>
		res.write(
			`event: index\ndata: ${JSON.parse(read('index') || '{}').parts?.index ?? 'fixture'}\n\n`
		);
	// The badges (server-ui design §4): a test sets them; POST /v1/loom/seen zeroes one, as the servers do.
	let tally = null;
	const tell = (res) => tally && res.write(`event: counts\ndata: ${JSON.stringify(tally)}\n\n`);
	const counts = (c) => {
		tally = c;
		for (const res of streams) tell(res);
	};
	const set = (parts) => {
		mem = parts;
		noteDelta(parts);
		for (const res of streams) ping(res);
	};
	// Hold the real server response: WebKit interception clears Cache API storage.
	let indexGate = Promise.resolve();
	const holdIndex = () => {
		let release;
		indexGate = new Promise((resolve) => (release = resolve));
		return release;
	};
	const server = createServer(async (req, res) => {
		const url = new URL(req.url, 'http://x');
		if (respond && (await respond(req, res, url, set))) return;
		if (url.pathname === '/v1/site' && site) {
			res.writeHead(200, { 'content-type': 'application/json' });
			res.end(JSON.stringify(site));
			return;
		}
		if (consent && url.pathname === '/v1/dashboard/repos') {
			res.writeHead(200, { 'content-type': 'application/json' });
			res.end(JSON.stringify({ account: { github_login: 'ada' }, connected_repos: [] }));
			return;
		}
		const path = url.pathname.replace(/^\/v1\/loom\//, '');
		if (path === 'send-owner') {
			res.writeHead(200, { 'content-type': 'application/json', 'cache-control': 'no-store' });
			res.end(JSON.stringify({ owner: 'fixture-account' }));
			return;
		}

		if (path === 'index') await indexGate;
		if (req.method === 'POST' && path === 'files') {
			const chunks = [];
			req.on('data', (chunk) => chunks.push(chunk));
			req.on('end', () => {
				uploads.push({ name: url.searchParams.get('name'), body: Buffer.concat(chunks) });
				res.writeHead(200, { 'content-type': 'application/json' });
				res.end(JSON.stringify({ file: 'fixture-file-' + uploads.length }));
			});
			return;
		}

		if (req.method === 'POST' && ['letters', 'drafts'].includes(path)) {
			let body = '';
			req.on('data', (c) => (body += c));
			req.on('end', () => {
				const data = JSON.parse(body || '{}');
				res.writeHead(200, { 'content-type': 'application/json' });
				if (path === 'drafts') {
					drafts.push(data);
					res.end(JSON.stringify({ id: data.id }));
					return;
				}
				sent.push(data);
				res.end(
					JSON.stringify({ id: `letter:test:${sent.length}`, thread: data.thread ?? 'inbox' })
				);
			});
			return;
		}
		if (req.method === 'POST' && path === 'seen') {
			let body = '';
			req.on('data', (c) => (body += c));
			req.on('end', () => {
				const { view } = JSON.parse(body || '{}');
				seen.push(view);
				if (tally) counts({ ...tally, [view]: 0 });
				res.writeHead(200, { 'content-type': 'application/json' });
				res.end(JSON.stringify({ counts: tally ?? {} }));
			});
			return;
		}
		if (path === 'consent' && consent) {
			if (req.method === 'POST') {
				let body = '';
				req.on('data', (c) => (body += c));
				req.on('end', () => {
					const { send } = JSON.parse(body || '{}');
					answers.push(send);
					consent = { ...consent, state: send ? 'granted' : 'declined' };
					res.writeHead(200, { 'content-type': 'application/json' });
					res.end(JSON.stringify({ state: consent.state }));
				});
				return;
			}
			res.writeHead(200, { 'content-type': 'application/json' });
			res.end(JSON.stringify(consent));
			return;
		}
		if (path === 'events') {
			res.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-store' });
			ping(res);
			tell(res);
			streams.add(res);
			const t = setInterval(() => res.write(': keepalive\n\n'), 15000);
			req.on('close', () => (clearInterval(t), streams.delete(res)));
			return;
		}
		if (path === 'beads') {
			const rawBeads = read('beads');
			if (!rawBeads) {
				res.writeHead(404, { 'content-type': 'application/json' });
				res.end(JSON.stringify({ error: 'no part beads' }));
				return;
			}
			const since = url.searchParams.get('since');
			if (since) {
				const index = JSON.parse(read('index') || '{}');
				noteDelta({ index });
				const composed = compose(since, index.parts?.beads);
				if (composed) {
					res.writeHead(200, { 'content-type': 'application/json' });
					res.end(JSON.stringify(composed));
					return;
				}
			}
			res.writeHead(200, { 'content-type': 'application/json', 'cache-control': 'no-cache' });
			res.end(rawBeads);
			return;
		}
		const raw =
			path === 'index' ||
			path === 'topics' ||
			path === 'unthreaded' ||
			path.startsWith('thread/') ||
			path.startsWith('conversation/')
				? read(path)
				: null;
		if (!raw) {
			res.writeHead(404, { 'content-type': 'application/json' });
			res.end(JSON.stringify({ error: `no part ${path}` }));
			return;
		}
		// A named part can be held back so a cold load's first paint is still partial when a test looks.
		if (lag?.[path]) await new Promise((r) => setTimeout(r, lag[path]));
		res.writeHead(200, { 'content-type': 'application/json', 'cache-control': 'no-cache' });
		res.end(
			path.startsWith('thread/') ? JSON.stringify(cut(JSON.parse(raw), url.searchParams)) : raw
		);
	});
	return new Promise((ok) =>
		server.listen(port, '127.0.0.1', () =>
			ok({
				server,
				sent,
				uploads,
				drafts,
				answers,
				seen,
				counts,
				set,
				holdIndex,
				port: server.address().port
			})
		)
	);
}

if (import.meta.url === `file://${process.argv[1]}`) {
	const { port } = await partsServer(process.argv[2], Number(process.argv[3] || 0));
	console.log(`parts on http://127.0.0.1:${port}`);
}
