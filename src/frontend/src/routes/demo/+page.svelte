<script lang="ts">
	import { onMount } from 'svelte';
	import Board from '$lib/board/ui/Board.svelte';
	import { demoArtifacts, demoParts } from '$lib/board/demo';

	let mounted = $state(false);
	onMount(() => {
		document.documentElement.classList.add('board');
		mounted = true;
		return () => document.documentElement.classList.remove('board');
	});
</script>

<svelte:head>
	<title>Demo · brnrd</title>
	<meta
		http-equiv="content-security-policy"
		content="connect-src 'none'; form-action 'none'; img-src 'self' data: blob:"
	/>
</svelte:head>

{#if mounted}
	<Board get={demoParts} demo {demoArtifacts} />
{/if}
