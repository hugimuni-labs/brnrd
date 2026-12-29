<script lang="ts">
	import { resolve } from '$app/paths';
	// Set only after notarizing and verifying the public release asset.
	const release = import.meta.env.VITE_MAC_RELEASE;
	const ready = typeof release === 'string' && /^mac-v\d+\.\d+\.\d+$/.test(release);
</script>

<svelte:head>
	<title>Set up brnrd on your Mac</title>
	<meta name="description" content="Connect your iPhone to brnrd on your Mac." />
</svelte:head>
<main>
	<header><a href={resolve('/')}>brnrd</a><a href={resolve('/support')}>Help</a></header>
	<section>
		<div class="mark" aria-hidden="true">b<span>•‿•</span>d</div>
		<h1>Meet on your Mac.</h1>
		<p>Use your iPhone to ask. Your Mac does the work while it’s awake.</p>
		{#if ready}
			<a
				class="get"
				href={`https://github.com/hugimuni-labs/brnrd/releases/download/${release}/brnrd-mac.zip`}
				>Download for Mac ↓</a
			>
			<small>macOS 14 or later · Apple silicon and Intel</small>
			<ol>
				<li>Open the zip. Move brnrd to Applications and open it.</li>
				<li>
					Choose <strong>Set up this Mac</strong>. If Apple asks to install developer tools, choose
					Install.
				</li>
				<li>
					In brnrd on your iPhone, tap <strong>Scan Mac code</strong>. Check the codes match, then
					tap <strong>Connect computer</strong>.
				</li>
			</ol>
			<small
				>First setup installs brnrd and OpenCode, then starts brnrd at login. Keep your pairing code
				private.</small
			>
		{:else}
			<p class="notice">The Mac app is in testing. The signed download will appear here.</p>
			<p>
				Already have a computer code? Enter it in brnrd on your iPhone. Only approve a computer you
				control.
			</p>
		{/if}
	</section>
</main>

<style>
	main {
		background: #fcf9f2;
		color: #23201d;
		min-height: 100svh;
		padding: clamp(24px, 6vw, 80px);
		font:
			17px/1.5 system-ui,
			sans-serif;
	}
	header {
		display: flex;
		justify-content: space-between;
		align-items: center;
	}
	header a:first-child {
		font: bold 24px monospace;
		letter-spacing: -0.07em;
	}
	section {
		max-width: 530px;
		margin: clamp(54px, 9vh, 106px) auto;
	}
	.mark {
		font: bold 30px monospace;
		letter-spacing: -0.08em;
	}
	span {
		color: #ae5d00;
	}
	h1 {
		font-size: clamp(34px, 6vw, 54px);
		line-height: 1.04;
		font-weight: 720;
		letter-spacing: -0.06em;
		margin: 20px 0;
	}
	p {
		margin: 18px 0;
		max-width: 440px;
	}
	.notice {
		border-left: 3px solid #ee9d28;
		padding-left: 16px;
		margin: 32px 0;
	}
	.get {
		display: inline-block;
		background: #ffb53b;
		padding: 13px 24px;
		border-radius: 32px;
		font-weight: 650;
		margin: 10px 0;
	}
	small {
		display: block;
		color: #625b51;
	}
	ol {
		padding-left: 22px;
		list-style: decimal;
		margin: 28px 0;
	}
	li {
		padding-left: 6px;
		margin: 14px 0;
	}
	a:hover {
		text-decoration: underline;
	}
</style>
