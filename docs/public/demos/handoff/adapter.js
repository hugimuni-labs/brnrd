import { withoutKey, defaultMaxTokens } from './settings.js';
// Handoff adapter. Reference interpreter remains unchanged; policies are ours.
import { Engine } from './runtime/engine.js';
import { AgentNetwork, validateNetwork } from './runtime/kernel.js';
import { parseHocon } from './runtime/hocon.js';
import { checkSchema } from './runtime/actions.js';

export const STATE_KEY = 'brnrd-handoff-v1';
export const BUDGET_KEY = 'brnrd-handoff-calls-v1';
export const CANARY = 'PRIVATE_CANARY_6a2539';
export const TEST_CREDENTIAL = 'NOT_A_SECRET_TEST_CREDENTIAL_58e2';
export const MAX_CALLS = 12;
export const OUTCOME =
	'Turn the fictional Fern Studio redesign brief into a decision-ready handoff; flag what you still need from me.';
export const capsuleSchema = {
	type: 'object',
	additionalProperties: false,
	properties: {
		outcome: { type: 'string', minLength: 1, maxLength: 500 },
		summary: { type: 'string', minLength: 1, maxLength: 2000 },
		question: { type: 'string', maxLength: 300 },
		answer: { type: 'string', maxLength: 500 },
		sources: { type: 'array', minItems: 1, maxItems: 4, items: { type: 'string', maxLength: 300 } }
	},
	required: ['outcome', 'summary', 'question', 'answer', 'sources']
};

export function validateGraph(config, manifest, isTop) {
	if (!config || !Array.isArray(config.tools) || !config.tools.length || config.tools.length > 12)
		throw new Error('Invalid graph: tools must be a nonempty bounded array.');
	const names = new Set();
	for (const agent of config.tools) {
		if (
			!agent ||
			typeof agent.name !== 'string' ||
			!/^[A-Za-z][A-Za-z0-9_]{0,59}$/.test(agent.name) ||
			names.has(agent.name)
		)
			throw new Error('Invalid graph: duplicate or missing agent name.');
		names.add(agent.name);
		if (!Array.isArray(agent.tools || []) || (agent.tools || []).length > 8)
			throw new Error('Invalid graph: invalid tool references.');
		if (
			agent.class ||
			agent.args?.url ||
			(agent.toolbox && !/^website_(read_brief|save_handoff)$/.test(agent.toolbox))
		)
			throw new Error('Unsupported executable definition.');
		if (!agent.toolbox) {
			if (typeof agent.instructions !== 'string' || !agent.instructions.trim())
				throw new Error('Invalid graph: missing instructions.');
			checkSchema(agent.function?.parameters);
		}
		if (agent.allow && JSON.stringify(agent.allow) !== '{}')
			throw new Error('Private context forwarding is disabled in this demo.');
	}
	if (manifest.coded_tools || (!isTop && manifest.actions))
		throw new Error('Peer code and cross-site actions are disabled.');
	const network = new AgentNetwork(config, manifest.networks[0].name);
	const errors = validateNetwork(network).errors;
	if (errors.length) throw new Error(`Invalid graph: ${errors.join('; ')}`);
	if (network.findFrontMan() !== manifest.networks[0].front_man)
		throw new Error('Invalid front agent.');
	return network;
}

// Shared call budget: visitor-selected browser router, or explicit local harness.
export class InferenceBudget {
	constructor(limit = MAX_CALLS) {
		this.limit = limit;
		this.calls = 0;
		this.active = 0;
		this.maxActive = 0;
	}
	async call(client, input) {
		if (this.calls >= this.limit) throw new Error(`Model-call budget exhausted (${this.limit}).`);
		if (this.active >= 2) throw new Error('Inference concurrency budget exhausted (2).');
		this.calls++;
		this.onCount?.(this.calls);
		this.active++;
		this.maxActive = Math.max(this.active, this.maxActive);
		try {
			return await client.chat({
				...input,
				signal: AbortSignal.any([
					...(input.signal ? [input.signal] : []),
					AbortSignal.timeout(45000)
				])
			});
		} finally {
			this.active--;
		}
	}
}

