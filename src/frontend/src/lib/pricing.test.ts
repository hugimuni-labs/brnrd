import { ok } from 'node:assert/strict';
import { readFileSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { after, test } from 'node:test';
import { compile } from 'svelte/compiler';
import { render } from 'svelte/server';
import {
	TAX_NOTE,
	TAX_NOTE_EXCLUSIVE,
	disclosesTax,
	fetchPricing,
	formatEur,
	formatPrice,
	taxNoteFor
} from './pricing.ts';
import { INSTALL_LINE } from './install.ts';

const here = dirname(fileURLToPath(import.meta.url));
const routePath = join(here, '..', 'routes', 'pricing', '+page.svelte');

// Same shape as legalNotice.test.ts, and for the same reason: string-matching
// the source would pass on a page that imports the constant and never renders
// it. These assertions run against the HTML the component actually emits.
async function renderRoute(): Promise<ReturnType<typeof render>> {
	const source = readFileSync(routePath, 'utf8');
	const compiled = compile(source, { generate: 'server', runes: true, name: 'PricingPage' });
	const generated = join(here, '.pricingRoute.generated.mjs');
	// The page wears the scene's band (SceneBand.svelte): compile it beside the
	// route so the nav and the head render in these assertions too, not a stub.
	const band = compile(readFileSync(join(here, 'SceneBand.svelte'), 'utf8'), {
		generate: 'server',
		runes: true,
		name: 'SceneBand'
	});
	const bandGenerated = join(here, '.pricingBand.generated.mjs');
	writeFileSync(
		bandGenerated,
		band.js.code.replace(
			/import\s*\{[^}]*\}\s*from\s*'\$app\/paths';/,
			'const resolve = (path) => path;'
		)
	);
	const runnable = compiled.js.code
		.replace(/'\$lib\/SceneBand\.svelte'/g, "'./.pricingBand.generated.mjs'")
		.replace(/'\$lib\/searchMetadata'/g, "'./searchMetadata.ts'")
		.replace(/'\$lib\/pricing'/g, "'./pricing.ts'")
		.replace(/'\$lib\/accountPage'/g, "'./accountPage.ts'")
		.replace(/'\$lib\/legalNotice'/g, "'./legalNotice.ts'")
		.replace(/'\$lib\/install'/g, "'./install.ts'")
		.replace(/import\s*\{[^}]*\}\s*from\s*'\$app\/paths';/, 'const resolve = (path) => path;');
	writeFileSync(generated, runnable);
	try {
		const module = await import(`${generated}?t=${process.pid}`);
		return render(module.default);
	} finally {
		rmSync(generated, { force: true });
		rmSync(bandGenerated, { force: true });
	}
}

after(() => {
	rmSync(join(here, '.pricingRoute.generated.mjs'), { force: true });
	rmSync(join(here, '.pricingBand.generated.mjs'), { force: true });
});

test('the paid tier on /pricing carries a tax disclosure, in euros', async () => {
	const { body: html } = await renderRoute();
	ok(html.includes('€12'), 'the premium price did not render');
	ok(html.includes(TAX_NOTE), 'the premium price rendered without the tax note');
	ok(!/\$\d/.test(html), 'a dollar figure is still on a euro page');
});

test('the page offers exactly two tiers: free with the install line, premium', async () => {
	const { body: html } = await renderRoute();
	ok(html.includes('<main'), 'the pricing content has no main landmark');
	ok(/<h1[\s>]/.test(html), 'the page has no h1');
	const plans = [...html.matchAll(/data-pricing-plan="([^"]+)"/g)].map((m) => m[1]);
	ok(plans.join(',') === 'free,premium', `expected free,premium, got ${plans.join(',')}`);
	const free = html.slice(
		html.indexOf('data-pricing-plan="free"'),
		html.indexOf('data-pricing-plan="premium"')
	);
	ok(free.includes(INSTALL_LINE), 'the free tier does not carry the install line');
	ok(free.includes('every guard and every receipt'), 'the trust product is not in free');
	ok(free.includes('unlimited repositories'), 'free still reads as capped');
});

test('premium is a founding price with the lock written on the page', async () => {
	const { body: html } = await renderRoute();
	ok(html.includes('founding price'), 'the founding price is not named');
	ok(
		html.includes('no price change for a live subscription'),
		'the lock is not stated as the rule Stripe enforces'
	);
	ok(!/annual|\/yr/i.test(html), 'an annual offer is still visible');
	ok(!/<del[\s>]/i.test(html), 'a price rendered inside a <del> element');
	ok(!/\bline-through\b/.test(html), 'a price rendered with strikethrough styling');
});

test('tokens, projects and threads are said to be not priced, with no "never"', async () => {
	const { body: html } = await renderRoute();
	ok(html.includes('not priced'), 'the not-priced line is missing');
	ok(/Tokens, projects, threads/.test(html), 'the not-priced list lost a member');
	// Credits or a cloud computer may be sold one day (his 12680): the page
	// says what is true today and promises nothing about forever.
	ok(!/never (priced|meters|for your tokens)/i.test(html), 'the page still promises "never"');
});

