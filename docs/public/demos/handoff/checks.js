import {
	HandoffEngine,
	InferenceBudget,
	validateGraph,
	STATE_KEY,
	BUDGET_KEY,
	CANARY,
	TEST_CREDENTIAL,
	OUTCOME,
	storedState
} from './adapter.js';
import { reviewActions } from './runtime/action-transport.js';
import { RemoteRegistry } from './runtime/remote.js';
const results = [];
const output = document.getElementById('results');
function assert(value, message) {
	if (!value) throw new Error(message);
}
async function check(name, run) {
	try {
		const receipt = await run();
		results.push({ name, passed: true, receipt });
	} catch (error) {
		results.push({ name, passed: false, error: error.message });
	}
	output.textContent = JSON.stringify(results, null, 2);
}
async function refuses(run, pattern) {
	try {
		await run();
	} catch (error) {
		assert(pattern.test(error.message), `Unexpected failure: ${error.message}`);
		return error.message;
	}
	throw new Error('The operation was accepted.');
}
function approve(info) {
	return Promise.resolve(
		confirm(
			`Allow contact with ${info.peerOrigin}? Purpose: ${info.requestText}. Public constraints only; private context is not forwarded.`
		)
			? 'allow'
			: 'decline'
	);
}
async function runChecks() {
	results.length = 0;
	localStorage.removeItem(STATE_KEY);
	localStorage.removeItem(BUDGET_KEY);
	const engine = new HandoffEngine({
		mode: 'harness',
		originUrl: new URL('./', import.meta.url).href.replace(/\/$/, '')
	});
	window.handoff = { engine };
	engine.onConsent = approve;
	engine.onActionConfirm = (items) =>
		reviewActions(items, 'Check: confirm the local handoff write');
	await engine.loadTop();
	const config = structuredClone(engine.top.network.config);
	const manifest = engine.top.manifest;
	await check('invalid graph rejected before inference', () =>
		refuses(
			() => validateGraph({ ...config, tools: [...config.tools, config.tools[0]] }, manifest, true),
			/duplicate/
		)
	);
	await check('composition cycle rejected', () =>
		refuses(
			() =>
				engine.resolveRemote(
					`${engine.top.base}/handoff`,
					[RemoteRegistry.keyOf(engine.top.base, 'handoff')],
					null,
					{ allowed_peers: [location.origin] },
					engine.top.base
				),
			/cycle/
		)
	);
	await check('exhausted model budget makes zero HTTP calls', async () => {
		let calls = 0;
		const budget = new InferenceBudget(0);
		const message = await refuses(
			() =>
				budget.call(
					{
						chat: () => {
							calls++;
						}
					},
					{}
				),
			/budget exhausted/
		);
		assert(calls === 0, 'Call reached the client');
		return message;
	});
	await check('denied origin rejected before manifest fetch', () =>
		refuses(
			() =>
				engine.resolveRemote(
					'https://denied.invalid/forbidden',
					[],
					null,
					manifest,
					engine.top.base
				),
			/Denied origin/
		)
	);
	await check(
		'internal delegation, grounded read, second-origin composition, confirmed write',
		async () => {
			await engine.runTurn(OUTCOME, {
				slyData: { canary: CANARY, testCredential: TEST_CREDENTIAL }
			});
			const state = storedState();
			assert(state?.capsule.question, 'Unanswered question was not saved');
			const spans = [...engine.trace.spans.values()];
			assert(
				spans.some((s) => s.kind === 'agent' && s.agent === 'evidence'),
				'No internal agent call'
			);
			assert(
				spans.some((s) => s.kind === 'remote_call' && s.status === 'ok'),
				'No successful second-origin composition'
			);
			assert(
				state.capsule.sources.some((s) => s.includes('brief.md') && s.includes('lines')),
				'Missing grounded coordinates'
			);
			return {
				calls: engine.inference.calls,
				requestId: state.requestId,
				question: state.capsule.question
			};
		}
	);
	await check('exact peer network-name mismatch rejected', async () => {
		const base = (await fetch('links.json').then((r) => r.json())).networks.handoff
			.client_constraints;
		return refuses(
			() =>
				engine.resolveRemote(
					base.replace(/client_constraints$/, 'wrong_name'),
					[],
					null,
					manifest,
					engine.top.base
				),
			/No published network named/
		);
	});
	await check(
		'private-context and test-credential canaries absent from HTTP and trace',
		async () => {
			const status = await fetch('/api/demos/handoff/status').then((r) => r.json());
			const text = JSON.stringify({ records: status.records, trace: engine.trace.export() });
			assert(!text.includes(CANARY) && !text.includes(TEST_CREDENTIAL), 'Canary leaked');
			assert(!status.records.some((r) => r.authorizationPresent), 'Unexpected authorization');
			return 'Neither canary value appears in recorded requests or trace; no Authorization header observed.';
		}
	);
	document.getElementById('trace').textContent = JSON.stringify(engine.trace.export(), null, 2);
	document.getElementById('status').textContent = results.every((r) => r.passed)
		? 'All checks passed against the local test double.'
		: 'A check failed. Inspect its receipt.';
	window.checkResults = results;
}
document.getElementById('run').onclick = () =>
	runChecks().catch((error) => {
		document.getElementById('status').textContent = error.message;
	});
