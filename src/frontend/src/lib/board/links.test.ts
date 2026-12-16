import { deepEqual } from 'node:assert/strict';
import { test } from 'node:test';
import { links } from './text.ts';

const hrefs = (s: string) => links(s).flatMap((r) => (r.href ? [r.href] : []));

test('an address in a message is a link; the text around it stays text, whole', () => {
	const s = 'the page: https://brnrd.dev/p/8F2E, read it';
	deepEqual(links(s), [
		{ text: 'the page: ' },
		{ text: 'https://brnrd.dev/p/8F2E', href: 'https://brnrd.dev/p/8F2E' },
		{ text: ', read it' }
	]);
	deepEqual(
		links(s)
			.map((r) => r.text)
			.join(''),
		s
	);
	deepEqual(links('no address here'), [{ text: 'no address here' }]);
	deepEqual(links(''), []);
});

test('punctuation that ends a sentence and a bracket the address did not open stay outside', () => {
	deepEqual(hrefs('see https://github.com/hugimuni-labs/brnrd/pull/3099.'), [
		'https://github.com/hugimuni-labs/brnrd/pull/3099'
	]);
	deepEqual(hrefs('(https://brnrd.dev/landing)'), ['https://brnrd.dev/landing']);
	deepEqual(hrefs('[x](https://brnrd.dev/a)!'), ['https://brnrd.dev/a']);
	deepEqual(hrefs('"https://brnrd.dev/q?a=1&b=2";'), ['https://brnrd.dev/q?a=1&b=2']);
	deepEqual(hrefs('https://en.wikipedia.org/wiki/Loom_(weaving)'), [
		'https://en.wikipedia.org/wiki/Loom_(weaving)'
	]);
	deepEqual(hrefs('two: http://a.example/x, https://b.example/y?'), [
		'http://a.example/x',
		'https://b.example/y'
	]);
});

test('only http and https; nothing else becomes a link', () => {
	deepEqual(hrefs('javascript:alert(1) ftp://x.example mailto:a@b.example file:///etc'), []);
	deepEqual(hrefs('https:// alone'), []);
	deepEqual(hrefs('xhttps://glued.example'), []);
	deepEqual(hrefs('<b>https://brnrd.dev</b>'), ['https://brnrd.dev']);
});

test("askRuns: a press's &w- tag is a run of its own, so the chat can link it", async () => {
	const { askRuns } = await import('./text.ts');
	deepEqual(askRuns('B &w-eqs4xb4uqap3'), [
		{ text: 'B ' },
		{ text: '&w-eqs4xb4uqap3', wish: 'w-eqs4xb4uqap3' }
	]);
	deepEqual(askRuns('no tag here & w-eqs4xb4uqap3'), [{ text: 'no tag here & w-eqs4xb4uqap3' }]);
	deepEqual(askRuns('(&w-eqs4xb4uqap3), then'), [
		{ text: '(' },
		{ text: '&w-eqs4xb4uqap3', wish: 'w-eqs4xb4uqap3' },
		{ text: '), then' }
	]);
});
