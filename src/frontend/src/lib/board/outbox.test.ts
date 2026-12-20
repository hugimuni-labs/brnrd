import { deepEqual, equal, rejects } from 'node:assert/strict';
import { test } from 'node:test';
import { directSend, keepOrSend, type Queued } from './outbox.ts';

const letter = (o: Partial<Queued> = {}): Queued => ({
	id: 'draft-1',
	owner: 'owner-1',
	body: 'hello from the phone',
	at: '2026-12-18T00:57:00.000Z',
	extra: { from_draft: 'draft-1' },
	files: [],
	...o
});

const ownerResponse = (owner = 'owner-1') =>
	new Response(JSON.stringify({ owner }), {
		status: 200,
		headers: { 'content-type': 'application/json' }
	});

test('a queue write the device refuses still sends the letter directly', async () => {
	const posted: { q: Queued; tokens: string[] }[] = [];
	const uploaded: string[] = [];
	const q = letter({
		body: 'never blocked by a full phone',
		files: [
			{
				id: 'f1',
				name: 'proof.txt',
				type: 'text/plain',
				bytes: new File(['proof'], 'proof.txt', { type: 'text/plain' })
			}
		]
	});
	const sent = await keepOrSend(
		q,
		async () => {
			throw new DOMException('storage is full', 'QuotaExceededError');
		},
		(item) =>
			directSend(item, {
				base: '/v1/loom',
				fetch: async () => ownerResponse(),
				upload: async (file, owner) => {
					uploaded.push(`${owner}:${file.name}`);
					return 'token-1';
				},
				post: async (item, tokens) => {
					posted.push({ q: item, tokens });
					return { id: 'letter-1', thread: 'inbox' };
				}
			})
	);
	deepEqual(sent, { queued: false, sent: { id: 'letter-1', thread: 'inbox' } });
	equal(posted.length, 1);
	equal(posted[0].q.body, 'never blocked by a full phone');
	deepEqual(posted[0].tokens, ['token-1']);
	deepEqual(uploaded, ['owner-1:proof.txt']);
});

test('a letter the queue keeps is not sent directly', async () => {
	let sends = 0;
	const kept = await keepOrSend(
		letter(),
		async () => undefined,
		async () => {
			sends++;
			return { id: 'direct' };
		}
	);
	deepEqual(kept, { queued: true });
	equal(sends, 0);
});

test('a direct send that fails says so and leaves the message and files to stay', async () => {
	await rejects(
		directSend(letter(), {
			base: '/v1/loom',
			fetch: async () => ownerResponse(),
			upload: async () => 'token-1',
			post: async () => {
				throw new Error('not sent: test refusal');
			}
		}),
		/not sent: test refusal; message and files stay here/
	);
	await rejects(
		directSend(letter(), {
			base: '/v1/loom',
			fetch: async () => ownerResponse('another-owner'),
			upload: async () => 'token-1',
			post: async () => ({ id: 'never' })
		}),
		/account changed; message and files stay here/
	);
	await rejects(
		directSend(letter(), {
			base: '/v1/loom',
			fetch: async () => {
				throw new TypeError('offline');
			},
			upload: async () => 'token-1',
			post: async () => ({ id: 'never' }),
			offline: () => true
		}),
		/offline: not sent; message and files stay here/
	);
});
