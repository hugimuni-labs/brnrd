<script lang="ts">
	import PublicPage from '$lib/PublicPage.svelte';
	import { onMount } from 'svelte';
	import { browser } from '$app/environment';
	import { site, loadSite, cloudOnly } from '$lib/site';
	import JsonLd from '$lib/JsonLd.svelte';
	import { searchMetadata } from '$lib/searchMetadata';
	import { page } from '$app/state';
	import './layout.css';
	import { markBooted } from '$lib/boot';
	import { cached } from '$lib/board/cache';
	import { outbound } from '$lib/outbound';
	import { canonicalUrl, hasCanonicalMeta, isIndexablePath, normalizePathname } from '$lib/seo';

	let { children } = $props();

	let currentPath = $derived(normalizePathname(page.url.pathname));
	let indexable = $derived(isIndexablePath(currentPath));
	let canonicalMeta = $derived(hasCanonicalMeta(currentPath));
	let canonical = $derived(canonicalUrl(currentPath));
	let search = $derived(searchMetadata(currentPath));

	// Boot glitch (kb/design-brand-visual-language.md §3): a real spec,
	// named in enough detail to be checkable, never built until this pass.
	// `_` -> `b_d` -> `br_rd` -> `brnrd` -glitch-> `bRnЯd` — each frame adds
	// one letter-pair symmetrically around the underscore cursor (the
	// mirror axis `b`/`d` and `R`/`Я` already share), then the final frame
	// gets a brief chromatic flicker before the overlay lifts. Skipped
	// entirely under prefers-reduced-motion rather than just shortened —
	// the letters-converging motion *is* the content here, there's no
	// reduced-but-still-meaningful version of it.
	const FRAMES = ['_', 'b_d', 'br_rd', 'brnrd', 'bRnЯd'];
	const FRAME_MS = 190;

	let booting = $state(false);
	let frameIndex = $state(0);
	let flicker = $state(false);

	onMount(() => {
		if (currentPath !== '/demo') void loadSite();
		const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
		// No curtain under reduced motion, so nothing is waiting on one. None either on a page that holds a board in its
		// cache (lib/board/cache.ts): that is a restart, and the 1.2 s would stand between him and where he was.
		if (reduced || cached()) {
			markBooted();
			return;
		}
		booting = true;
		let i = 0;
		const step = () => {
			i += 1;
			if (i >= FRAMES.length) {
				flicker = true;
				setTimeout(() => {
					booting = false;
					// The text reveal is held until here: playing it behind an opaque
					// overlay is the same as not playing it (see `$lib/boot`).
					markBooted();
				}, 260);
				return;
			}
			frameIndex = i;
			if (i === FRAMES.length - 1) flicker = true;
			setTimeout(step, FRAME_MS);
		};
		setTimeout(step, FRAME_MS);
	});
</script>

<svelte:document onclickcapture={(e) => outbound(e)} />

<svelte:head>
	{#if search}
		<JsonLd data={search.application} />
	{/if}
	{#if canonicalMeta}
		<link rel="canonical" href={canonical} />
		<meta property="og:url" content={canonical} />
	{/if}
	{#if indexable}
		<meta name="robots" content="index,follow,max-image-preview:large" />
	{:else}
		<meta name="robots" content="noindex,nofollow" />
	{/if}
</svelte:head>

{#if booting}
	<div
		data-boot
		class="fixed inset-0 z-100 flex items-center justify-center bg-[#0c0906] transition-opacity duration-300"
	>
		<span class={`boot-glitch ${flicker ? 'is-flicker' : ''}`}>{FRAMES[frameIndex]}</span>
	</div>
{/if}
{#if $site?.deployment === 'loopback' && cloudOnly(currentPath)}
	<main data-cloud-page>
		<p>This page lives on brnrd.dev</p>
		<a href={`https://brnrd.dev${page.url.pathname}${page.url.search}${page.url.hash}`}
			>Open this page on brnrd.dev</a
		>
	</main>
{:else if !browser || $site !== undefined || !cloudOnly(currentPath)}
	{#if ['/terms', '/privacy', '/legal-notice'].includes(currentPath)}
		<PublicPage>{@render children()}</PublicPage>
	{:else}
		{@render children()}
	{/if}
{/if}
