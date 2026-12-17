<script lang="ts">
	// /bd-bench: an unlinked tuning surface for the bd mark (b and d overlapped
	// and XOR-ed). Geometry lives in $lib/bdMarkGeometry (pure, tested); this
	// page is controls, previews and export only. Settings ride in the URL.
	import { onMount } from 'svelte';
	import {
		BASE_SETTINGS,
		CONSTRUCTIONS,
		DEFAULTS,
		FX_KEYS,
		PALETTES,
		PIXEL_OPTIONS,
		RANGES,
		fromQuery,
		toQuery,
		toSvg
	} from '$lib/bdMarkGeometry';
	import type { Render, Settings } from '$lib/bdMarkGeometry';

	const BASE: Settings = structuredClone(BASE_SETTINGS);

	let s = $state<Settings>(structuredClone(BASE));
	let ready = $state(false);
	let playing = $state(false);
	let playT = $state(0);
	let note = $state('');

	let raf = 0;
	function stop() {
		if (raf) cancelAnimationFrame(raf);
		raf = 0;
		playing = false;
		playT = 0;
	}
	function play() {
		if (playing) return stop();
		playing = true;
		playT = 0;
		const start = performance.now();
		const step = (now: number) => {
			if (!playing) return;
			playT = ((now - start) / 1000) % 6;
			raf = requestAnimationFrame(step);
		};
		raf = requestAnimationFrame(step);
	}

	onMount(() => {
		document.body.classList.add('bd-bench');
		s = fromQuery(new URLSearchParams(location.search), BASE);
		ready = true;
		return () => {
			document.body.classList.remove('bd-bench');
			stop();
		};
	});

	// keep the URL a shareable link of the current settings
	$effect(() => {
		const q = toQuery($state.snapshot(s) as Settings, BASE);
		if (ready) history.replaceState(history.state, '', q ? `?${q}` : location.pathname);
	});

	// motion: overlap 0 -> value -> 0 and a slow aberration drift; export uses s
	let liveP = $derived.by(() => {
		if (!playing) return s.p;
		const phase = playT < 3 ? playT / 3 : (6 - playT) / 3;
		return { ...s.p, overlap: s.p.overlap * phase };
	});
	let liveAb = $derived.by(() => {
		if (!playing || !s.ab.on) return s.ab;
		return {
			...s.ab,
			distance: s.ab.distance * (0.55 + 0.45 * Math.sin(playT * 0.9)),
			angle: (s.ab.angle + 14 * Math.sin(playT * 0.45) + 360) % 360
		};
	});

	const preview = (id: string, height: number, opts: Partial<Render> = {}) =>
		toSvg(liveP, {
			ab: liveAb,
			fx: s.fx,
			fg: s.fg,
			bg: s.bg,
			height,
			id,
			...opts
		});

	function pick(name: string) {
		const c = PALETTES.find((x) => x.name === name)!;
		s.fg = c.fg;
		s.bg = c.bg;
	}
	function reset() {
		stop();
		s = structuredClone(BASE);
	}

	function download(name: string, blob: Blob) {
		const a = document.createElement('a');
		a.href = URL.createObjectURL(blob);
		a.download = name;
		a.click();
		setTimeout(() => URL.revokeObjectURL(a.href), 1000);
	}
	const exportOpts = () => ({ ab: s.ab, fx: s.fx, fg: s.fg, bg: s.bg, id: 'exp' });
	const downloadSvg = () =>
		download(
			'bd-mark.svg',
			new Blob([toSvg(s.p, { ...exportOpts(), height: 512, frame: 'fit' })], {
				type: 'image/svg+xml'
			})
		);
	function downloadPng(name: string, height: number, frame: 'fit' | 'square' = 'fit') {
		const markup = toSvg(s.p, { ...exportOpts(), height, frame });
		const img = new Image();
		img.onload = () => {
			const c = document.createElement('canvas');
			c.width = img.naturalWidth;
			c.height = img.naturalHeight;
			c.getContext('2d')!.drawImage(img, 0, 0);
			c.toBlob((b) => b && download(name, b));
		};
		img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(markup);
	}
	async function copyLink() {
		try {
			await navigator.clipboard.writeText(location.href);
			note = 'link copied ✓';
		} catch {
			note = 'clipboard blocked';
		}
		setTimeout(() => (note = ''), 1500);
	}

	const FX_LABELS: Record<(typeof FX_KEYS)[number], string> = {
		grain: 'grain',
		scan: 'scanlines',
		glow: 'glow',
		jitter: 'jitter / glitch slices',
		blur: 'blur'
	};
	const fmt = (k: string, v: number) =>
		k === 'overlap' || k === 'weight' ? `${Math.round(v)}%` : v.toFixed(2);
