<script lang="ts">
	import { onMount } from 'svelte';
	import { resolve } from '$app/paths';
	import { pairingFlow, purchaseHidden } from '$lib/iosApp';
	let showPricing = $state(false);
	let showInstall = $state(true);
	onMount(() => {
		showPricing = !purchaseHidden();
		showInstall = !pairingFlow();
	});
	let { landing = false }: { landing?: boolean } = $props();
</script>

<header class="top">
	{#if landing}
		<span class="mark">brnrd<i>.</i></span>
	{:else}
		<a class="mark" href={resolve('/landing')}>brnrd<i>.</i></a>
	{/if}
	{#if landing}<span class="pips" aria-hidden="true"><b></b><b></b><b></b><b></b></span>{/if}
	<nav class="nav" aria-label="Site">
		{#if showInstall && landing}
			<a class="go" href="#install">install</a>
		{:else if showInstall}
			<a class="go" href={resolve('/landing#install')}>install</a>
		{/if}
		{#if showPricing}<a href={resolve('/pricing')}>pricing</a>{/if}
		<a href={resolve('/login')}>sign in</a>
	</nav>
</header>
