import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
	FILE_MAX,
	blobThumbs,
	label,
	pastedName,
	putFile,
	putFiles,
	thumbsFor,
	tooBig
} from './files.ts';

test('tooBig: up to 10 MB passes; past it, a line that names the file and the cap', () => {
	assert.equal(tooBig({ name: 'a.png', size: FILE_MAX }), '');
	assert.equal(
		tooBig({ name: 'a.mov', size: FILE_MAX * 2 }),
		'a.mov is 20.0 MB: a file is at most 10 MB'
	);
});

test('pastedName: a pasted image.png gets the time; a named file keeps its name', () => {
	const at = new Date('2026-12-02T12:01:02Z');
	assert.equal(
		pastedName(new File(['x'], 'image.png', { type: 'image/png' }), at),
		'screenshot-2026-12-02-12-01-02.png'
	);
	assert.equal(pastedName(new File(['x'], '', { type: 'image/jpeg' }), at).slice(-4), '.jpg');
	assert.equal(pastedName(new File(['x'], 'IMG_1.HEIC'), at), 'IMG_1.HEIC');
});

test('putFile: the raw bytes, typed and named; the token back; a refusal in the server words', async () => {
	const seen: { url: string; init: RequestInit }[] = [];
	const ok = (async (url: string, init: RequestInit) => {
		seen.push({ url, init });
		return new Response(JSON.stringify({ file: 'tok123' }), { status: 200 });
	}) as unknown as typeof fetch;
	const file = new File([new Uint8Array([137, 80, 78, 71])], 'my shot.png', { type: 'image/png' });
	assert.equal(await putFile('/v1/loom', file, ok), 'tok123');
	assert.equal(seen[0].url, '/v1/loom/files?name=my%20shot.png');
	assert.deepEqual(seen[0].init.headers, { 'Content-Type': 'image/png' });
	assert.equal(seen[0].init.body, file);
	const refused = (async () =>
		new Response(JSON.stringify({ error: 'a file is at most 10 MB' }), {
			status: 413
		})) as unknown as typeof fetch;
	await assert.rejects(putFile('/v1/loom', file, refused), /my shot\.png: a file is at most 10 MB/);
});

test('thumbsFor: by the exact id, or by the tail the cloud answered', () => {
	const t = [{ url: 'blob:1', name: 'a.png', image: true }];
	const sent = new Map([['loom:ada:board-1', t]]);
	assert.equal(thumbsFor(sent, 'loom:ada:board-1'), t);
	assert.equal(thumbsFor(sent, 'letter:relay:loom:ada:board-1'), t);
	assert.deepEqual(thumbsFor(sent, 'letter:relay:loom:ada:board-2'), []);
});

test('blobThumbs: a reloaded letter draws its pictures from the server, by sha only', () => {
	const sha = 'a'.repeat(64);
	assert.deepEqual(
		blobThumbs(
			[
				{ sha, mime: 'image/png', size: 252560 },
				{ sha: '../x', mime: 'image/png', size: 1 },
				{ sha: 'b'.repeat(64), mime: 'application/pdf', size: 3 << 20 }
			],
			'/v1/loom'
		),
		[
			{ url: `/v1/loom/file/${sha}`, name: 'picture · 247 KB', image: true, size: 252560 },
			{ url: `/v1/loom/file/${'b'.repeat(64)}`, name: 'file · 3.0 MB', image: false, size: 3 << 20 }
		]
	);
	assert.deepEqual(blobThumbs(undefined, '/v1/loom'), []);
	assert.equal(label('video/mp4', 0), 'video');
});

test('putFiles retries an unanswered file, keeps earlier tokens across sends', async () => {
	const files = ['first.png', 'second.png'].map((name) => ({
		id: name,
		file: new File(['x'], name),
		url: ''
	}));
	const seen: string[] = [];
	const attempts: number[] = [];
	const fetcher = (async (url: string) => {
		seen.push(url);
		if (seen.length === 2) throw new TypeError('Load failed');
		return new Response(
			JSON.stringify({
				file: url.endsWith('first.png') ? 'first-token' : 'second-token'
			})
		);
	}) as unknown as typeof fetch;
	const retry = async (attempt: number) => {
		attempts.push(attempt);
	};
	assert.deepEqual(await putFiles('/v1/loom', files, retry, fetcher), [
		'first-token',
		'second-token'
	]);
	assert.deepEqual(attempts, [0]);
	assert.equal(seen.filter((url) => url.endsWith('first.png')).length, 1);
	assert.equal(seen.filter((url) => url.endsWith('second.png')).length, 2);
	assert.deepEqual(await putFiles('/v1/loom', files, retry, fetcher), [
		'first-token',
		'second-token'
	]);
	assert.equal(seen.length, 3, 'a later send reuses both successful tokens');
});

for (const status of [502, 503, 504])
	test(`putFile retries HTTP ${status} once the gateway recovers`, async () => {
		let calls = 0;
		const attempts: number[] = [];
		const fetcher = (async () =>
			++calls === 1
				? new Response('', { status })
				: new Response('{"file":"token"}')) as typeof fetch;
		assert.equal(
			await putFile('/v1/loom', new File(['x'], 'shot.png'), fetcher, async (n) => {
				attempts.push(n);
			}),
			'token'
		);
		assert.equal(calls, 2);
		assert.deepEqual(attempts, [0]);
	});

test('putFiles preserves earlier success when another file gets a 4xx refusal', async () => {
	const files = ['first.png', 'second.png'].map((name) => ({
		id: name,
		file: new File(['x'], name),
		url: ''
	}));
	let calls = 0;
	let retries = 0;
	const fetcher = (async () =>
		++calls === 2
			? new Response('{"detail":"file refused"}', { status: 413 })
			: new Response('{"file":"token"}')) as typeof fetch;
	const retry = async () => {
		retries++;
	};
	await assert.rejects(
		putFiles('/v1/loom', files, retry, fetcher),
		/not sent: second.png: file refused/
	);
	assert.equal(retries, 0);
	assert.deepEqual(await putFiles('/v1/loom', files, retry, fetcher), ['token', 'token']);
	assert.equal(calls, 3, 'first file is not put again after second file was refused');
});