test('the settled rule is on the page, and no promise the product cannot keep', async () => {
	const { body: html } = await renderRoute();
	ok(html.includes('What runs on your computer is free'), 'the one-line rule is missing');
	ok(html.includes('a tunnel you set up'), 'free does not name reaching your own computer');
	// His web chat letter of 2026-12-08: the page says computer, not machine.
	ok(!/\bmachines?\b/i.test(html), 'the page still says machine');
	ok(html.includes('14 days'), 'the trial is not on the page');
	ok(html.includes('if you cannot pay'), 'the cannot-pay line is missing');
	ok(html.includes('mailto:support@hugimuni.fr'), 'the cannot-pay line has no address');
	ok(html.includes('You both get a month'), 'the hand referral is missing');
	// Nothing here exists yet: no command, no sync, no work with the laptop closed.
	ok(
		!/brnrd tunnel|brnrd reach/i.test(html),
		'the page names a tunnel command that does not exist'
	);
	ok(
		!/\bsync|laptop (is )?closed|hosted memory/i.test(html),
		'the page claims a service that does not exist'
	);
});

test('the page carries a search description and its own og/twitter head', async () => {
	const { head } = await renderRoute();
	ok(head.includes('name="description"'), 'pricing has no meta description');
	ok(head.includes('property="og:title"'), 'pricing has no og:title');
	ok(head.includes('property="og:description"'), 'pricing has no og:description');
	ok(head.includes('name="twitter:title"'), 'pricing has no twitter:title');
	ok(head.includes('name="twitter:description"'), 'pricing has no twitter:description');
	// canonical + og:url are +layout.svelte's job now (one computation for every
	// route, via $lib/seo's hasCanonicalMeta) rather than each page repeating a
	// literal URL — this component, rendered in isolation here, never sees its
	// own layout. seo.test.ts covers '/pricing' being canonical-eligible.
});

test('the tax note names both a tax and a rate', () => {
	// The property, not the wording: copy gets rewritten and a test that pins
	// a sentence fires on a reflow instead of on a real removal.
	ok(disclosesTax(TAX_NOTE));
});

test('disclosesTax rejects a note that omits the tax or the rate', () => {
	ok(!disclosesTax('prices at checkout are set by Stripe and shown before you pay'));
	ok(!disclosesTax('taxes may apply'));
	ok(!disclosesTax('20% off for the first cohort'));
});

// --- Stripe-derived figures (#831) -------------------------------------------

function fakeFetch(status: number, body: unknown): typeof fetch {
	return (async () => ({
		ok: status >= 200 && status < 300,
		status,
		json: async () => body
	})) as unknown as typeof fetch;
}

test('fetchPricing returns the parsed payload on success', async () => {
	const payload = {
		supporter_monthly: { amount: 500, currency: 'usd' },
		supporter_annual: null,
		public_monthly: { amount: 1200, currency: 'eur' },
		public_annual: null
	};
	const result = await fetchPricing(fakeFetch(200, payload));
	ok(result?.public_monthly?.amount === 1200);
	ok(result?.public_annual === null);
});

test('fetchPricing degrades to null on a non-2xx response, never throws', async () => {
	ok((await fetchPricing(fakeFetch(500, {}))) === null);
});

test('fetchPricing degrades to null on a network failure, never throws', async () => {
	const throws = (async () => {
		throw new Error('offline');
	}) as unknown as typeof fetch;
	ok((await fetchPricing(throws)) === null);
});

test('formatEur renders a whole-euro Stripe amount compactly', () => {
	ok(formatEur({ amount: 1200, currency: 'eur' }) === '€12');
});

test('formatEur keeps cents when the amount is not a whole euro', () => {
	ok(formatEur({ amount: 1250, currency: 'eur' }) === '€12.50');
});

test('formatEur refuses to relabel a leftover USD Price as euros', () => {
	ok(formatEur({ amount: 700, currency: 'usd' }) === null);
});

test('formatEur is null-safe for an absent figure', () => {
	ok(formatEur(null) === null);
	ok(formatEur(undefined) === null);
});

// --- the figure checkout charges, in its own currency -------------------------

test('formatPrice shows the live Price in whatever currency it is in', () => {
	ok(formatPrice({ amount: 700, currency: 'usd' }) === '$7');
	ok(formatPrice({ amount: 1200, currency: 'eur' }) === '€12');
	ok(formatPrice({ amount: 950, currency: 'chf' }) === '9.50 CHF');
	ok(formatPrice(null) === null);
});

test('"VAT included" is said only of a EUR figure or the €12 floor', () => {
	ok(taxNoteFor({ amount: 1200, currency: 'eur' }) === TAX_NOTE);
	ok(taxNoteFor(null) === TAX_NOTE, 'the floor is the inclusive EUR offer');
	const usd = taxNoteFor({ amount: 700, currency: 'usd' });
	ok(usd === TAX_NOTE_EXCLUSIVE);
	ok(!/VAT included/i.test(usd), 'a USD figure is labelled VAT included');
});

test('subscribe on /pricing signs in and comes back to the account page', async () => {
	const { body: html } = await renderRoute();
	const href = html.match(/href="([^"]*)"[^>]*>subscribe/)?.[1];
	ok(href, 'no subscribe link rendered');
	const url = new URL(href.replace(/&amp;/g, '&'), 'https://brnrd.dev');
	ok(url.pathname === '/login', `subscribe goes to ${url.pathname}`);
	ok(url.searchParams.get('next') === '/account', `next is ${url.searchParams.get('next')}`);
});
