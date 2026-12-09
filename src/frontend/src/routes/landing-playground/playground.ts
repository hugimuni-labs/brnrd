import { replaceState } from '$app/navigation';
import { resolve } from '$app/paths';
import GUI, { ColorController, type Controller, NumberController, OptionController } from 'lil-gui';
import { createScene } from '$lib/landingScene/scene';
import { sceneSettings } from '$lib/landingScene/settings';
import { createGraphic } from './graphic';
import { studies, studyDefaults } from './studies';

const extraRanges = {
	seed: [0, 9999],
	blocks: [1, 1400],
	fat: [0, 2],
	step: [1, 180],
	o1: [-6, 6],
	o2: [-6, 6],
	o3: [-6, 6],
	o4: [-6, 6],
	o5: [-6, 6],
	o6: [-6, 6],
	n1: [-2, 2],
	n2: [-2, 2],
	n3: [-2, 2],
	n4: [-2, 2],
	n5: [-2, 2],
	n6: [-2, 2]
};

export function mountPlayground(
	canvas: HTMLCanvasElement,
	context: WebGLRenderingContext | WebGL2RenderingContext,
	grain: HTMLElement,
	panel: HTMLElement,
	dialog: HTMLDialogElement,
	settingsText: HTMLTextAreaElement,
	showCopy: (value: boolean) => void
) {
	const defaults = { ...sceneSettings, ...studyDefaults };
	const P = { ...defaults };
	const graphic = document.createElement('canvas');
	graphic.className = 'study-graphic';
	graphic.setAttribute('aria-hidden', 'true');
	canvas.after(graphic);
	const drawGraphic = createGraphic(graphic, P);
	const parent = canvas.parentElement;
	if (!parent) throw new Error('The studio canvas must be mounted');
	const stage = parent;
	const motion = matchMedia('(prefers-reduced-motion: reduce)');
	function applyStudy() {
		const active = P.medium !== 'cinema';
		stage.dataset.medium = P.medium;
		stage.dataset.ground = active ? P.ground : 'night';
		stage.dataset.framing = active ? P.framing : 'observer';
		stage.dataset.typeVoice = P.typeVoice;
		graphic.hidden = !active;
		canvas.style.opacity = active ? '0' : '';
		grain.style.visibility = active ? 'hidden' : '';
	}
	applyStudy();
	const scene = createScene(canvas, context, grain, P, true);
	const gui = new GUI({ title: 'Scene playground', container: panel, width: 330 });
	gui.domElement.style.setProperty('--name-width', '44%');
	let playing = false;
	let rebuildAt = 0;
	let frame = 0;
	let stopped = false;
	let last = performance.now();
	let time = 0;
	const listeners = new AbortController();
	const { signal } = listeners;
	const later = () => {
		rebuildAt = performance.now() + 120;
	};
	const apply = scene.apply;
	const resize = () => {
		showCopy(P.copy);
		scene.resize(canvas.clientWidth, canvas.clientHeight);
	};
	const writeHash = () => {
		const hash = new URLSearchParams();
		for (const [key, value] of Object.entries(P)) {
			if (value !== defaults[key as keyof typeof P]) hash.set(key, String(value));
		}
		if (vv.view !== 'Presence') hash.set('view', vv.view);
		const query: '' | `?${string}` = location.search ? `?${location.search.slice(1)}` : '';
		const fragment: '' | `#${string}` = hash.size ? `#${hash}` : '';
		replaceState(resolve(`/landing-playground${query}${fragment}`), {});
	};
	const act = {
		'Play one session': () => {
			P.session = 0;
			playing = true;
			P.story = true;
		},
		'New arrangement': () => {
			P.seed = Math.floor(Math.random() * 9999);
			refresh();
		},
		'Show settings as text': () => {
			settingsText.value = JSON.stringify(P);
			dialog.showModal();
			settingsText.select();
		},
		Reset: () => {
			Object.assign(P, defaults);
			vv.view = 'Presence';
			scene.setView(vv.view, true);
			refresh();
		}
	};
	gui.add(act, 'Play one session');
	gui
		.add(P, 'session', 0, 1, 0.001)
		.name('Session')
		.listen()
		.onChange(() => {
			playing = false;
		});
	function tip(controller: Controller, text: string) {
		controller.domElement.title = text;
		return controller;
	}
	const fv = gui.addFolder('View');
	const vv = { view: 'Presence' };
	fv.add(vv, 'view', scene.views)
		.name('Camera view')
		.onChange((v: string) => {
			P.story = false;
			scene.setView(v, P.freeze || motion.matches);
		});
	fv.add(P, 'story').name('Follow the story').listen();
	fv.add(P, 'fov', 20, 80, 1).name('Lens angle').onChange(apply);
	fv.add(P, 'copy')
		.name('Show headline')
		.onChange(() => {
			apply();
			resize();
		});
	const studio = gui.addFolder('Representation laboratory');
	const preset = { study: 'Original cinema' };
	studio
		.add(preset, 'study', Object.keys(studies))
		.name('Art direction')
		.onChange(() => {
			Object.assign(P, studyDefaults, studies[preset.study as keyof typeof studies]);
			refresh();
		});
	studio
		.add(P, 'medium', ['cinema', 'solid', 'etch', 'stipple', 'field', 'notation'])
		.name('Medium')
		.onChange(applyStudy);
	studio
		.add(P, 'projection', ['perspective', 'orthographic'])
		.name('Graphic projection');
	studio.add(P, 'ground', ['paper', 'night']).name('Graphic ground').onChange(applyStudy);
	studio
		.add(P, 'framing', ['observer', 'encounter', 'fragment', 'plate', 'peripheral'])
		.name('Graphic composition')
		.onChange(applyStudy);
	studio.add(P, 'density', 0.05, 1, 0.01).name('Mark density');
	studio.add(P, 'accent').name('Gold accent');
	studio
		.add(P, 'typeVoice', ['neutral', 'editorial', 'mono', 'monumental'])
		.name('Headline voice')
		.onChange(applyStudy);
	studio.add(P, 'showArchitecture').name('Graphic architecture');
	studio.add(P, 'showBody').name('Graphic body');
	studio.add(P, 'showThreads').name('Graphic attention');
	const plate = {
		'Save graphic plate': () => {
			if (P.medium === 'cinema') return;
			graphic.toBlob((blob) => {
				if (!blob) return;
				const url = URL.createObjectURL(blob);
				const link = document.createElement('a');
				link.href = url;
				link.download = `brnrd-${P.medium}-${P.seed}.png`;
				link.click();
				setTimeout(() => URL.revokeObjectURL(url), 1000);
			});
		}
	};
	studio.add(plate, 'Save graphic plate');
	const score = gui.addFolder('Motion score');
	score.add(P, 'motionRate', 0.1, 2, 0.05).name('Clock rate');
	score.add(P, 'freeze').name('Freeze ambient clock');
	const scores = {
		'Counterpoint': () => {
			Object.assign(P, {
				solo: 'all',
				spin: 0.35,
				orbit: 1.2,
				precess: 0.65,
				leanSwing: 0.35,
				turn: 0.8
			});
			refresh();
		},
		'One gesture': () => {
			Object.assign(P, { solo: 'lean', spin: 0.55, leanWave: 0.65 });
			refresh();
		},
		'Original motion': () => {
			for (const k of [
				'solo',
				'spin',
				'orbit',
				'precess',
				'leanSwing',
				'turn',
				'leanWave'
			] as const) {
				Object.assign(P, { [k]: defaults[k] });
			}
			refresh();
		}
	};
	Object.keys(scores).forEach((name) => score.add(scores, name as keyof typeof scores));
	const fs = gui.addFolder('Slabs: the self');
	fs.add(P, 'slabs', 6, 140, 1).name('How many').onChange(later);
	fs.add(P, 'hMin', 5, 120, 1).name('Shortest').onChange(later);
	fs.add(P, 'hMax', 30, 420, 1).name('Tallest').onChange(later);
	fs.add(P, 'thick', 0.8, 16, 0.1).name('Thickness').onChange(later);
	fs.add(P, 'width', 6, 90, 1).name('Width').onChange(later);
	fs.add(P, 'spacing', 0.4, 1.8, 0.01).name('Depth of field').onChange(later);
	fs.add(P, 'irregular', 0, 1, 0.01).name('Irregular').onChange(later);
	fs.add(P, 'avenue', 8, 120, 1).name('Open middle').onChange(later);
	fs.add(P, 'nearSlab').name('Huge near slab').onChange(later);
	fs.add(P, 'clear').name('Keep wheel in sight').onChange(later);
	fs.add(P, 'inscribed', 0, 1, 0.01).name('Share with writing').onChange(later);
	fs.add(P, 'glyphs', 0, 1.5, 0.01).name('Writing strength');
	fs.add(P, 'writing', ['carved', 'stele', 'marks']).name('Writing style').onChange(later);
	fs.addColor(P, 'slab').name('Slab colour').onChange(later);
	fs.add(P, 'slabLum', 0.01, 0.6, 0.01).name('Slab brightness').onChange(later);
	fs.add(P, 'slabRough', 0.05, 1, 0.01).name('Slab sheen').onChange(later);
	fs.add(P, 'top', 0, 1, 0.01).name('Black top').onChange(apply);
	fs.add(P, 'topH', 40, 500, 1).name('Black top from').onChange(apply);
	const fr = gui.addFolder('Resonance');
	fr.add(P, 'size', 3, 160, 1).name('Size').onChange(later);
	fr.add(P, 'dist', 120, 580, 1).name('Distance').onChange(later);
	fr.add(P, 'height', 20, 300, 1).name('Height').onChange(later);
	fr.add(P, 'offAxis', -200, 200, 1).name('Off the light').onChange(later);
	fr.add(P, 'tilt', 0, 90, 1).name('Tilt to viewer').onChange(later);
	fr.add(P, 'matter', ['obsidian', 'cast stone']).name('Made of');
	fr.add(P, 'glow', 0, 1.5, 0.01).name('Own glow');
	fr.addColor(P, 'cast').name('Stone colour').onChange(apply);
	fr.add(P, 'stone', 0, 1, 0.01).name('Lit stone').onChange(apply);
	fr.add(P, 'minor', 0, 4, 1).name('Smaller wheels').onChange(later);
	const fq = fr.addFolder('Reflections');
	tip(
		fq.add(P, 'mirror', 0, 6, 0.05).name('Mirror'),
		'How strongly the obsidian mirrors anything at all'
	);
	tip(
		fq.add(P, 'polish', 0.02, 0.5, 0.01).name('Roughness'),
		'Low is a clean mirror, high is a soft one'
	);
	tip(
		fq.add(P, 'smear', 0, 2, 0.01).name('Smear up close'),
		'How much a reflection softens as its stone fills the screen. 0 is the old sharp mirror'
	);
	tip(
		fq.add(P, 'real', 0, 3, 0.01).name('Neighbours'),
		'The real stones and letters around, mirrored and dimmed. 0 is off and costs nothing'
	);
	tip(
		fq.add(P, 'realEvery', 1, 6, 1).name('Redraw every'),
		'Pause between updates of the six faces. Higher is cheaper'
	);
	tip(
		fq.add(P, 'dashes', 0, 2, 0.01).name('Gold dashes'),
		'Painted gold marks in the mirror, standing in for the writing. 0 is off'
	);
	tip(fq.add(P, 'dashSize', 0.3, 4, 0.01).name('Dash size'), 'Size of the painted gold marks');
	tip(
		fq.add(P, 'dashSoft', 0, 1, 0.01).name('Dash softness'),
		'Soft edges on the painted gold marks'
	);
	fr.add(P, 'body', ['iris', 'fan', 'orbits', 'ophanim', 'assemblies', 'rings', 'recursive'])
		.name('Body geometry')
		.onChange(later);
	const fo = fr.addFolder('Shell: the iris');
	fo.add(P, 'rings', 1, 6, 1).name('Orbits').onChange(later);
	tip(
		fo.add(P, 'order', 1, 12, 1).name('Stones'),
		'Stones on the first orbit; the others follow from it'
	).onChange(later);
	fo.add(P, 'bl', 0.3, 2.5, 0.01).name('Stone length').onChange(later);
	fo.add(P, 'bw', 0.3, 3, 0.01).name('Stone width').onChange(later);
	fo.add(P, 'bt', 0.2, 5, 0.01).name('Stone thickness').onChange(later);
	tip(fo.add(P, 'lean', 0, 75, 1).name('Lean'), 'How far each stone leans on the next one');
	tip(fo.add(P, 'leanSwing', 0, 1, 0.01).name('Lean swing'), 'How far the lean swings');
	tip(fo.add(P, 'leanWave', 0, 1, 0.01).name('Lean wave'), 'Each stone leans at its own moment');
	tip(fo.add(P, 'rIn', 0.1, 1, 0.01).name('Inner radius'), 'Radius of the first orbit').onChange(
		later
	);
	tip(fo.add(P, 'rOut', 0.3, 2.5, 0.01).name('Outer radius'), 'Radius of the last orbit').onChange(
		later
	);
	tip(
		fo.add(P, 'bunch', 0.3, 3, 0.01).name('Crowding'),
		'Orbits crowd outward below 1, inward above 1'
	).onChange(later);
	tip(fo.add(P, 'depth', 0, 3, 0.01).name('Depth'), 'Orbits set apart in depth').onChange(later);
	tip(fo.add(P, 'apart', 0, 60, 1).name('Plane tilt'), 'The planes of the orbits tilted apart');
	const fc = fr.addFolder('Core: the coil');
	fc.add(P, 'core', 0.05, 0.8, 0.01).name('Size').onChange(later);
	tip(fc.add(P, 'coreUp', -0.5, 0.5, 0.01).name('Height'), 'Height above the centre of the wheel');
	fc.add(P, 'coreTurns', 2, 20, 1).name('Windings').onChange(later);
	tip(fc.add(P, 'coreRing', 0.3, 1, 0.01).name('Hole'), 'Size of the hole in the middle').onChange(
		later
	);
	tip(fc.add(P, 'coreIn', 0, 1, 0.01).name('Fatness'), 'How fat the coil is').onChange(later);
	tip(fc.add(P, 'coreSpin', 0, 3, 0.01).name('Block spin'), 'Each block turns on its own centre');
	tip(fc.add(P, 'coreN', 2, 24, 1).name('Blocks'), 'Blocks in the coil, times eight').onChange(
		later
	);
	fc.add(P, 'coreFat', 0.2, 4, 0.01).name('Block thickness').onChange(later);
	fc.add(P, 'coreLen', 0.2, 3, 0.01).name('Block length').onChange(later);
	tip(fc.add(P, 'coreTint', 0, 1, 0.01).name('Tint'), 'How much colour the core takes (obsidian)');
	fc.addColor(P, 'coreCol').name('Tint colour');
	fc.add(P, 'coreGlow', 0, 4, 0.01).name('Brightness').onChange(later);
	const fm = fr.addFolder('Motion');
	fm.add(P, 'solo', {
		everything: 'all',
		turn: 'turn',
		lean: 'lean',
		drift: 'drift',
		planes: 'planes',
		'central ring': 'centre'
	}).name('Show alone');
	tip(fm.add(P, 'hover').name('Loose near mouse'), 'Stones break loose only near the mouse');
	tip(fm.add(P, 'stir', 0, 1, 0.01).name('Loose by hand'), '0 calm, 1 loose');
	fm.add(P, 'spin', 0, 6, 0.01).name('Speed: all');
	tip(fm.add(P, 'turn', 0, 4, 0.01).name('Speed: turn'), 'Each stone turns about its own centre');
	fm.add(P, 'leanPace', 0, 6, 0.01).name('Speed: lean');
	tip(fm.add(P, 'orbit', 0, 12, 0.01).name('Speed: drift'), 'Stones drift round their orbits');
	tip(fm.add(P, 'precess', 0, 8, 0.01).name('Speed: planes'), 'The planes of the orbits swing');
	tip(
		fm.add(P, 'shut', 0, 1, 0.01).name('Ring shut'),
		'Central ring: share of the time it is shut'
	);
	const ft = gui.addFolder('Threads: attention');
	ft.add(P, 'threads', 0, 60, 1).name('How many').onChange(later);
	ft.add(P, 'threadTo', ['centre', 'sky', 'pieces']).name('Run').onChange(later);
	ft.add(P, 'threadGlow', 0, 2, 0.01).name('Strength');
	ft.add(P, 'arc', 0, 1.5, 0.01).name('Curve');
	ft.add(P, 'knot', 0.02, 0.6, 0.01).name('Rope opens at');
	ft.add(P, 'rope', 0, 6, 0.01).name('Rope thickness');
	const fts = ft.addFolder('Up and over only');
	fts.add(P, 'sky', 0.2, 5, 0.01).name('How high');
	fts.add(P, 'comb', 1, 12, 1).name('Threads per slab').onChange(later);
	fts.add(P, 'square', 0.15, 1, 0.01).name('Square (0) to round (1)');
	fts.add(P, 'bundle', 0, 4, 0.01).name('Bundle width');
	fts.add(P, 'uneven', 0, 2, 0.01).name('Uneven spacing');
	fts.add(P, 'fan', 0, 0.6, 0.01).name('Turn higher');
	const fw = gui.addFolder('Floor: the world');
	fw.add(P, 'floor', ['basalt', 'flat']).name('Ground').onChange(later);
	fw.add(P, 'pave', 0, 1, 0.01).name('Panels').onChange(later);
	fw.add(P, 'paveScale', 0.3, 8, 0.01).name('Panel size').onChange(later);
	fw.add(P, 'gloss', 0, 0.95, 0.01).name('Polish').onChange(later);
	fw.add(P, 'tile', 5, 60, 1).name('Basalt size').onChange(later);
	const fwl = fw.addFolder('Work on the floor');
	fwl
		.add(P, 'world', ['lines', 'arcs', 'structures', 'both', 'nothing'])
		.name('Shown as')
		.onChange(later);
	fwl.add(P, 'worldAmount', 0, 1, 0.01).name('Amount').onChange(later);
	fwl.add(P, 'lineW', 0.1, 6, 0.05).name('Line width').onChange(later);
	fwl.add(P, 'lineScale', 0.5, 6, 0.05).name('Line spacing').onChange(later);
	const fl = gui.addFolder('Light');
	fl.add(P, 'apW', 0.3, 30, 0.1).name('Slit width').onChange(apply);
	fl.add(P, 'apH', 20, 900, 1).name('Slit height').onChange(apply);
	fl.add(P, 'apPower', 0, 8, 0.01).name('Slit brightness').onChange(apply);
	fl.add(P, 'light', 0, 20, 0.1).name('Light it throws').onChange(apply);
	fl.add(P, 'lightY', 2, 200, 1).name('Light height').onChange(apply);
	fl.add(P, 'fill', 0, 3, 0.01).name('Front light').onChange(apply);
	fl.add(P, 'ambient', 0, 0.6, 0.005).name('Light everywhere').onChange(apply);
	fl.add(P, 'haze', 0, 2, 0.01).name('Haze').onChange(apply);
	fl.add(P, 'grain', 0, 1, 0.01).name('Grain').onChange(apply);
	fl.add(P, 'exposure', 0.3, 3, 0.01).name('Exposure').onChange(apply);
	gui.add(act, 'New arrangement');
	gui.add(act, 'Show settings as text');
	gui.add(act, 'Reset');
	[fs, fr, fq, fm, fo, fc, ft, fts, fw, fwl, fl].forEach((f) => f.close());
	if (window.innerWidth < 760) gui.close();

	function refresh() {
		playing = false;
		rebuildAt = 0;
		gui.controllersRecursive().forEach((controller) => controller.updateDisplay());
		applyStudy();
		scene.build();
		resize();
		writeHash();
	}

	function load(values: Record<string, unknown>, fromHash: boolean) {
		const controls = new Map(
			gui.controllersRecursive().map((controller) => [controller.property, controller])
		);
		for (const key of Object.keys(P) as (keyof typeof P)[]) {
			const raw = values[key];
			const original = defaults[key];
			const controller = controls.get(key);
			if (typeof original === 'number') {
				const value = fromHash && typeof raw === 'string' && raw.trim() ? Number(raw) : raw;
				if (typeof value !== 'number' || !Number.isFinite(value)) continue;
				if (controller instanceof NumberController) {
					const bounded = Math.min(
						controller._max ?? Infinity,
						Math.max(controller._min ?? -Infinity, value)
					);
					Object.assign(P, { [key]: controller._step === 1 ? Math.round(bounded) : bounded });
				} else {
					const range = extraRanges[key as keyof typeof extraRanges];
					if (range && value >= range[0] && value <= range[1]) Object.assign(P, { [key]: value });
				}
			} else if (typeof original === 'boolean') {
				if (typeof raw === 'boolean' || (fromHash && (raw === 'true' || raw === 'false'))) {
					Object.assign(P, { [key]: raw === true || raw === 'true' });
				}
			} else if (typeof raw === 'string') {
				if (
					(controller instanceof OptionController && controller._values.includes(raw)) ||
					(controller instanceof ColorController && /^#[\da-f]{6}$/i.test(raw)) ||
					(key === 'body' &&
						['iris', 'fan', 'orbits', 'ophanim', 'assemblies', 'rings', 'recursive'].includes(
							raw
						)) ||
					(key === 'pieces' && ['casts', 'real pieces'].includes(raw)) ||
					(key === 'coreForm' && ['coil', 'rings'].includes(raw))
				) {
					Object.assign(P, { [key]: raw });
				}
			}
		}
		if (typeof values.view === 'string' && scene.views.includes(values.view)) vv.view = values.view;
		scene.setView(vv.view, true);
		refresh();
	}

	function readHash() {
		Object.assign(P, defaults);
		vv.view = 'Presence';
		load(Object.fromEntries(new URLSearchParams(location.hash.slice(1))), true);
	}

	if (location.hash) readHash();
	else resize();
	gui.onFinishChange(writeHash);
	window.addEventListener('hashchange', readHash, { signal });
	window.addEventListener('resize', resize, { signal });
	dialog.addEventListener(
		'close',
		() => {
			if (dialog.returnValue !== 'load') return;
			try {
				const values = JSON.parse(settingsText.value);
				if (!values || typeof values !== 'object' || Array.isArray(values)) throw new Error();
				load(values, false);
			} catch {
				dialog.showModal();
				settingsText.setCustomValidity('Enter a JSON settings object.');
				settingsText.reportValidity();
			}
		},
		{ signal }
	);
	settingsText.addEventListener('input', () => settingsText.setCustomValidity(''), { signal });

	function tick(now: number) {
		frame = 0;
		const dt = Math.min(0.1, (now - last) / 1000);
		last = now;
		if ((!motion.matches && !P.freeze) || playing) time += dt * P.motionRate;
		if (rebuildAt && now > rebuildAt) {
			rebuildAt = 0;
			scene.build();
		}
		if (playing) {
			P.session = Math.min(1, P.session + dt / 24);
			if (P.session >= 1) {
				playing = false;
				writeHash();
			}
		}
		scene.render(time, P.session, P.medium === 'cinema' ? undefined : drawGraphic);
		schedule();
	}
	function schedule() {
		if (!stopped && !frame && !document.hidden) {
			frame = requestAnimationFrame(tick);
		}
	}
	document.addEventListener(
		'visibilitychange',
		() => {
			last = performance.now();
			schedule();
		},
		{ signal }
	);
	schedule();
	return () => {
		if (stopped) return;
		stopped = true;
		cancelAnimationFrame(frame);
		listeners.abort();
		gui.destroy();
		graphic.remove();
		scene.dispose();
	};
}
