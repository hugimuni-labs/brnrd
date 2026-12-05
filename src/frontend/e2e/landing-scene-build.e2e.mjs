import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';

const heroBeforeScene = '6c2f2c7c99c88091445fc7f00824199427ea81dd0261333bce807bb4c9df3f71';
const sceneModule = 'src/lib/landingScene/attachScene.ts';

test('production keeps the original hero HTML and only loads the scene on demand', (t) => {
	const output = mkdtempSync(join(tmpdir(), 'landing-scene-build-'));
	t.after(() => rmSync(output, { recursive: true, force: true }));
	execFileSync(process.execPath, ['node_modules/vite/bin/vite.js', 'build'], {
		env: { ...process.env, BRNRD_SPA_OUT: output }
	});
	const html = readFileSync(join(output, 'index.html'), 'utf8');
	const hero = html.match(/<section[^>]* aria-label="what brnrd delivers">.*?<\/section>/s)?.[0];
	assert.ok(hero);
	// The bytes from the prerendered / at beac0fdf, before the scene port.
	assert.equal(createHash('sha256').update(hero).digest('hex'), heroBeforeScene);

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
	const scene = manifest[sceneModule];
	assert.ok(scene?.isDynamicEntry);
	assert.ok([...initial].some((key) => manifest[key].dynamicImports?.includes(sceneModule)));
	assert.ok(!initial.has(sceneModule));
	assert.ok(!html.includes(scene.file));
	const renderer = /THREE\.WebGLRenderer/;
	assert.match(readFileSync(join(output, scene.file), 'utf8'), renderer);
	for (const key of initial) {
		const file = manifest[key].file;
		assert.doesNotMatch(readFileSync(join(output, file), 'utf8'), renderer);
	}
	for (const css of scene.css ?? []) assert.ok(!html.includes(css));
});
