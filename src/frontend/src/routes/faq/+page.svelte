<script lang="ts">
	import { onMount as detectHost } from 'svelte';
	let inApp = $state(false);
	detectHost(() => {
		inApp = !!iosApp();
	});
	import { iosApp } from '$lib/iosApp';
	import { searchMetadata } from '$lib/searchMetadata';
	import { onMount } from 'svelte';
	import { resolve } from '$app/paths';
	import { FAQ } from '$lib/faq';

	const description =
		searchMetadata('/faq')?.description ??
		'What brnrd is, what you need to run it, where your data lives, what it costs and how far it acts on its own.';

	// Each question is a <details> with an id, so /faq#is-it-safe works as a
	// link. With JavaScript off the browser still scrolls to it and the
	// question is one click from its answer; with it on, the linked one opens.
	function openLinked() {
		const id = decodeURIComponent(window.location.hash.slice(1));
		const target = id ? document.getElementById(id) : null;
		const el = target?.closest('li')?.querySelector('details');
		if (el instanceof HTMLDetailsElement) el.open = true;
	}

	onMount(() => {
		openLinked();
		window.addEventListener('hashchange', openLinked);
		return () => window.removeEventListener('hashchange', openLinked);
	});
</script>

<svelte:head>
	<title>questions · brnrd</title>
	<meta name="description" content={description} />
	<meta property="og:title" content="questions · brnrd" />
	<meta property="og:description" content={description} />
	<meta name="twitter:title" content="questions · brnrd" />
	<meta name="twitter:description" content={description} />
	<!-- canonical + og:url come from +layout.svelte (hasCanonicalMeta) -->
</svelte:head>

<div class="faq-page">
	<header class="top">
		<a class="mark" href={resolve('/')} aria-label="brnrd home">brnrd</a>
		<nav aria-label="site">
			<a href="https://hugimuni-labs.github.io/brnrd/">docs</a>
			<a href="https://github.com/hugimuni-labs/brnrd">github</a>
			{#if !inApp}<a href={resolve('/pricing')}>pricing</a>{/if}
			<a href={resolve('/faq')} aria-current="page">faq</a>
			<a href={resolve('/#install')}>install</a>
			<a class="solid" href={resolve('/login')}>sign in</a>
		</nav>
	</header>

	<main>
		<section class="intro" aria-labelledby="faq-title">
			<p class="label">brnrd / questions</p>
			<h1 id="faq-title">What people ask about brnrd</h1>
		</section>

		<section aria-label="questions and answers">
			<ul class="questions" data-faq-list>
				{#each FAQ as entry (entry.id)}
					<li>
						{#if entry.alias}<span id={entry.alias}></span>{/if}
						<details id={entry.id} data-faq-item>
							<summary>{entry.question}</summary>
							<div class="answer">
								<p>{entry.answer}</p>
								{#if entry.link}
									<!-- eslint-disable svelte/no-navigation-without-resolve -- an external page -->
									<p><a class="link" href={entry.link.href}>{entry.link.label}</a></p>
									<!-- eslint-enable svelte/no-navigation-without-resolve -->
								{/if}
								<p class="permalink">
									<a href={`#${entry.id}`}>link to this question</a>
								</p>
							</div>
						</details>
					</li>
				{/each}
			</ul>
		</section>

		<footer>
			{#if !inApp}<a href={resolve('/pricing')}>pricing</a>{/if}
			<a href={resolve('/terms')}>terms</a>
			<a href={resolve('/privacy')}>privacy</a>
		</footer>
	</main>
</div>

<style>
	/* Public reading surfaces use the scene palette, not the board's CRT chrome. */
	:global(body:has(.faq-page)::before) {
		display: none;
	}
	.faq-page {
		min-height: 100vh;
		background: var(--scene-bg);
		color: var(--scene-ink);
		font: 16px/1.55 var(--scene-sans);
		-webkit-font-smoothing: antialiased;
	}
	.top {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 1rem;
		padding: 1.1rem clamp(1.25rem, 5vw, 4rem);
		border-bottom: 1px solid var(--scene-edge);
	}
	.mark {
		font-size: 1.25rem;
		font-weight: 600;
		letter-spacing: -0.01em;
	}
	nav {
		display: flex;
		flex-wrap: wrap;
		justify-content: flex-end;
		gap: 0.4rem 1.2rem;
		font-size: 0.9rem;
		color: var(--scene-soft);
	}
	nav a:hover,
	nav a[aria-current='page'],
	footer a:hover {
		color: var(--scene-ink);
	}
	nav .solid {
		color: var(--scene-bg);
		background: var(--scene-ink);
		padding: 0.2rem 0.7rem;
	}
	nav .solid:hover {
		color: var(--scene-bg);
		background: var(--scene-gold);
	}
	main {
		max-width: 1180px;
		margin: 0 auto;
		padding: 0 clamp(20px, 6vw, 72px) 80px;
	}
	.intro {
		padding: clamp(56px, 10vw, 120px) 0 clamp(36px, 6vw, 72px);
	}
	.label {
		margin: 0;
		color: var(--scene-gold);
		font: 12px/1.5 var(--scene-mono);
		letter-spacing: 0.12em;
	}
	h1 {
		max-width: 760px;
		margin: 14px 0 0;
		font-size: clamp(34px, 5.2vw, 60px);
		font-weight: 500;
		line-height: 1.02;
		letter-spacing: -0.03em;
	}
	.questions {
		list-style: none;
		padding: 0;
		margin: 0;
		border-top: 1px solid var(--scene-edge);
	}
	details {
		border-bottom: 1px solid var(--scene-edge);
		scroll-margin-top: 1rem;
	}
	summary {
		display: grid;
		grid-template-columns: minmax(0, 1fr) auto;
		gap: 1rem;
		align-items: center;
		cursor: pointer;
		list-style: none;
		padding: 20px 0;
		font-size: clamp(16px, 2vw, 20px);
		font-weight: 500;
	}
	summary::-webkit-details-marker {
		display: none;
	}
	summary::after {
		content: '+';
		color: var(--scene-gold);
		font: 20px/1 var(--scene-mono);
	}
	details[open] summary::after {
		content: '−';
	}
	details:target summary,
	summary:hover {
		color: var(--scene-gold);
	}
	summary:focus-visible,
	a:focus-visible {
		outline: 2px solid var(--scene-gold);
		outline-offset: 4px;
	}
	.answer {
		max-width: 760px;
		padding: 0 24px 24px 0;
		color: var(--scene-soft);
		overflow-wrap: anywhere;
	}
	.answer p + p {
		margin-top: 12px;
	}
	.link {
		color: var(--scene-sky);
		text-decoration: underline;
		text-underline-offset: 3px;
	}
	.permalink {
		font-size: 13px;
	}
	.permalink a {
		text-decoration: underline;
		text-underline-offset: 3px;
	}
	footer {
		display: flex;
		flex-wrap: wrap;
		gap: 1.2rem;
		margin-top: 64px;
		padding-top: 20px;
		border-top: 1px solid var(--scene-edge);
		color: var(--scene-soft);
		font-size: 13px;
	}
</style>
