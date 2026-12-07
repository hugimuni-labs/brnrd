<script lang="ts">
	import Landing from '$lib/Landing.svelte';
	import { mountLandingScene } from '$lib/landingScene/mount';
	import { page } from '$app/state';
	import { HOME_TITLE, SOCIAL_IMAGE } from '$lib/seo';

	// The landing at its own address, for a signed-in reader whose / is the board.
	let landing = $state<HTMLDivElement>();
	$effect(() => {
		if (page.url.searchParams.get('scene') === '0') return;
		const content = landing?.firstElementChild;
		if (content instanceof HTMLElement) return mountLandingScene(content);
	});
</script>

<svelte:head>
	<title>{HOME_TITLE}</title>
	<meta property="og:title" content={HOME_TITLE} />
	<meta property="og:image" content={SOCIAL_IMAGE} />
	<link rel="canonical" href="https://brnrd.dev/" />
</svelte:head>

<div bind:this={landing} data-landing class="contents"><Landing /></div>
