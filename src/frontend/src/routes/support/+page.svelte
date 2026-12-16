<script lang="ts">
	import { resolve } from '$app/paths';
</script>

<svelte:head>
	<title>support · brnrd</title>
	<meta name="description" content="How to reach the people who run brnrd." />
</svelte:head>

<main class="mx-auto max-w-xl px-4 py-12 text-stone-300">
	<p class="font-mono text-xs text-ink-quiet"><a href={resolve('/')}>brnrd</a></p>
	<h1 class="mt-4 font-mono text-lg font-semibold text-amber-100">Support</h1>
	<p class="mt-4 text-sm leading-relaxed">
		Write to
		<a class="text-sky-400 underline" href="mailto:support@hugimuni.fr">support@hugimuni.fr</a>
		about the site, the iPhone app, your account or a payment. brnrd is run by HugiMuni SAS.
	</p>
	<p class="mt-4 text-sm leading-relaxed">
		Security reports go to
		<a class="text-sky-400 underline" href="mailto:security@hugimuni.fr">security@hugimuni.fr</a>.
	</p>
	<ul class="mt-6 list-disc space-y-1 pl-5 text-sm">
		<li><a class="text-sky-400 underline" href={resolve('/faq')}>Common questions</a></li>
		<li><a class="text-sky-400 underline" href={resolve('/privacy')}>Privacy</a></li>
		<li><a class="text-sky-400 underline" href={resolve('/account')}>Your account</a></li>
	</ul>
</main>