</script>

<!-- eslint-disable svelte/no-at-html-tags -- SVG is generated locally from numbers -->
<svelte:head><title>bd-bench · brnrd</title></svelte:head>

<div class="mx-auto flex max-w-6xl flex-col gap-4 p-6 font-mono text-sm text-stone-200">
	<header>
		<p class="eyebrow">temporary · unlinked · /bd-bench</p>
		<h1 class="text-lg font-semibold text-amber-100">bd mark · form study</h1>
		<p class="mt-1 max-w-3xl text-xs text-ink-quiet">
			The letters b and d overlapped and XOR-ed: where the two fills meet they cancel into a checker
			of stems, bars and counters. Every setting is in the URL; copy the link to share it.
		</p>
	</header>

	<div class="grid gap-4 lg:grid-cols-[1fr_360px]">
		<div class="flex flex-col gap-4">
			<div
				class="bd-stage relative overflow-hidden border border-stone-800"
				style="background:{s.bg}"
			>
				{@html preview('main', 440, { frame: 'fit', aspect: 1.65, guides: true })}
				<div
					class="pointer-events-none absolute bottom-3 left-4 right-4 flex justify-between text-[10px] tracking-wide"
					style="color:{s.fg};opacity:0.65"
				>
					<span>BD / FORM STUDY</span>
					<span>{Math.round(liveP.overlap)}%</span>
				</div>
			</div>

			<div class="flex flex-wrap items-center gap-2">
				<button class="panel panel--pressable px-3 py-1 text-amber-100" onclick={play}>
					{playing ? '■ stop' : '▶ play'}
				</button>
				<span class="text-[10px] text-ink-mute">overlap 0 → value → 0 · slow aberration drift</span>
			</div>

			<div class="grid grid-cols-2 gap-4">
				<div class="flex flex-col items-center gap-1">
					<div
						class="bd-preview w-full overflow-hidden border border-stone-800"
						style="background:#f2eee3"
					>
						{@html preview('light', 180, { bg: '#f2eee3', frame: 'fit', aspect: 2 })}
					</div>
					<span class="text-[10px] text-ink-mute">on light</span>
				</div>
				<div class="flex flex-col items-center gap-1">
					<div
						class="bd-preview w-full overflow-hidden border border-stone-800"
						style="background:#141514"
					>
						{@html preview('dark', 180, { bg: '#141514', frame: 'fit', aspect: 2 })}
					</div>
					<span class="text-[10px] text-ink-mute">on dark</span>
				</div>
			</div>

			<section class="panel flex flex-col gap-3 p-4">
				<p class="text-[10px] text-ink-mute">
					at size · favicon 16 and 32 px, round avatar, square tile, 3:1 banner
				</p>
				<div class="flex flex-wrap items-end gap-6">
					<div class="flex flex-col items-center gap-1">
						<div>{@html preview('fav16', 16, { frame: 'square' })}</div>
						<span class="text-[9px] text-ink-mute">16px</span>
					</div>
					<div class="flex flex-col items-center gap-1">
						<div>{@html preview('fav32', 32, { frame: 'square' })}</div>
						<span class="text-[9px] text-ink-mute">32px</span>
					</div>
					<div class="flex flex-col items-center gap-1">
						<div>{@html preview('avatar', 64, { frame: 'square', shape: 'circle' })}</div>
						<span class="text-[9px] text-ink-mute">avatar</span>
					</div>
					<div class="flex flex-col items-center gap-1">
						<div>{@html preview('tile', 64, { frame: 'square' })}</div>
						<span class="text-[9px] text-ink-mute">tile</span>
					</div>
					<div class="flex flex-col items-center gap-1">
						<div>{@html preview('banner', 72, { frame: 'wide' })}</div>
						<span class="text-[9px] text-ink-mute">banner</span>
					</div>
				</div>
			</section>
		</div>

		<div
			class="panel flex flex-col gap-3 p-4 lg:sticky lg:top-4 lg:max-h-[calc(100vh-2rem)] lg:overflow-y-auto"
		>
			<div class="flex flex-wrap items-center gap-2">
				<button class="panel panel--pressable px-2 py-1 text-ink-quiet" onclick={reset}
					>reset</button
				>
				<button class="panel panel--pressable px-2 py-1" onclick={copyLink}
					>{note || 'copy link'}</button
				>
			</div>

			<hr class="border-stone-800" />

			{#each RANGES as r (r.key)}
				<label class="flex flex-col gap-1">
					<span class="flex justify-between text-[11px] text-ink-quiet">
						<span>{r.label}</span>
						<span class="text-ink-mute">{fmt(r.key, s.p[r.key])}</span>
					</span>
					<input
						class="w-full"
						type="range"
						min={r.min}
						max={r.max}
						step={r.step}
						value={s.p[r.key]}
						oninput={(e) => (s.p[r.key] = +e.currentTarget.value)}
					/>
				</label>
			{/each}

			<div class="flex flex-col gap-1">
				<span class="text-[11px] text-ink-quiet">Letter construction</span>
				<div class="flex flex-wrap gap-1">
					{#each CONSTRUCTIONS as c (c)}
						<button
							class="panel panel--pressable px-2 py-1 capitalize {s.p.construction === c
								? 'text-amber-100'
								: 'text-ink-quiet'}"
							onclick={() => (s.p.construction = c)}>{c}</button
						>
					{/each}
				</div>
			</div>

			<div class="grid grid-cols-2 gap-2">
				<label class="flex flex-col gap-1 text-[10px] text-ink-quiet">
					pixel grid
					<select class="panel px-1 py-1" bind:value={s.p.pixel}>
						{#each PIXEL_OPTIONS as n (n)}
							<option value={n}>{n === 0 ? 'off' : `${n} cells high`}</option>
						{/each}
					</select>
				</label>
				<label class="flex flex-col gap-1 text-[10px] text-ink-quiet">
					combine
					<select class="panel px-1 py-1" bind:value={s.p.combine}>
						<option value="xor">xor</option>
						<option value="union">union</option>
						<option value="outline">outline</option>
					</select>
				</label>
			</div>

			<hr class="border-stone-800" />

			<div class="flex flex-col gap-2">
				<label class="flex items-center gap-2 text-xs font-semibold text-amber-100">
					<input type="checkbox" bind:checked={s.ab.on} />
					chromatic aberration
				</label>
				<label class="flex flex-col gap-1">
					<span class="flex justify-between text-[11px] text-ink-quiet">
						<span>offset distance</span>
						<span class="text-ink-mute">{s.ab.distance.toFixed(1)} px @512</span>
					</span>
					<input
						class="w-full"
						type="range"
						min="0"
						max="30"
						step="0.5"
						bind:value={s.ab.distance}
					/>
				</label>
				<label class="flex flex-col gap-1">
					<span class="flex justify-between text-[11px] text-ink-quiet">
						<span>angle</span>
						<span class="text-ink-mute">{Math.round(s.ab.angle)}°</span>
					</span>
					<input class="w-full" type="range" min="0" max="360" step="1" bind:value={s.ab.angle} />
				</label>
				<div class="flex items-center gap-3">
					{#each [['r', 'R', 'useR'], ['g', 'G', 'useG'], ['b', 'B', 'useB']] as [k, l, onKey] (k)}
						<label class="flex items-center gap-1 text-[10px] text-ink-quiet">
							<input type="checkbox" bind:checked={s.ab[onKey as 'useR' | 'useG' | 'useB']} />
							{l}
							<input
								type="color"
								bind:value={s.ab[k as 'r' | 'g' | 'b']}
								class="h-6 w-8 cursor-pointer border border-stone-700 bg-transparent p-0.5"
							/>
						</label>
					{/each}
				</div>
				<div class="grid grid-cols-2 gap-2">
					<label class="flex flex-col gap-1 text-[10px] text-ink-quiet">
						split
						<select class="panel px-1 py-1" bind:value={s.ab.split}>
							<option value="linear">linear</option>
							<option value="radial">radial</option>
						</select>
					</label>
					<label class="flex flex-col gap-1 text-[10px] text-ink-quiet">
						blend
						<select class="panel px-1 py-1" bind:value={s.ab.blend}>
							<option value="auto">auto (bg)</option>
							<option value="screen">screen</option>
							<option value="multiply">multiply</option>
						</select>
					</label>
				</div>
			</div>

			<hr class="border-stone-800" />

			<div class="flex flex-col gap-2">
				<span class="text-xs font-semibold text-amber-100">other effects · all off at 0</span>
				{#each FX_KEYS as k (k)}
					<label class="flex flex-col gap-1">
						<span class="flex justify-between text-[11px] text-ink-quiet">
							<span>{FX_LABELS[k]}</span>
							<span class="text-ink-mute">{Math.round(s.fx[k] * 100)}%</span>
						</span>
						<input
							class="w-full"
							type="range"
							min="0"
							max="1"
							step="0.01"
							value={s.fx[k]}
							oninput={(e) => (s.fx[k] = +e.currentTarget.value)}
						/>
					</label>
				{/each}
			</div>

			<hr class="border-stone-800" />

			<div class="flex items-center gap-3">
				{#each [['fg', 'ink'], ['bg', 'ground']] as [k, l] (k)}
					<label class="flex items-center gap-1 text-[10px] text-ink-quiet">
						{l}
						<input
							type="color"
							bind:value={s[k as 'fg' | 'bg']}
							class="h-6 w-8 cursor-pointer border border-stone-700 bg-transparent p-0.5"
						/>
					</label>
				{/each}
			</div>
			<div class="flex flex-col gap-1">
				<span class="text-[10px] text-ink-mute">palettes</span>
				<div class="grid grid-cols-2 gap-1">
					{#each PALETTES as c (c.name)}
						<button
							class="panel panel--pressable flex items-center gap-2 px-2 py-1 text-[10px] text-ink-quiet"
							onclick={() => pick(c.name)}
						>
							<span
								class="inline-flex h-4 w-4 shrink-0 items-center justify-center border border-stone-600"
								style="background:{c.bg}"
							>
								<span class="block h-2 w-2" style="background:{c.fg}"></span>
							</span>
							<span class="truncate">{c.name}</span>
						</button>
					{/each}
				</div>
			</div>

			<hr class="border-stone-800" />

			<div class="flex flex-wrap items-center gap-2">
				<button class="panel panel--pressable px-2 py-1" onclick={downloadSvg}>SVG</button>
				<button
					class="panel panel--pressable px-2 py-1"
					onclick={() => downloadPng('bd-mark@1x.png', 512)}>PNG 1x</button
				>
				<button
					class="panel panel--pressable px-2 py-1"
					onclick={() => downloadPng('bd-mark@2x.png', 1024)}>PNG 2x</button
				>
				<button
					class="panel panel--pressable px-2 py-1"
					onclick={() => downloadPng('bd-mark-512.png', 512, 'square')}>PNG 512²</button
				>
			</div>
			<p class="text-[10px] text-ink-mute">
				defaults: overlap {DEFAULTS.overlap}%, {DEFAULTS.construction}, weight
				{DEFAULTS.weight}%
			</p>
		</div>
	</div>
</div>

<style>
	:global(body.bd-bench)::before {
		display: none !important;
	}
	.bd-stage :global(svg),
	.bd-preview :global(svg) {
		width: 100% !important;
		height: auto !important;
	}
</style>
