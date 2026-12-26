<script lang="ts">
	import Landing from '$lib/Landing.svelte';

	import { HOME_TITLE, SOCIAL_IMAGE } from '$lib/seo';

	// The landing at its own address, for a signed-in reader whose / is the board.
</script>

<svelte:head>
	<title>{HOME_TITLE}</title>
	<meta property="og:title" content={HOME_TITLE} />
	<meta property="og:image" content={SOCIAL_IMAGE} />
	<link rel="canonical" href="https://brnrd.dev/" />
</svelte:head>

<div data-landing class="contents"><Landing /></div>
