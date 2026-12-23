import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';

test('production prerenders the weaver without loading the scene playground', (t) => {
	const output = mkdtempSync(join(tmpdir(), 'landing-scene-build-'));
	t.after(() => rmSync(output, { recursive: true, force: true }));
	execFileSync(process.execPath, ['node_modules/vite/bin/vite.js', 'build'], {
		env: { ...process.env, BRNRD_SPA_OUT: output }
	});
	const html = readFileSync(join(output, 'index.html'), 'utf8');
	const hero = html.match(/<div\b[^>]*\bdata-landing\b[^>]*>.*?(<section\b.*?<\/section>)/s)?.[1];
	assert.ok(hero, 'the prerendered landing has a hero section');
	assert.match(hero, /<h1\b/, 'the section contains the hero headline');
	assert.doesNotMatch(hero, /<canvas\b/i, 'the prerendered hero has no canvas');
	assert.doesNotMatch(
		hero,
		/\sclass=["'][^"']*\blanding-scene\b/i,
		'the prerendered hero has no scene classes'
	);

	const manifest = JSON.parse(
		readFileSync('.svelte-kit/output/client/.vite/manifest.json', 'utf8')
	);
	const keys = Object.keys(manifest);
	const nodeIds = html.match(/node_ids:\s*\[([^\]]+)\]/)?.[1].split(/,\s*/);
	assert.ok(nodeIds?.length, 'the prerendered route has hydration nodes');
	const entryFiles = [...html.matchAll(/import\("\.\/(_app\/immutable\/entry\/[^"]+)"\)/g)];
	assert.ok(entryFiles.length);
	const initial = new Set();
	function visit(key) {
		assert.ok(manifest[key], `missing manifest entry for ${key}`);
		if (initial.has(key)) return;
		initial.add(key);
		for (const imported of manifest[key].imports ?? []) visit(imported);
	}
	for (const [, file] of entryFiles) visit(keys.find((key) => manifest[key].file === file));
	for (const id of nodeIds) visit(keys.find((key) => key.endsWith(`/nodes/${id}.js`)));
	const playgroundModule = 'src/routes/landing-playground/playground.ts';
	assert.ok(manifest[playgroundModule]?.isDynamicEntry);
	for (const key of initial) {
		assert.ok(!manifest[key].dynamicImports?.includes(playgroundModule));
		assert.doesNotMatch(
			readFileSync(join(output, manifest[key].file), 'utf8'),
			/lil-gui|THREE\.WebGLRenderer/
		);
	}
	const playgroundHtml = readFileSync(join(output, 'landing-playground.html'), 'utf8');
	assert.match(playgroundHtml, /<meta name="robots" content="noindex,nofollow"/);
});
