import { capsuleSchema, STATE_KEY, storedState } from './adapter.js';
export function registerActions(actions) {
	actions.register({
		name: 'read_brief',
		description: 'Read the fixed synthetic Fern Studio brief with line coordinates.',
		inputSchema: { type: 'object', properties: {}, additionalProperties: false },
		effect: 'read',
		timeoutMs: 10000,
		async execute() {
			const url = new URL('./brief.md', import.meta.url);
			const response = await fetch(url, { redirect: 'error' });
			if (!response.ok) throw new Error(`Brief read failed: ${response.status}`);
			const text = await response.text();
			return {
				synthetic: true,
				source: url.href,
				lines: text.split('\n').map((text, index) => ({ line: index + 1, text }))
			};
		}
	});
	actions.register({
		name: 'save_handoff',
		description:
			'After browser confirmation, save this capsule locally and read back the exact stored value. Replaces the previous capsule.',
		inputSchema: capsuleSchema,
		effect: 'irreversible',
		timeoutMs: 10000,
		execute(capsule, { requestId }) {
			if (window.handoff?.engine?.declined)
				throw new Error('Contact was declined; nothing was saved.');
			if (capsule.question && capsule.answer)
				throw new Error('An unresolved question must have an empty answer; clear the question when answering.');
			const state = {
				version: 1,
				capsule,
				requestId,
				savedAt: new Date().toISOString(),
				testDouble: window.handoff.engine.mode !== 'real',
				callsAtSave: window.handoff.engine.inference.calls
			};
			localStorage.setItem(STATE_KEY, JSON.stringify(state));
			const readBack = storedState();
			if (JSON.stringify(readBack) !== JSON.stringify(state))
				throw new Error('Local read-back did not match.');
			window.dispatchEvent(new Event('handoff-saved'));
			return { ok: true, requestId, savedAt: readBack.savedAt, readBack: readBack.capsule };
		}
	});
}
