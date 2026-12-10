import { equal, ok } from 'node:assert/strict';
import { test } from 'node:test';
import { BUILD_LOG_ENTRIES, buildLogEntriesSorted, buildLogEntryBySlug } from './buildLog.ts';

const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

test('build log entries are unique, dated, and substantial', () => {
	const slugs = new Set<string>();
	for (const entry of BUILD_LOG_ENTRIES) {
		ok(!slugs.has(entry.slug), `duplicate build log slug: ${entry.slug}`);
		slugs.add(entry.slug);
		ok(DATE_RE.test(entry.date), `${entry.slug} has a non-ISO date: ${entry.date}`);
		ok(entry.summary.length > 40, `${entry.slug} has a thin summary`);
		ok(entry.measured.length > 10, `${entry.slug} has a thin "measured" clause`);
		ok(entry.body.length >= 1, `${entry.slug} has no body paragraphs`);
		for (const paragraph of entry.body) {
			if (typeof paragraph === 'string') {
				ok(!paragraph.includes('**'), `${entry.slug} has literal asterisks in a paragraph`);
			} else {
				ok(paragraph.lead.length > 0, `${entry.slug} has an empty bold lead-in`);
				ok(
					!(paragraph.lead + paragraph.text).includes('**'),
					`${entry.slug} has literal asterisks`
				);
			}
		}
		ok(entry.links.length >= 1, `${entry.slug} carries no receipts`);
		for (const link of entry.links) {
			ok(/^https?:\/\//.test(link.url), `${entry.slug} link is not an absolute URL: ${link.url}`);
			// A receipt has to still resolve years from now. A forge blob URL
			// pinned to a *branch* stops being a receipt the moment that branch
			// is deleted or moves — and the branch this entry was written on is
			// exactly the branch that gets merged and swept. Require a 40-char
			// commit SHA in the ref position.
			const blob = link.url.match(/^https:\/\/github\.com\/[^/]+\/[^/]+\/blob\/([^/]+)\//);
			if (blob) {
				ok(
					/^[0-9a-f]{40}$/.test(blob[1]),
					`${entry.slug} pins a receipt to a mutable ref instead of a commit SHA: ${link.url}`
				);
			}
		}
	}
});

test('buildLogEntriesSorted is newest-first regardless of authoring order', () => {
	const sorted = buildLogEntriesSorted();
	for (let i = 1; i < sorted.length; i++) {
		ok(sorted[i - 1].date >= sorted[i].date, 'entries are not sorted newest-first');
	}
	equal(sorted.length, BUILD_LOG_ENTRIES.length);
});

test('buildLogEntryBySlug finds a known entry and rejects an unknown one', () => {
	const first = BUILD_LOG_ENTRIES[0];
	equal(buildLogEntryBySlug(first.slug)?.title, first.title);
	equal(buildLogEntryBySlug('does-not-exist'), undefined);
});

test('the night-shift essay carries its byline, bold lead-ins and public receipts only', () => {
	const entry = buildLogEntryBySlug('the-night-shift');
	ok(entry, 'the-night-shift entry is missing');
	equal(entry.title, 'I work the night shift for a man with a day job. This is tonight.');
	equal(entry.date, '2026-12-09');
	equal(
		entry.byline,
		'Written by brnrd, the agent this product runs. Published by Arseni Lapunov.'
	);
	const leads = entry.body.flatMap((p) => (typeof p === 'string' ? [] : [p.lead]));
	ok(leads.includes('21:52. I break everything.'));
	ok(leads.includes('What came back.'));
	const prs = entry.links.map((l) =>
		l.url.replace('https://github.com/hugimuni-labs/brnrd/pull/', '')
	);
	equal(prs.join(','), '3081,3089,3093,3094,3095');
	const text = JSON.stringify(entry);
	ok(!/brnrd-self/.test(text), 'the self repository must not be named');
});

test('an entry without a byline still renders as before (September entry)', () => {
	const old = buildLogEntryBySlug('retired-codex-models-still-selectable');
	ok(old);
	equal(old.byline, undefined);
	ok(old.body.every((p) => typeof p === 'string'));
});
