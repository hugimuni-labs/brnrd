<script lang="ts">
	import { onMount } from 'svelte';

	type Session = { id: string; label: string; created_at: string };
	const endpoint = '/v1/accounts/ios-sessions';
	let sessions = $state<Session[] | null>(null);
	let error = $state('');
	let revoking = $state<string | null>(null);

	async function load() {
		try {
			const response = await fetch(endpoint);
			if (!response.ok) throw new Error();
			sessions = await response.json();
		} catch {
			error = 'Could not load connected iPhones.';
		}
	}

	async function revoke(id: string) {
		revoking = id;
		error = '';
		try {
			const response = await fetch(`${endpoint}/${encodeURIComponent(id)}`, { method: 'DELETE' });
			if (!response.ok) throw new Error();
			sessions = sessions?.filter((session) => session.id !== id) ?? [];
		} catch {
			error = 'Could not revoke this iPhone.';
		} finally {
			revoking = null;
		}
	}

	onMount(() => {
		void load();
	});
</script>

<section aria-label="Connected iPhones">
	<h2>Connected iPhones</h2>
	{#if error}<p class="warn" role="status">{error}</p>{/if}
	{#if sessions?.length === 0}
		<p class="dim">No iPhones connected.</p>
	{:else if sessions}
		<ul>
			{#each sessions as session (session.id)}
				<li>
					{session.label} · {session.created_at.slice(0, 10)}
					<button type="button" disabled={revoking !== null} onclick={() => revoke(session.id)}>
						Revoke {session.label}
					</button>
				</li>
			{/each}
		</ul>
	{/if}
</section>