export class HandoffEngine extends Engine {
	constructor(options) {
		super({
			...options,
			byokKey: options.setup?.key,
			routerOverride: options.mode === 'funded' ? options.relayUrl : options.setup?.router,
			modelOverride: options.setup?.model
		});
		this.mode = options.mode || 'real';
		this.maxTokens =
			options.setup?.maxTokens ||
			defaultMaxTokens(options.setup?.model || (options.mode === 'funded' ? options.model : ''));
		this.visitorId = options.visitorId;
		this.runId = options.runId;
		const secret = options.setup?.key;
		const emit = this.trace._emit.bind(this.trace);
		this.trace._emit = (event) => emit(withoutKey(event, secret));
		this.inference = new InferenceBudget();
		this.inference.calls = Number(localStorage.getItem(BUDGET_KEY) || 0);
		this.inference.onCount = (calls) => localStorage.setItem(BUDGET_KEY, String(calls));
		this.approvedOrigins = new Set();
		this.declined = false;
		this.resumeMode = false;
		this.resumeForcePending = false;
	}
	askVisitor(ask, composition = null) {
		return super.askVisitor(async () => {
			if (this.declined) throw new Error('Contact was declined; the run stopped with no peer contact and no save.');
			return ask();
		}, composition);
	}
	async runTurn(userText, options = {}) {
		// A new turn may start after a declined run and Clear local run. Reset first.
		this.declined = false;
		// An answered question resumes the saved capsule. Offer only the save tool and force
		// it with tool_choice so the model cannot repeat tools or answer in prose claiming a save.
		if (typeof userText !== 'string' || !userText.startsWith('RESUME:') || !this.top?.network)
			return super.runTurn(userText, options);
		let expected = null;
		try {
			expected = JSON.parse(userText.slice(7));
		} catch {}
		const network = this.top.network;
		const original = network.getAgentSpec.bind(network);
		network.getAgentSpec = (name) => {
			const spec = original(name);
			return name === 'front' && spec ? { ...spec, tools: ['website_save_handoff'] } : spec;
		};
		this.resumeMode = true;
		this.resumeForcePending = true;
		try {
			const result = await super.runTurn(userText, options);
			const state = storedState();
			const saved =
				expected &&
				state?.capsule?.question === '' &&
				state?.capsule?.answer === expected.answer;
			if (!saved)
				throw new Error(
					'Nothing was saved: website_save_handoff was not called. Press Continue this handoff to retry.'
				);
			return result;
		} finally {
			this.resumeMode = false;
			this.resumeForcePending = false;
			network.getAgentSpec = original;
		}
	}
	async _compile(base, manifest, entry, options = {}) {
		if (!Array.isArray(manifest.networks) || manifest.networks.length !== 1)
			throw new Error('Invalid manifest network index.');
		const isTop = options.isTop === true;
		if (isTop) {
			manifest.llm_router =
				this.mode === 'harness'
					? { base_url: `${location.origin}/api/demos/handoff`, mock: true }
					: this.mode === 'funded'
						? {
								base_url: this.routerOverride,
								byok_router: this.routerOverride,
								publisher_funded: true,
								mock: false
							}
						: { base_url: this.routerOverride, byok_router: this.routerOverride, mock: false };
			this.top.manifest = manifest;
		}
		if (entry.name !== (isTop ? 'handoff' : 'client_constraints'))
			throw new Error('Exact network-name mismatch.');
		if (!isTop && !this.approvedOrigins.has(new URL(base).origin))
			throw new Error('Peer contact was not approved.');
		// Refuse redirects rather than silently contact an unapproved destination.
		const url = new URL(entry.hocon, `${base}/`);
		if (url.origin !== new URL(base).origin)
			throw new Error('Network artifact must stay on its publishing origin.');
		const response = await fetch(url, {
			redirect: 'error',
			credentials: 'omit',
			signal: AbortSignal.timeout(10000)
		});
		if (!response.ok) throw new Error(`Network fetch failed: ${response.status}`);
		const text = await response.text();
		if (text.length > 65536) throw new Error('Network exceeds 64 KB.');
		JSON.parse(text, (key, value) => {
			if (['__proto__', 'constructor', 'prototype'].includes(key))
				throw new Error('Unsafe graph key.');
			return value;
		});
		validateGraph(parseHocon(text), manifest, isTop);
		// Pin the bytes just validated: super._compile uses the reference parser and
		// validator on exactly this immutable config, not a second network fetch.
		const compiled = await this.compileValidated(base, manifest, entry, text, options);
		const client = compiled.llm;
		if (this.mode !== 'harness' && client.baseUrl !== this.routerOverride)
			throw new Error('Peer attempted to change the caller router.');
		client.maxTokens = this.maxTokens;
		client.secret = this.byokKey;
		// Try-free mode sends only opaque visitor/run ids; never a credential.
		if (this.mode === 'funded')
			client.extraHeaders = {
				'X-Handoff-Visitor': this.visitorId,
				'X-Handoff-Run': this.runId
			};
		const chat = client.chat.bind(client);
		client.chat = async (input) => {
			if (this.declined) throw new Error('Contact was declined; the run stopped with no peer contact and no save.');
			try {
				const force =
					this.resumeMode &&
					this.resumeForcePending &&
					input.tools?.some((t) => t.function?.name === 'website_save_handoff');
				const callInput = force
					? { ...input, toolChoice: { type: 'function', function: { name: 'website_save_handoff' } } }
					: input;
				const reply = await withoutKey(await chat(callInput), this.byokKey);
				if (force) this.resumeForcePending = false;
				return reply;
			} catch (error) {
				/* eslint-disable preserve-caught-error -- Raw provider causes may contain credentials; retain a sanitized cause only. */
				throw new Error(withoutKey(String(error.message), this.byokKey), {
					cause: withoutKey(String(error), this.byokKey)
				});
				/* eslint-enable preserve-caught-error */
			}
		};
		compiled.llm = { ...client, chat: (input) => this.inference.call(client, input) };
		return compiled;
	}
	_assertAllowedPeer(target, manifest = this.top?.manifest) {
		if (!(manifest?.allowed_peers || []).includes(new URL(target).origin))
			throw new Error('Denied origin.');
		return super._assertAllowedPeer(target, manifest);
	}
	async compileValidated(base, manifest, entry, text, options) {
		// This hook is the sole small reference-engine patch (see PATCHES.md).
		return super._compile(base, manifest, entry, { ...options, validatedText: text });
	}
	async requestConsent(info, composition) {
		if (!this.onConsent) return 'decline';
		const peer = (this.top.manifest.allowed_peers || []).find(
			(origin) => new URL(origin).host === info.peerOrigin
		);
		if (!peer) throw new Error('Denied origin.');
		const decision = await super.requestConsent(info, composition);
		if (decision === 'allow') this.approvedOrigins.add(new URL(peer).origin);
		else this.declined = true;
		return decision;
	}
}

export function storedState() {
	const raw = localStorage.getItem(STATE_KEY);
	return raw ? JSON.parse(raw) : null;
}
export function markdown(state) {
	const c = state.capsule;
	return `# Client-brief handoff\n\nSynthetic fixture · browser adapter · ${state.testDouble ? 'LOCAL TEST DOUBLE: not a model answer' : 'inference'}\n\n## Outcome\n${c.outcome}\n\n## Evidence\n${c.summary}\n\n${c.sources.map((s) => `- ${s}`).join('\n')}\n\n## Unanswered question\n${c.question || 'None: answered below.'}\n\n## Answer\n${c.answer || 'Awaiting your answer.'}\n\n## Receipt\nLocal save ${state.requestId}; read back at ${state.savedAt}. Inference-shaped calls across this local run: ${Number(localStorage.getItem(BUDGET_KEY) || 0)}.\n\nExport only. No resident was contacted. This page does no work while closed.\n`;
}
