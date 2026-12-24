import { equal, ok } from 'node:assert/strict';
import { readFileSync, rmSync, writeFileSync } from 'node:fs';
import { test } from 'node:test';
import { compile } from 'svelte/compiler';
import { render } from 'svelte/server';
import { isComplete } from './legalNotice.ts';

test('the public landing renders the site and footer links', async () => {
	const source = readFileSync(new URL('./Landing.svelte', import.meta.url), 'utf8');
	const generated = new URL(`./.landing-${process.pid}.generated.mjs`, import.meta.url);
	const compiled = compile(source, { generate: 'server', runes: true, name: 'Landing' });
	// The canvas mounts only in the browser. Render the real server markup at the root base path.
	const runnable = compiled.js.code
		.replace(/import .* from '\.\/weaver\.js';/, '')
		.replace(/import '\.\/weaver\.css';/, '')
		.replace(/'\$lib\/(\w+)'/g, "'./$1.ts'")
		.replace(/import\s*\{[^}]*\}\s*from\s*'\$app\/paths';/, 'const resolve = (path) => path;');
	writeFileSync(generated, runnable);
	try {
		const { default: Landing } = await import(generated.href);
		const html = render(Landing).body;
		for (const href of ['#install', '/pricing', '/login']) {
			ok(html.includes(`href="${href}"`), href);
		}
		const footer = html.match(/<footer>(.*?)<\/footer>/s)?.[1] ?? '';
		for (const href of [
			'/faq',
			'/terms',
			'/privacy',
			'https://hugimuni-labs.github.io/brnrd/',
			'https://github.com/hugimuni-labs/brnrd',
			'https://github.com/hugimuni-labs/brnrd/blob/main/SECURITY.md'
		]) {
			ok(footer.includes(`href="${href}"`), href);
		}
		equal(footer.includes('href="/legal-notice"'), isComplete());
	} finally {
		rmSync(generated, { force: true });
	}
});
