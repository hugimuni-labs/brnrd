import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { promisify } from 'node:util';
import rows from '../src/lib/searchQueries.json' with { type: 'json' };

test('the production build publishes every supported search answer', async (t) => {
	const output = await mkdtemp(join(tmpdir(), 'brnrd-search-build-'));
	t.after(() => rm(output, { recursive: true, force: true }));
	await promisify(execFile)('npm', ['run', 'build'], {
		cwd: new URL('..', import.meta.url),
		env: { ...process.env, BRNRD_SPA_OUT: output },
		maxBuffer: 8 * 1024 * 1024,
		timeout: 120_000
	});

	const directory = await readFile(join(output, 'llms.txt'), 'utf8');
	assert.ok(directory.startsWith('# brnrd\n'));
	const pages = new Map();
	const ids = new Set();
	const queries = new Set();
	for (const { id, query, page, answer, outOfScope } of rows) {
		assert.ok(Number.isInteger(id) && !ids.has(id), `Invalid or duplicate row ID: ${id}`);
		assert.ok(query.trim() && !queries.has(query), `Missing or duplicate query: ${query}`);
		ids.add(id);
		queries.add(query);

		if (outOfScope) {
			assert.ok(!page && !answer && !directory.includes(`[${query}]`), query);
			continue;
		}

		assert.ok(page?.startsWith('/') && answer?.trim(), query);
		const path = page === '/' ? 'index.html' : `${page.slice(1)}.html`;
		if (!pages.has(page)) {
			const html = await readFile(join(output, path), 'utf8');
			const head = html.split('</head>')[0];
			const applications = [
				...head.matchAll(/<script type="application\/ld\+json">([\s\S]*?)<\/script>/g)
			]
				.map(([, data]) => JSON.parse(data))
				.filter((node) => node['@type'] === 'SoftwareApplication');
			const descriptions = [...head.matchAll(/<meta name="description" content="([^"]*)"/g)];
			assert.equal(descriptions.length, 1, page);
			assert.ok(
				applications.some((node) => node.description === descriptions[0][1]),
				`Missing generated description on ${page}`
			);
			pages.set(
				page,
				applications.flatMap((node) => node.featureList ?? [])
			);
		}

		assert.ok(pages.get(page).includes(answer), `Missing answer for ${query} on ${page}`);
		assert.ok(
			directory.split('\n').includes(`- [${query}](https://brnrd.dev${page}): ${answer}`),
			`Missing directory entry for ${query}`
		);
	}

	assert.deepEqual(
		[...ids],
		Array.from({ length: 45 }, (_, index) => index + 1)
	);
});
