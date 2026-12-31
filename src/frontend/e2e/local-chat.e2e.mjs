import { test } from 'node:test';
import { equal, deepEqual } from 'node:assert/strict';
import { open } from './harness.mjs';

test('a delayed inbox offers direct chat without adding a letter', async () => {
	const sent = [];
	const app = await open({
		site: { deployment: 'loopback', tree: null, features: [] },
		respond: async (req, res, url) => {
			if (req.method === 'POST' && url.pathname.endsWith('/letters')) sent.push('shared');
			if (url.pathname !== '/v1/loom/local') return false;
			res.setHeader('content-type', 'application/json');
			if (req.method === 'POST') {
				let body = '';
				for await (const chunk of req) body += chunk;
				sent.push(JSON.parse(body));
				res.end(JSON.stringify({ answer: 'Local response' }));
			} else res.end(JSON.stringify({ delayed: true }));
			return true;
		}
	});
	try {
		const { page } = app;
		page.setDefaultTimeout(6000);
		await page.getByText('Inbox delayed · talk here', { exact: true }).click();
		const box = page.getByRole('dialog', { name: 'Local chat' });
		await box.locator('select').selectOption('codex');
		await box.locator('textarea').fill('hello');
		await box.getByText('Send locally').click();
		await box.getByText('Local response').waitFor();
		equal(sent.length, 1);
		deepEqual(sent[0], { engine: 'codex', message: 'hello', history: [] });
		await box.getByText('Close', { exact: true }).click();
		deepEqual(app.errors, []);
	} finally {
		await app.close();
	}
});
