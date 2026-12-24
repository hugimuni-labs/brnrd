import { equal, ok } from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { compilePublicPageForTest } from './compilePublicPageForTest.ts';
import { render } from 'svelte/server';
import { isComplete } from './legalNotice.ts';

test('the public landing renders the site and footer links', async () => {
	const source = readFileSync(new URL('./Landing.svelte', import.meta.url), 'utf8');
	const Landing = await compilePublicPageForTest('Landing', source);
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
});
