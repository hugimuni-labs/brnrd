import { ok } from 'node:assert/strict';
import { readFileSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { after, test } from 'node:test';
import { compile } from 'svelte/compiler';
import { render } from 'svelte/server';

// Same rendering dance as termsPrivacyLink.test.ts: compile the real
// component and render its real markup, so a claim that only becomes false
// in the rendered HTML (a link silently pointing at the wrong path, copy
// dropped in a refactor) still fails here. `$app/paths` is swapped for the
// identity function it is at this app's root base path; the three child
// components below are stubbed with no-ops because this file asserts
// Landing's own copy and links, not their internals (uncovered elsewhere —
// none of the three has its own test yet).
const here = dirname(fileURLToPath(import.meta.url));
const componentPath = join(here, 'Landing.svelte');
const generated = join(here, '.landing.generated.mjs');

async function renderLanding(): Promise<string> {
	const source = readFileSync(componentPath, 'utf8');
	const compiled = compile(source, { generate: 'server', runes: true, name: 'Landing' });
	const runnable = compiled.js.code
		.replace(/'\$lib\/iosApp'/g, "'./iosApp.ts'")
		.replace(
			/import WinkWordmark from '\$lib\/WinkWordmark\.svelte';/,
			'const WinkWordmark = () => {};'
		)
		.replace(
			/import HeroExchange from '\$lib\/HeroExchange\.svelte';/,
			'const HeroExchange = () => {};'
		)
		.replace(/import ShelfIcon from '\$lib\/ShelfIcon\.svelte';/, 'const ShelfIcon = () => {};')
		.replace(/'\$lib\/publicStats'/g, "'./publicStats.ts'")
		.replace(/'\$lib\/install'/g, "'./install.ts'")
		.replace(/'\$lib\/legalNotice'/g, "'./legalNotice.ts'")
		.replace(/'\$lib\/transitions'/g, "'./transitions.ts'")
		.replace(/'\$lib\/supportMatrix'/g, "'./supportMatrix.ts'")
		.replace(/'\$lib\/login'/g, "'./login.ts'")
		.replace(/'\$lib\/landingStory'/g, "'./landingStory.ts'")
		.replace(/import\s*\{[^}]*\}\s*from\s*'\$app\/paths';/, 'const resolve = (path) => path;');
	writeFileSync(generated, runnable);
	try {
		const module = await import(`${generated}?t=${process.pid}-${Math.random()}`);
		return render(module.default).body;
	} finally {
		rmSync(generated, { force: true });
	}
}

after(() => rmSync(generated, { force: true }));

// The landing is five slides agreed with Arseni on 2026-12-07 (brnrd-self threads/landing-story).
// Each is plain HTML with an anchor, so the page reads whole with the scene off (P36) and every
// slide is reachable by a link (P29).
test('the five slides render in order, each with its anchor and its headline', async () => {
	const html = await renderLanding();
	const order = [
		['id="presence"', 'Intelligence that carries work forward.'],
		['id="continuity"', 'Your agents change. Your context stays.'],
		['id="multiplicity"', 'Many minds. One continuing context.'],
		['id="work"', 'Ask once. Get the finished thing back.'],
		['id="start"', 'Let your work continue.']
	];
	let at = 0;
	for (const [anchor, headline] of order) {
		const next = html.indexOf(anchor, at);
		ok(next > at, `${anchor} renders after the slide before it`);
		ok(html.indexOf(headline, next) > next, `${headline} sits in ${anchor}`);
		at = next;
	}
	ok(html.includes('Open source · local-first'), 'the trust line (W4)');
});

// One mark in the site header (2026-12-17): the bd mark sits beside the brnrd wordmark in the nav,
// using the dark-ground cut on the landing's dark header.
test('the nav wordmark carries the bd mark beside brnrd', async () => {
	const html = await renderLanding();
	const at = html.indexOf('bd-mark-header-dark.png');
	ok(at > 0, 'the header mark renders in the nav');
	ok(html.lastIndexOf('aria-label="brnrd home"', at) > 0, 'the mark sits inside the home link');
	ok(html.slice(at, at + 400).includes('brnrd</a>'), 'the wordmark stays beside the mark');
});

// Install is reachable from the nav, not buried under the artwork (P40).
test('install is in the nav and on the last slide', async () => {
	const html = await renderLanding();
	ok(html.includes('href="#install"'));
	ok(html.includes('id="install"'));
	ok(
		html.includes('curl -fsSL https://brnrd.dev/install | sh'),
		'the install line pipes the served installer'
	);
	ok(!html.includes('npm install -g brnrd'), 'no npm route the README does not document');
});

// Nothing the old page linked to is orphaned by the rebuild.
test('every link the old landing carried still renders', async () => {
	const html = await renderLanding();
	for (const href of ['/pricing', '/faq', '/login', '/terms', '/privacy'])
		ok(html.includes(`href="${href}"`), href);
	ok(html.includes('docs.brnrd.dev') || html.includes('getting-started/install/'), 'docs');
	ok(html.includes('github.com/'), 'github');
	ok(html.includes('SECURITY.md'), 'security');
});

// How it works, in three steps (agreed 2026-12-08); its example is plain, and the link under it is a
// real pull request, so no number on the slide is invented (P24).
test('the work slide says how it works in three steps and links a real pull request', async () => {
	const html = await renderLanding();
	ok(html.includes('/pull/3039"'));
	for (const step of ['You say', 'It works', 'You get']) ok(html.includes(step), step);
	for (const stale of ['daemon', 'paired', 'routes bring work', 'bounded workers'])
		ok(!html.toLowerCase().includes(stale), `"${stale}" is gone`);
});
