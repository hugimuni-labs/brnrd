<script lang="ts">
	import { onMount } from 'svelte';
	let delayed = $state(false);
	let dialog: HTMLDialogElement;
	let engine = $state('');
	let message = $state('');
	let history = $state<{ question: string; answer: string }[]>([]);
	let failure = $state('');
	let busy = $state(false);
	const url = '/v1/loom/local';
	onMount(() => {
		if (!['localhost', '127.0.0.1'].includes(location.hostname)) return;
		async function check() {
			try {
				const response = await fetch(url, { cache: 'no-store', signal: AbortSignal.timeout(5000) });
				if (response.ok) delayed = (await response.json()).delayed === true;
			} catch {
				/* Older boards have no local endpoint. */
			}
		}
		void check();
		const timer = setInterval(check, 15000);
		return () => clearInterval(timer);
	});
	async function send(event: SubmitEvent) {
		event.preventDefault();
		if (busy || !engine || !message.trim()) return;
		busy = true;
		failure = '';
		try {
			const response = await fetch(url, {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({ engine, message, history: history.slice(-10) }),
				signal: AbortSignal.timeout(130000)
			});
			const result = await response.json();
			if (typeof result.answer !== 'string') {
				failure = result.failure || 'No answer. Nothing queued.';
				return;
			}
			history.push({ question: message, answer: result.answer });
			message = '';
		} catch {
			failure = 'Connection lost. Nothing was queued in the shared inbox.';
		} finally {
			busy = false;
		}
	}
</script>

{#if delayed || history.length || busy || message}
	<button class="local" type="button" onclick={() => dialog.showModal()}
		>{delayed ? 'Inbox delayed · talk here' : 'Local chat'}</button
	>
{/if}
<dialog bind:this={dialog} aria-label="Local chat">
	<button class="close" type="button" onclick={() => dialog.close()}>Close</button>
	<h2>Talk on this computer</h2>
	<p>
		Only this conversation goes to your chosen provider. It uses your quota. No shared actions or
		replay. Anything already sent to the inbox stays there.
	</p>
	{#each history as turn (turn)}
		<p><strong>You</strong><br />{turn.question}</p>
		<p><strong>brnrd</strong><br />{turn.answer}</p>
	{/each}
	<form onsubmit={send}>
		<label
			>Provider <select bind:value={engine} disabled={busy || history.length > 0}
				><option value="">Choose…</option><option value="codex">Codex</option><option value="claude"
					>Claude</option
				></select
			></label
		>
		<textarea
			aria-label="Local message"
			bind:value={message}
			maxlength="16000"
			disabled={busy}
			rows="4"></textarea>
		<button type="submit" disabled={!engine || busy || !message.trim()}
			>{busy ? 'Waiting…' : 'Send locally'}</button
		>
		{#if history.length}<button
				type="button"
				disabled={busy}
				onclick={() => {
					history = [];
					message = '';
					failure = '';
					engine = '';
				}}>Clear chat</button
			>{/if}
		{#if failure}<p role="alert">{failure}</p>{/if}
	</form>
</dialog>

<style>
	.local {
		color: #a13d08;
		font-weight: bold;
	}
	dialog {
		width: min(32rem, 90vw);
		max-height: 80vh;
		margin: auto;
		padding: 1.25rem;
		background: Canvas;
		color: CanvasText;
		border: 1px solid;
		font: 1rem/1.45 system-ui;
	}
	dialog::backdrop {
		background: #12121270;
	}
	.close {
		float: right;
	}
	h2 {
		font-weight: 700;
	}
	p {
		white-space: pre-wrap;
		overflow-wrap: anywhere;
		margin: 1rem 0;
	}
	textarea {
		display: block;
		width: 100%;
		margin: 0.75rem 0;
		padding: 0.5rem;
		border: 1px solid;
	}
	dialog button,
	select {
		border: 1px solid;
		padding: 0.25rem 0.5rem;
	}
	button:disabled {
		opacity: 0.55;
	}
</style>
