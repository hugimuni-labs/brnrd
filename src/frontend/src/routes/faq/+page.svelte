<script lang="ts">
	import PublicPage from '$lib/PublicPage.svelte';
	import { purchaseHidden } from '$lib/iosApp';
	import { searchMetadata } from '$lib/searchMetadata';
	import { onMount } from 'svelte';
	import { FAQ } from '$lib/faq';

	let hidePurchase = $state(false);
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
		hidePurchase = purchaseHidden();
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

<PublicPage>
	<div class="faq-page">
		<main>
			<section class="intro" aria-labelledby="faq-title">
				<p class="label">brnrd / questions</p>
				<h1 id="faq-title">What people ask about brnrd</h1>
			</section>

			<section aria-label="questions and answers">
				<ul class="questions" data-faq-list>
					{#each FAQ.filter((entry) => !hidePurchase || entry.id !== 'what-does-it-cost') as entry (entry.id)}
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
		</main>
	</div>
</PublicPage>

<style>
	/* Public reading surfaces use the scene palette, not the board's CRT chrome. */
	:global(body:has(.faq-page)::before) {
		display: none;
	}
	.faq-page {
		width: 100%;
		background: var(--bg);
		color: var(--ink);
		font: 16px/1.55 var(--scene-sans);
		-webkit-font-smoothing: antialiased;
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
		color: var(--amb);
		font: 12px/1.5 var(--scene-mono);
		letter-spacing: 0.12em;
	}
	h1 {
		font-family: var(--disp);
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
		border-top: 1px solid var(--line);
	}
	details {
		border-bottom: 1px solid var(--line);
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
		color: var(--amb);
		font: 20px/1 var(--scene-mono);
	}
	details[open] summary::after {
		content: '−';
	}
	details:target summary,
	summary:hover {
		color: var(--amb);
	}
	summary:focus-visible,
	a:focus-visible {
		outline: 2px solid var(--amb);
		outline-offset: 4px;
	}
	.answer {
		max-width: 760px;
		padding: 0 24px 24px 0;
		color: var(--dim);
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
</style>
