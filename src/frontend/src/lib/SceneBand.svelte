<script lang="ts">
	// The scene's look, as one piece: a band with a still of the scene behind a
	// nav (brnrd / <section> on the left, Docs and Sign in on the right) and a
	// head block the page fills. Type and colours are the --scene-* variables
	// in routes/layout.css. The pricing page wears it first; the landing adopts
	// it later (his 12717; the inbox's letter w8n8u).
	import type { Snippet } from 'svelte';
	import { resolve } from '$app/paths';

	let {
		section,
		image,
		head
	}: {
		/** The word after the slash in the nav: "pricing". */
		section: string;
		/** A static path to the still: /pricing-band.jpg. */
		image: string;
		/** The eyebrow, the h1 and the lead, laid over the still. */
		head: Snippet;
	} = $props();

	const DOCS = 'https://hugimuni-labs.github.io/brnrd/';
</script>

<header class="band">
	<img alt="" src={image} />
	<div class="top">
		<span><a class="mark" href={resolve('/')}>brnrd</a> <i>/ {section}</i></span>
		<span>
			<a href={DOCS}>Docs</a>
			<a href={resolve('/login')}>Sign in</a>
		</span>
	</div>
	<div class="head">{@render head()}</div>
</header>

<style>
	.band {
		position: relative;
		height: min(62vh, 560px);
		min-height: 380px;
		overflow: hidden;
		background: #000;
		font-family: var(--scene-sans);
	}
	.band img {
		position: absolute;
		inset: 0;
		width: 100%;
		height: 100%;
		object-fit: cover;
		object-position: 78% 40%;
	}
	.band::after {
		content: '';
		position: absolute;
		inset: 0;
		background:
			linear-gradient(
				90deg,
				rgba(11, 12, 12, 0.92) 0%,
				rgba(11, 12, 12, 0.55) 38%,
				rgba(11, 12, 12, 0) 62%
			),
			linear-gradient(0deg, var(--scene-bg) 0%, rgba(11, 12, 12, 0) 26%);
	}
	.top {
		position: absolute;
		z-index: 2;
		left: 0;
		right: 0;
		top: 0;
		display: flex;
		justify-content: space-between;
		align-items: center;
		padding: 22px clamp(20px, 6vw, 72px);
		font-size: 13px;
		letter-spacing: 0.14em;
		color: var(--scene-soft);
	}
	.top .mark {
		color: var(--scene-ink);
		font-weight: 600;
		font-size: 17px;
		letter-spacing: -0.01em;
		text-transform: none;
		margin: 0;
	}
	.top i {
		font-style: normal;
		text-transform: uppercase;
	}
	.top a {
		text-decoration: none;
		margin-left: 22px;
		text-transform: uppercase;
	}
	.head {
		position: absolute;
		z-index: 2;
		left: clamp(20px, 6vw, 72px);
		bottom: clamp(40px, 9vh, 84px);
		max-width: 620px;
	}
	@media (max-width: 780px) {
		.band img {
			object-position: 70% 40%;
			opacity: 0.7;
		}
	}
</style>
