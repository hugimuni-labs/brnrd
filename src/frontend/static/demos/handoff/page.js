import { HandoffEngine, storedState, markdown, OUTCOME, STATE_KEY, BUDGET_KEY } from './adapter.js';
import { reviewActions } from './runtime/action-transport.js';
const $ = (id) => document.getElementById(id);
let engine;
function render() {
	const state = storedState();
	$('continuity').hidden = !state;
	$('start').hidden = !!state;
	if (state) {
		$('question').textContent = state.capsule.question || 'The missing decision is answered.';
		$('summary').textContent = state.capsule.summary;
		$('sources').replaceChildren(
			...state.capsule.sources.map((source) => {
				const li = document.createElement('li');
				li.textContent = source;
				return li;
			})
		);
		$('answer-form').hidden = !state.capsule.question;
		$('answered').textContent = state.capsule.answer ? `Your answer: ${state.capsule.answer}` : '';
	}
	if (engine)
		$('call-count').textContent =
			`Inference-shaped calls: ${engine.inference.calls}/8 across this local run. All handled by the local test double.`;
}
export function consent(info) {
	return new Promise((resolve) => {
		const dialog = document.createElement('dialog');
		const title = document.createElement('h2');
		title.textContent = 'Read public client constraints?';
		const text = document.createElement('p');
		text.textContent = `Destination: ${info.peerOrigin}. Purpose: ${info.requestText}. This loads a public graph and runs it here with the caller’s inference route. No private context is forwarded.`;
		const yes = document.createElement('button');
		yes.textContent = 'Allow this contact';
		const no = document.createElement('button');
		no.textContent = 'Decline contact';
		const finish = (value) => {
			dialog.close();
			dialog.remove();
			resolve(value);
		};
		yes.onclick = () => finish('allow');
		no.onclick = () => finish('decline');
		dialog.addEventListener('cancel', (event) => {
			event.preventDefault();
			finish('decline');
		});
		dialog.append(title, text, yes, no);
		document.body.append(dialog);
		dialog.showModal();
	});
}
async function run(text) {
	$('start').disabled = true;
	$('clear').disabled = true;
	$('answer-form').querySelector('button').disabled = true;
	$('status').textContent = 'Local test harness running…';
	try {
		const result = await engine.runTurn(text);
		$('status').textContent = result.text;
	} catch (error) {
		$('status').textContent = `Stopped: ${error.message}`;
	} finally {
		render();
		$('start').disabled = false;
		$('clear').disabled = false;
		$('answer-form').querySelector('button').disabled = false;
	}
}
$('start').onclick = () => run(OUTCOME);
$('answer-form').onsubmit = (event) => {
	event.preventDefault();
	run(`RESUME:${JSON.stringify({ capsule: storedState().capsule, answer: $('answer').value })}`);
};
$('export').onclick = () => {
	const url = URL.createObjectURL(new Blob([markdown(storedState())], { type: 'text/markdown' }));
	const a = document.createElement('a');
	a.href = url;
	a.download = 'client-brief-handoff.md';
	a.click();
	setTimeout(() => URL.revokeObjectURL(url), 1000);
};
$('clear').onclick = () => {
	localStorage.removeItem(STATE_KEY);
	localStorage.removeItem(BUDGET_KEY);
	location.reload();
};
window.addEventListener('handoff-saved', render);
try {
	render();
	if (!['127.0.0.1', 'localhost'].includes(location.hostname))
		throw new Error('This slice is local-only; real inference is not configured.');
	const status = await fetch('/api/demos/handoff/status').then((r) => r.json());
	if (status.testDouble !== true) throw new Error('A labelled local test server is required.');
	engine = new HandoffEngine({ originUrl: new URL('./', import.meta.url).href.replace(/\/$/, '') });
	engine.onConsent = consent;
	engine.onActionConfirm = (items) => reviewActions(items, 'Save this handoff in this browser?');
	window.handoff = { engine };
	engine.trace.addEventListener('event', () => {
		$('trace').textContent = JSON.stringify(engine.trace.export(), null, 2);
		render();
	});
	await engine.loadTop();
	$('start').disabled = false;
	$('status').textContent = 'Ready. Local test double only; no model has answered.';
	render();
} catch (error) {
	$('status').textContent = `Unavailable: ${error.message}`;
}
