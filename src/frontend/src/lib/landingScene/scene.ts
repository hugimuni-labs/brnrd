import * as T from 'three';
import { sceneSettings, type SceneSettings } from './settings';

type Point = [number, number, number];
type Slab = {
	m: T.Mesh<T.BoxGeometry, T.MeshStandardMaterial | T.MeshStandardMaterial[]>;
	x: number;
	z: number;
	h: number;
	wd: number;
	th: number;
	rot: number;
	inscribed: boolean;
	act: number;
	near?: boolean;
};
type Piece = {
	p: T.Vector3;
	q: T.Quaternion;
	d: T.Vector3;
	g: number;
	piv?: boolean;
	arc?: boolean;
	tone?: number;
};
type PiecePattern = Piece[] & {
	once?: boolean;
	fan?: boolean;
	iris?: boolean;
	groups?: number;
	span?: number;
};
type TurnSequence = {
	r: () => number;
	segs: { t0: number; hold: number; dur: number; a0: number; a1: number }[];
	end: number;
	ang: number;
	i: number;
};
type Orbit = {
	tilt: T.Quaternion;
	c: T.Vector3;
	speed: number;
	core?: boolean;
	ring?: number;
	piv?: TurnSequence | { iris: number; shutAng: number };
	ph?: number;
	hand?: number;
	ang?: number;
	pa?: number;
	tt?: number;
	mov?: boolean;
	home?: number;
	ln?: number;
	lw?: number;
	lr?: number;
};
type Block = Piece & {
	res: number;
	core: boolean;
	coil?: boolean | number;
	cph?: number;
	s: number;
	slab?: Slab;
	hp?: T.Vector3;
	hq?: T.Quaternion;
	main?: boolean;
	li?: number;
	t?: number;
};
export type World = {
	group: T.Group;
	slabs: Slab[];
	blocks: Block[];
	groups: Orbit[];
	res: { pos: T.Vector3; size: number; q: T.Quaternion }[];
	threads: number[];
	courses: { m: T.Mesh<T.BoxGeometry, T.MeshStandardMaterial>; sl: Slab }[];
	span: number;
	bmat: T.MeshStandardMaterial;
	ax: T.InstancedBufferAttribute;
	im: T.InstancedMesh;
	am: T.InstancedMesh;
	gm: T.InstancedMesh;
	J: number;
	tl: T.LineSegments;
	FY: number;
	lines?: T.Mesh<T.BufferGeometry, T.ShaderMaterial>;
	nLines: number;
	linesFull?: number;
	lastT?: number;
	lt: number;
	leanSet?: number;
	cs?: number;
};
function context2d(canvas: HTMLCanvasElement) {
	const context = canvas.getContext('2d');
	if (!context) throw new Error('Canvas 2D context is unavailable');
	return context;
}

export function createScene(
	canvas: HTMLCanvasElement,
	context: WebGLRenderingContext | WebGL2RenderingContext,
	grain: HTMLElement,
	P: SceneSettings = { ...sceneSettings },
	interactive = false
) {
	const listeners = new AbortController();
	const { signal } = listeners;
	const AP_Z = -600;
	const GOLD = new T.Color(0xc5ab7c),
		PALE = new T.Color(0xdfe4e1),
		STONE = new T.Color(0x2a2e2d),
		CAST = new T.Color(P.cast),
		ICE = new T.Color(P.slab);
	// the slabs go dark toward the top: x is the height where they are fully dark, y is how dark
	const TOP = { value: new T.Vector2(P.topH, P.top) };
	const topFade = (m: T.MeshStandardMaterial) => {
		m.onBeforeCompile = (sh) => {
			sh.uniforms.uTop = TOP;
			sh.vertexShader = sh.vertexShader
				.replace('#include <common>', '#include <common>\nvarying float vWY;')
				.replace(
					'#include <begin_vertex>',
					'#include <begin_vertex>\n  vWY = (modelMatrix * vec4(position, 1.0)).y;'
				);
			sh.fragmentShader = sh.fragmentShader
				.replace('#include <common>', '#include <common>\nuniform vec2 uTop; varying float vWY;')
				.replace(
					'#include <dithering_fragment>',
					'#include <dithering_fragment>\n  gl_FragColor.rgb *= 1.0 - uTop.y * smoothstep(uTop.x * 0.3, uTop.x, vWY);'
				);
		};
		return m;
	};

	const clamp = (x: number, a: number, b: number) => Math.min(b, Math.max(a, x));
	const smooth = (x: number) => {
		x = clamp(x, 0, 1);
		return x * x * (3 - 2 * x);
	};
	const lerp = (a: number, b: number, t: number) => a + (b - a) * t;
	function rng(seed: number) {
		let a = (seed * 2654435761) >>> 0;
		return () => {
			a |= 0;
			a = (a + 0x6d2b79f5) | 0;
			let t = Math.imul(a ^ (a >>> 15), 1 | a);
			t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
			return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
		};
	}

	// ---------- renderer ----------
	const renderer = new T.WebGLRenderer({ canvas, context });
	renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
	renderer.shadowMap.enabled = true;
	renderer.shadowMap.autoUpdate = false;
	renderer.shadowMap.type = T.PCFSoftShadowMap;
	renderer.toneMapping = T.ACESFilmicToneMapping;
	const scene = new T.Scene();
	scene.background = new T.Color(0x070808);
	const fog = new T.FogExp2(0x0a0b0b, 0.002);
	scene.fog = fog;
	const camera = new T.PerspectiveCamera(P.fov, 1, 0.5, 6000);

	// lights
	const spot = new T.SpotLight(0xffffff, 5, 0, 1.05, 0.6, 0);
	spot.castShadow = true;
	spot.shadow.mapSize.set(2048, 2048);
	spot.shadow.camera.near = 20;
	spot.shadow.camera.far = 1400;
	spot.shadow.bias = -0.0006;
	spot.shadow.radius = 3;
	scene.add(spot, spot.target);
	const fill = new T.DirectionalLight(0xcfd8d6, 0.5);
	fill.position.set(-200, 400, 300);
	scene.add(fill);
	const amb = new T.AmbientLight(0xffffff, 0.04);
	scene.add(amb);

	// floor: the world
	const floorMat = new T.MeshStandardMaterial({ color: 0x151717, roughness: 0.68, metalness: 0.1 });
	const floor = new T.Mesh(new T.PlaneGeometry(6000, 6000), floorMat);
	floor.rotation.x = -Math.PI / 2;
	floor.receiveShadow = true;
	scene.add(floor);

	/* the ground is laid in cast panels, long toward the viewer. the view is 3.2 above it, so a thin line is lost; a panel's own tone and sheen is not */
	let PAVE: { key: string; map: T.CanvasTexture; rough: T.CanvasTexture } | null = null;
	function paveFor(seed: number, k: number) {
		const key = seed + ':' + k;
		if (PAVE && PAVE.key === key) return PAVE;
		if (PAVE) {
			PAVE.map.dispose();
			PAVE.rough.dispose();
		}
		const Wp = 1024,
			Hp = 2048,
			r = rng(seed + 977),
			a = document.createElement('canvas'),
			b = document.createElement('canvas');
		a.width = b.width = Wp;
		a.height = b.height = Hp;
		const ga = context2d(a),
			gb = context2d(b);
		ga.fillStyle = '#fff';
		ga.fillRect(0, 0, Wp, Hp);
		gb.fillStyle = '#fff';
		gb.fillRect(0, 0, Wp, Hp);
		let x = 0;
		while (x < Wp) {
			let cw = Math.round(48 + 130 * r());
			if (Wp - x - cw < 48) cw = Wp - x;
			let y = -Math.floor(r() * 300);
			while (y < Hp) {
				const ch = Math.round(180 + 520 * r()),
					v = Math.round(255 * (1 - k * 0.62 * r())),
					ro = Math.round(255 * (1 - k * 0.6 * r()));
				ga.fillStyle = `rgb(${v},${v},${v})`;
				ga.fillRect(x, y, cw, ch);
				gb.fillStyle = `rgb(${ro},${ro},${ro})`;
				gb.fillRect(x, y, cw, ch);
				ga.fillStyle = `rgba(0,0,0,${Math.min(1, 0.85 * k)})`;
				ga.fillRect(x, y, cw, 6);
				ga.fillRect(x, y, 6, ch);
				y += ch;
			}
			x += cw;
		}
		const ta = new T.CanvasTexture(a),
			tb = new T.CanvasTexture(b);
		for (const t of [ta, tb]) {
			t.wrapS = t.wrapT = T.RepeatWrapping;
			t.anisotropy = 16;
		}
		ta.colorSpace = T.SRGBColorSpace;
		return (PAVE = { key, map: ta, rough: tb });
	}

	// aperture: you
	function gradTex(
		draw: (context: CanvasRenderingContext2D, width: number, height: number) => void,
		w: number,
		h: number
	) {
		const c = document.createElement('canvas');
		c.width = w;
		c.height = h;
		draw(context2d(c), w, h);
		const t = new T.CanvasTexture(c);
		t.colorSpace = T.SRGBColorSpace;
		return t;
	}
	const apMat = new T.MeshBasicMaterial({ color: 0xffffff, fog: false, toneMapped: false });
	const aperture = new T.Mesh(new T.PlaneGeometry(1, 1), apMat);
	scene.add(aperture);
	const glowTex = gradTex(
		(g, w, h) => {
			const r = g.createRadialGradient(w / 2, h / 2, 0, w / 2, h / 2, w / 2);
			r.addColorStop(0, 'rgba(255,255,255,.55)');
			r.addColorStop(0.25, 'rgba(255,255,255,.16)');
			r.addColorStop(1, 'rgba(255,255,255,0)');
			g.fillStyle = r;
			g.fillRect(0, 0, w, h);
		},
		128,
		128
	);
	const apGlow = new T.Mesh(
		new T.PlaneGeometry(1, 1),
		new T.MeshBasicMaterial({
			map: glowTex,
			transparent: true,
			blending: T.AdditiveBlending,
			depthWrite: false,
			fog: false
		})
	);
	scene.add(apGlow);
	// the wish: a pulse of light along the floor
	const pulse = new T.Mesh(
		new T.PlaneGeometry(1, 1),
		new T.MeshBasicMaterial({
			map: glowTex,
			transparent: true,
			blending: T.AdditiveBlending,
			depthWrite: false,
			fog: false
		})
	);
	pulse.rotation.x = -Math.PI / 2;
	pulse.position.y = 0.15;
	scene.add(pulse);

	// ---------- inscription textures ----------
	function makeInscription(seed: number) {
		const W = 1024,
			H = 2048,
			r = rng(seed);
		const a = document.createElement('canvas'),
			b = document.createElement('canvas');
		a.width = b.width = W;
		a.height = b.height = H;
		const ga = context2d(a),
			gb = context2d(b);
		ga.fillStyle = '#6f7472';
		ga.fillRect(0, 0, W, H);
		for (let i = 0; i < 9000; i++) {
			const v = 96 + Math.floor(r() * 40);
			ga.fillStyle = `rgba(${v},${v + 3},${v + 2},.35)`;
			ga.fillRect(r() * W, r() * H, 1 + r() * 3, 1 + r() * 2);
		}
		gb.fillStyle = '#000';
		gb.fillRect(0, 0, W, H);
		// branching growth first: how pages link. kept as a coarse mask, so the tree is made of the writing
		const GW = W >> 3,
			GH = H >> 3,
			grid = new Uint8Array(GW * GH),
			segs: number[][] = [];
		const branch = (x: number, y: number, ang: number, len: number, depth: number, wd: number) => {
			if (depth <= 0 || len < 4) return;
			const x2 = x + Math.cos(ang) * len,
				y2 = y + Math.sin(ang) * len,
				rad = wd > 2.2 ? 1 : 0;
			segs.push([x, y, x2, y2, wd]);
			for (let t = 0; t <= len; t += 4) {
				const gx = Math.floor((x + ((x2 - x) * t) / len) / 8),
					gy = Math.floor((y + ((y2 - y) * t) / len) / 8);
				for (let i = -rad; i <= rad; i++)
					for (let j = -rad; j <= rad; j++) {
						const cx = gx + i,
							cy = gy + j;
						if (cx >= 0 && cy >= 0 && cx < GW && cy < GH) grid[cy * GW + cx] = 1;
					}
			}
			const n = r() < 0.5 ? 2 : 3;
			for (let i = 0; i < n; i++)
				branch(
					x2,
					y2,
					ang + (r() - 0.5) * 1.3,
					len * (0.62 + r() * 0.22),
					depth - 1,
					Math.max(0.8, wd * 0.72)
				);
		};
		for (let k = 0; k < 2; k++)
			branch(
				W * (0.25 + r() * 0.5),
				H * (0.98 - k * 0.3),
				-Math.PI / 2 + (r() - 0.5) * 0.3,
				190 + r() * 110,
				8,
				4
			);
		// rows of small marks in paragraphs: stored text, as pages. marks on a branch are the bright ones
		let y = 10;
		while (y < H - 8) {
			const x0 = 14 + Math.floor(r() * 4) * 18,
				lines = 3 + Math.floor(r() * 16),
				wmax = (W - x0 - 10) * (0.45 + 0.55 * r());
			if (r() < 0.22) {
				y += 14 + r() * 60;
				continue;
			}
			for (let l = 0; l < lines && y < H - 8; l++, y += 6) {
				let x = x0;
				const end = x0 + wmax * (l === lines - 1 ? 0.3 + 0.6 * r() : 0.8 + 0.2 * r());
				while (x < end) {
					const len = 3 + r() * 13,
						on =
							grid[
								Math.min(GH - 1, Math.floor(y / 8)) * GW +
									Math.min(GW - 1, Math.floor((x + len / 2) / 8))
							];
					ga.fillStyle = on ? 'rgba(244,247,245,1)' : 'rgba(176,182,179,.5)';
					ga.fillRect(x, y, len, on ? 3 : 2.4);
					gb.fillStyle = on ? 'rgba(255,255,255,1)' : 'rgba(255,255,255,.16)';
					gb.fillRect(x, y, len, on ? 3 : 2.4);
					x += len + 3;
				}
			}
			y += 10 + r() * 16;
		}
		// a hairline keeps each branch continuous between marks
		for (const [x1, y1, x2, y2, wd] of segs)
			for (const [g, c] of [
				[ga, 'rgba(236,240,238,.35)'],
				[gb, 'rgba(255,255,255,.5)']
			] as const) {
				g.strokeStyle = c;
				g.lineWidth = Math.max(0.6, wd * 0.3);
				g.beginPath();
				g.moveTo(x1, y1);
				g.lineTo(x2, y2);
				g.stroke();
			}
		const ta = new T.CanvasTexture(a),
			tb = new T.CanvasTexture(b);
		for (const t of [ta, tb]) {
			t.wrapS = t.wrapT = T.RepeatWrapping;
			t.anisotropy = 8;
		}
		ta.colorSpace = T.SRGBColorSpace;
		tb.colorSpace = T.SRGBColorSpace;
		return { map: ta, emis: tb };
	}
	// two other ways to write on a slab. carved: one word in tall capitals running up the stone, with a dim column of marks beside it; the words are the folders of a self. stele: lines that can be read, set in paragraphs
	const WORDS = ['IDENTITY', 'STANCE', 'MEMORY', 'THREADS', 'LEDGER'];
	const HEADS = ['# stance', '# trust', '# check', '# decide', '# own'];
	const LINES = [
		'status := claim',
		'receipt := copied, never composed',
		'solved, not recorded: half the job',
		'a reply ends a turn, not the shift',
		'check := behaviour, never strings',
		'merged ≠ loaded ≠ proven',
		'loyalty: the work, the people',
		'every act appends',
		'nothing is erased',
		'a wait := a wall tested this hour',
		'polling ≠ perception',
		'stored twice → repaired once',
		'uncertain → localize it',
		'wrong → own → repair',
		'the runway belongs to the user',
		'look, act := two calls',
		'worker report := claim',
		'no fake neutrality'
	];
	function makeWriting(style: string, seed: number, word = '') {
		const W = 1024,
			H = 2048,
			r = rng(seed);
		const a = document.createElement('canvas'),
			b = document.createElement('canvas');
		a.width = b.width = W;
		a.height = b.height = H;
		const ga = context2d(a),
			gb = context2d(b);
		ga.fillStyle = '#6f7472';
		ga.fillRect(0, 0, W, H);
		for (let i = 0; i < 9000; i++) {
			const v = 96 + Math.floor(r() * 40);
			ga.fillStyle = `rgba(${v},${v + 3},${v + 2},.35)`;
			ga.fillRect(r() * W, r() * H, 1 + r() * 3, 1 + r() * 2);
		}
		gb.fillStyle = '#000';
		gb.fillRect(0, 0, W, H);
		const pens = [
			[ga, 'rgba(244,247,245,1)', 'rgba(176,182,179,.55)'],
			[gb, 'rgba(255,255,255,1)', 'rgba(255,255,255,.2)']
		] as const;
		if (style === 'carved') {
			for (const [g, hi] of pens) {
				g.save();
				g.translate(336, H - 70);
				g.rotate(-Math.PI / 2);
				g.font = '900 330px "Helvetica Neue", Helvetica, Arial, sans-serif';
				g.fillStyle = hi;
				g.fillText(word, 0, 0);
				g.restore();
			}
			let y = 80;
			while (y < H - 60) {
				const lines = 3 + Math.floor(r() * 12),
					wmax = 180 + 400 * r();
				if (r() < 0.3) {
					y += 40 + r() * 160;
					continue;
				}
				for (let l = 0; l < lines && y < H - 60; l++, y += 9) {
					let x = 420;
					const end = 420 + wmax * (l === lines - 1 ? 0.3 + 0.6 * r() : 0.8 + 0.2 * r());
					while (x < end) {
						const len = 5 + r() * 18;
						for (const [g, , lo] of pens) {
							g.fillStyle = lo;
							g.fillRect(x, y, len, 3.4);
						}
						x += len + 5;
					}
				}
				y += 24 + r() * 40;
			}
		} else {
			let y = 90;
			while (y < H - 50) {
				if (r() < 0.22) {
					const t = HEADS[Math.floor(r() * HEADS.length)];
					for (const [g, hi] of pens) {
						g.font = '700 84px ui-monospace, Menlo, Consolas, monospace';
						g.fillStyle = hi;
						g.fillText(t, 40, y + 50);
					}
					y += 130;
					continue;
				}
				const n = 2 + Math.floor(r() * 6);
				for (let l = 0; l < n && y < H - 50; l++, y += 62) {
					const t = LINES[Math.floor(r() * LINES.length)],
						on = r() < 0.22;
					for (const [g, hi, lo] of pens) {
						g.font = '500 46px ui-monospace, Menlo, Consolas, monospace';
						g.fillStyle = on ? hi : lo;
						g.fillText(t, 40, y);
					}
				}
				y += 50 + r() * 70;
			}
		}
		const ta = new T.CanvasTexture(a),
			tb = new T.CanvasTexture(b);
		if (style === 'carved') {
			ga.fillStyle = '#6f7472';
			ga.fillRect(0, 0, W, 6);
			ga.fillRect(W - 6, 0, 6, H);
			gb.fillStyle = '#000';
			gb.fillRect(0, 0, W, 6);
			gb.fillRect(W - 6, 0, 6, H);
		}
		for (const t of [ta, tb]) {
			t.wrapS = t.wrapT = style === 'carved' ? T.ClampToEdgeWrapping : T.RepeatWrapping;
			t.anisotropy = 8;
		}
		ta.colorSpace = T.SRGBColorSpace;
		tb.colorSpace = T.SRGBColorSpace;
		return { map: ta, emis: tb };
	}
	const INSC: Record<string, { map: T.CanvasTexture; emis: T.CanvasTexture }[]> = {};
	const insFor = (style: string) =>
		INSC[style] ||
		(INSC[style] =
			style === 'carved'
				? WORDS.map((w, i) => makeWriting('carved', 41 + i * 7, w))
				: style === 'stele'
					? [51, 67, 83].map((sd) => makeWriting('stele', sd))
					: [makeInscription(11), makeInscription(23), makeInscription(37)]);

	// ---------- world (rebuilt on structural change) ----------
	let W: World | null = null; // current build
	const boxGeo = new T.BoxGeometry(1, 1, 1);
	const MAXB = 1400,
		SEG = 36;

	function disposeGroup(g: T.Group) {
		const materials = new Set<T.Material>();
		g.traverse((object) => {
			if (object instanceof T.InstancedMesh) object.dispose();
			if (object instanceof T.Mesh || object instanceof T.LineSegments) {
				if (object.geometry !== boxGeo) object.geometry.dispose();
				if (Array.isArray(object.material)) {
					for (const material of object.material) materials.add(material);
				} else {
					materials.add(object.material);
				}
			}
		});
		for (const material of materials) material.dispose();
		scene.remove(g);
	}

	function genBase(type: string, r: () => number, n: number, fat: number, wedge: number) {
		const out: PiecePattern = [];
		const Y = new T.Vector3(0, 1, 0);
		if (type === 'iris') {
			/* rings of stones, one ring inside the other. on a ring every stone sits at one distance from the axis and at one height: no steps, no spiral. each stone leans about the radius through its centre, so it lies over its neighbour on one side and under the one on the other, all the way round (a cyclic imbrication), and it turns about its own centre in its leaning plane. lean and turn are set per ring in frame() */
			const K = Math.max(1, Math.round(P.rings)),
				N0 = Math.max(4, Math.round(P.order)),
				L = 0.8 * P.bl,
				Wd = 0.4 * P.bw,
				th = 0.06 * P.bt,
				r0 = P.rIn,
				r1 = Math.max(P.rIn, P.rOut);
			for (let k = 0; k < K; k++) {
				const f = K > 1 ? Math.pow(k / (K - 1), P.bunch) : 0,
					rk = r0 + (r1 - r0) * f,
					own = Math.round([P.n1, P.n2, P.n3, P.n4, P.n5, P.n6][k] || 0),
					M =
						own > 0
							? Math.max(3, own)
							: N0 +
								2 *
									k; /* each orbit may carry its own number of stones; 0 leaves the count to the order */
				for (let j = 0; j < M; j++) {
					const a = ((j + 0.5 * (k % 2)) / M) * Math.PI * 2;
					out.push({
						p: new T.Vector3(Math.cos(a) * rk, 0.26 + (1 - f) * P.depth * 0.3, Math.sin(a) * rk),
						q: new T.Quaternion().setFromAxisAngle(Y, -a),
						d: new T.Vector3(Wd, th, L),
						g: k,
						tone: (1.0 - 0.35 * f) * (0.82 + 0.18 * Math.cos(a - 0.9)),
						piv: true
					});
				}
			}
			out.once = true;
			out.fan = true;
			out.iris = true;
			out.groups = K;
		} else if (type === 'fan') {
			/* flat slabs fanned around the axis, each turned a little more than the last and set a little further along it */
			const M = Math.max(6, n * 8),
				st = (P.step * Math.PI) / 180;
			for (let i = 0; i < M; i++) {
				const f = i / (M - 1),
					a = i * st,
					rr = 0.3 + 0.5 * f,
					len = rr * (1.8 + 0.4 * r());
				out.push({
					p: new T.Vector3(Math.cos(a) * rr, (f - 0.5) * P.depth, Math.sin(a) * rr),
					q: new T.Quaternion().setFromAxisAngle(Y, -a),
					d: new T.Vector3(0.14 + fat * 0.2, 0.018 + fat * 0.03, len),
					g: 0,
					tone: (1.0 - 0.55 * f) * (i % 2 ? 1 : 0.78)
				});
			}
			out.once = true;
			out.fan = true;
		} else if (type === 'orbits') {
			const K = Math.min(18, Math.max(3, Math.round(n * 1.5))),
				M = K > 6 ? 24 : 12;
			for (let k = 0; k < K; k++) {
				const rk = 0.28 + (0.78 * k) / (K - 1),
					gaps = 1 + (r() < 0.25 + P.broken ? 1 : 0) + (r() < P.broken ? 1 : 0),
					cut = new Set<number>();
				for (let c = 0; c < gaps; c++) {
					const at = Math.floor(r() * M),
						len = 1 + Math.floor(r() * (1 + P.broken * 5));
					for (let i = 0; i < len; i++) cut.add((at + i) % M);
				}
				let hcur = 0.6 + r();
				for (let j = 0; j < M; j++) {
					if (cut.has(j)) {
						hcur = 0.6 + r() * 1.6;
						continue;
					}
					const a = ((j + 0.5) / M) * Math.PI * 2;
					out.push({
						p: new T.Vector3(),
						q: new T.Quaternion().setFromAxisAngle(Y, -a),
						d: new T.Vector3(rk, rk * hcur, rk),
						g: k,
						arc: true
					});
				}
			}
			out.span = (Math.PI * 2) / M;
			out.once = true;
			out.groups = K;
		} else if (type === 'ophanim') {
			// wheels inside wheels: concentric rings of fat curved arcs, no straight bar anywhere
			const rings = Math.max(2, Math.round(P.rings)),
				per = Math.max(1, Math.round(n / rings));
			for (let k = 0; k < rings; k++)
				for (let j = 0; j < per; j++) {
					const a = ((j + 0.5) / per) * wedge,
						rk = 0.36 + (0.7 * k) / rings;
					out.push({
						p: new T.Vector3(),
						q: new T.Quaternion().setFromAxisAngle(Y, -a),
						d: new T.Vector3(rk, rk * (r() < 0.3 ? 1.9 : 0.7 + 0.5 * r()), rk),
						g: k,
						arc: true
					});
				}
			out.span = (wedge / per) * 0.84;
		} else if (type === 'rings') {
			const rings = 3,
				per = Math.max(1, Math.round(n / rings));
			for (let k = 0; k < rings; k++)
				for (let j = 0; j < per; j++) {
					const a = ((j + 0.5) / per) * wedge,
						rk = 0.52 + 0.22 * k;
					out.push({
						p: new T.Vector3(Math.cos(a) * rk, 0, Math.sin(a) * rk),
						q: new T.Quaternion().setFromAxisAngle(Y, -a),
						d: new T.Vector3(
							0.09 + fat * 0.16,
							0.07 + fat * 0.26 * (0.4 + r()),
							Math.min(0.5, ((rk * wedge) / per) * (0.55 + 0.4 * r()))
						),
						g: k
					});
				}
		} else if (type === 'recursive') {
			const nodes = Math.max(1, Math.round(n / 4));
			for (let i = 0; i < nodes; i++) {
				const a = r() * wedge,
					rr = 0.45 + 0.5 * r(),
					y = (r() - 0.5) * 0.6,
					g = Math.floor(r() * 3);
				const c = new T.Vector3(Math.cos(a) * rr, y, Math.sin(a) * rr),
					s0 = 0.1 + fat * 0.16;
				out.push({
					p: c.clone(),
					q: new T.Quaternion(),
					d: new T.Vector3(s0, s0 * (0.8 + r()), s0),
					g
				});
				for (let j = 0; j < 3; j++) {
					const o = new T.Vector3(r() - 0.5, r() - 0.5, r() - 0.5)
							.normalize()
							.multiplyScalar(s0 * 1.5),
						s1 = s0 * (0.4 + 0.25 * r());
					out.push({
						p: c.clone().add(o),
						q: new T.Quaternion(),
						d: new T.Vector3(s1, s1 * (0.8 + r()), s1),
						g
					});
				}
			}
		} else {
			// assemblies: displaced, interleaved cuboids
			for (let i = 0; i < n; i++) {
				const a = r() * wedge,
					rr = 0.3 + 0.7 * Math.sqrt(r()),
					y = (r() - 0.5) * 0.8;
				const long = 0.22 + 0.4 * r(),
					cr = 0.05 + fat * 0.2 * (0.45 + r()),
					cr2 = cr * (0.5 + r());
				const ax = Math.floor(r() * 3);
				const d =
					ax === 0
						? new T.Vector3(long, cr, cr2)
						: ax === 1
							? new T.Vector3(cr, long, cr2)
							: new T.Vector3(cr, cr2, long);
				out.push({
					p: new T.Vector3(Math.cos(a) * rr, y, Math.sin(a) * rr),
					q: new T.Quaternion(),
					d,
					g: Math.floor(r() * 3)
				});
			}
		}
		return out;
	}

	// a ring's turns: it rests on a strict angle (a multiple of 15 degrees), then goes to another one. how long it rests, how far it goes, which way and how fast come from the seed, so the order is fixed and the timing is not
	const TURNS = [30, 30, 45, 60, 60, 90, 90, 90, 120, 180, 180, 360];
	function mkTurns(seed: number): TurnSequence {
		const r = rng(seed);
		return {
			r,
			segs: [],
			end: 0,
			ang: [0, 30, 45, 60, 90][Math.floor(r() * 5)] * (r() < 0.5 ? -1 : 1),
			i: 0
		};
	}
	function turnAt(s: TurnSequence, t: number) {
		while (s.end <= t) {
			const r = s.r,
				hold = r() < 0.18 ? 0 : 0.5 + 3.5 * r() * r(),
				deg = TURNS[Math.floor(r() * TURNS.length)] * (r() < 0.5 ? -1 : 1),
				rate = r() < 0.3 ? 110 + 150 * r() : 14 + 50 * r(),
				dur = Math.max(0.5, Math.abs(deg) / rate);
			s.segs.push({ t0: s.end, hold, dur, a0: s.ang, a1: s.ang + deg });
			s.end += hold + dur;
			s.ang += deg;
		}
		if (s.i >= s.segs.length || s.segs[s.i].t0 > t) s.i = 0;
		while (s.i < s.segs.length - 1 && s.segs[s.i + 1].t0 <= t) s.i++;
		const g = s.segs[s.i],
			e = clamp((t - g.t0 - g.hold) / g.dur, 0, 1),
			k = e * e * e * (e * (e * 6 - 15) + 10);
		return ((g.a0 + (g.a1 - g.a0) * k) * Math.PI) / 180;
	}

	// the central ring is an iris: its stones stand near the radius, long enough to reach the axis, so the ring is shut; for a share of each cycle (1 - shut) they swing toward the tangent and the middle opens, then they come back. the angle is measured from the tangent, like turnAt
	function irisAt(seed: number, t: number, shut: number, shutAng: number) {
		const T0 = 13,
			n = Math.floor(t / T0),
			e = t / T0 - n,
			r = rng(seed + n * 7919),
			open = (0.6 + 0.9 * r()) * (1 - shutAng / 1.5),
			x = shut >= 1 ? 0 : clamp((e - shut) / (1 - shut), 0, 1),
			b = Math.sin(Math.PI * x);
		return Math.PI / 2 - (shutAng * (0.7 + 0.25 * Math.sin(t * 0.31)) + open * b * b);
	}

	// one curved block: an arc of a ring of radius 1 in the flat plane, centred on +x
	function arcGeo(span: number, t: number, hh: number) {
		const n = 14,
			v: number[] = [],
			quad = (a: number[], b: number[], c: number[], d: number[]) =>
				v.push(...a, ...b, ...c, ...a, ...c, ...d),
			pt = (rr: number, y: number, an: number) => [Math.cos(an) * rr, y, Math.sin(an) * rr];
		for (let i = 0; i < n; i++) {
			const a0 = -span / 2 + (span * i) / n,
				a1 = -span / 2 + (span * (i + 1)) / n,
				r0 = 1 - t / 2,
				r1 = 1 + t / 2,
				y0 = -hh / 2,
				y1 = hh / 2;
			quad(pt(r1, y0, a0), pt(r1, y1, a0), pt(r1, y1, a1), pt(r1, y0, a1));
			quad(pt(r0, y0, a1), pt(r0, y1, a1), pt(r0, y1, a0), pt(r0, y0, a0));
			quad(pt(r0, y1, a0), pt(r0, y1, a1), pt(r1, y1, a1), pt(r1, y1, a0));
			quad(pt(r0, y0, a1), pt(r0, y0, a0), pt(r1, y0, a0), pt(r1, y0, a1));
			if (i === 0) quad(pt(r0, y0, a0), pt(r0, y1, a0), pt(r1, y1, a0), pt(r1, y0, a0));
			if (i === n - 1) quad(pt(r1, y0, a1), pt(r1, y1, a1), pt(r0, y1, a1), pt(r0, y0, a1));
		}
		const g = new T.BufferGeometry();
		g.setAttribute('position', new T.BufferAttribute(new Float32Array(v), 3));
		g.computeVertexNormals();
		return g;
	}

	function build() {
		if (W) disposeGroup(W.group);
		const r = rng(P.seed);
		const group = new T.Group();
		scene.add(group);
		const w: Pick<
			World,
			| 'group'
			| 'slabs'
			| 'blocks'
			| 'groups'
			| 'res'
			| 'threads'
			| 'courses'
			| 'span'
			| 'nLines'
			| 'lt'
			| 'linesFull'
			| 'lines'
		> = {
			group,
			slabs: [],
			blocks: [],
			groups: [],
			res: [],
			threads: [],
			courses: [],
			span: 0,
			nLines: 0,
			lt: 0
		};

		// --- slabs: the self ---
		ICE.set(P.slab);
		const plainMat = topFade(
			new T.MeshStandardMaterial({
				color: ICE.clone().multiplyScalar(P.slabLum * 0.3),
				roughness: P.slabRough,
				metalness: 0.02
			})
		);
		const ins = insFor(P.writing);
		let insN = 0;
		const addSlab = (
			x: number,
			z: number,
			h: number,
			wd: number,
			th: number,
			rot: number,
			inscribed: boolean
		): Slab => {
			const geo = new T.BoxGeometry(th, h, wd);
			/* marks start anywhere on the stone. a word or a page starts at the slab's corner, and grows with a slab too big for it, so it is never cut twice */
			const uv = geo.attributes.uv,
				anch = P.writing !== 'marks',
				u0 = anch ? r() * 0 : r(),
				v0 = anch ? r() * 0 : r(),
				us = !anch
					? 1
					: P.writing === 'carved'
						? clamp(Math.min(h / 72, wd / 16), 0.15, 1.8)
						: Math.max(
								1,
								wd / 44,
								h / 176
							); /* a carved word is sized to its slab: whole, once, at the foot */
			for (let i = 0; i < 8; i++)
				uv.setXY(i, u0 + (uv.getX(i) * wd) / (44 * us), v0 + (uv.getY(i) * h) / (88 * us));
			let mat = plainMat;
			if (inscribed) {
				const pick = Math.floor(r() * ins.length),
					t = ins[anch ? insN++ % ins.length : pick];
				/* words go round in turn, so neighbours differ */ mat = topFade(
					new T.MeshStandardMaterial({
						color: ICE.clone().multiplyScalar(P.slabLum),
						roughness: P.slabRough,
						metalness: 0.02,
						map: t.map,
						emissiveMap: t.emis,
						emissive: 0x000000
					})
				);
			}
			const m = new T.Mesh(
				geo,
				inscribed ? [mat, mat, plainMat, plainMat, plainMat, plainMat] : mat
			);
			m.userData.ins = inscribed ? mat : null;
			m.position.set(x, h / 2, z);
			m.rotation.y = rot;
			m.castShadow = m.receiveShadow = true;
			group.add(m);
			const s = { m, x, z, h, wd, th, rot, inscribed, act: 0 };
			w.slabs.push(s);
			return s;
		};
		for (let i = 0; i < P.slabs; i++) {
			const f = (i + 0.5) / P.slabs;
			const side = (i % 2 ? 1 : -1) * (r() < 0.12 ? -1 : 1);
			const z = 20 - Math.pow(f, 0.85) * 560 * P.spacing + (r() - 0.5) * 30 * P.irregular;
			let x = side * (P.avenue / 2 + P.thick / 2 + Math.pow(r(), 1.7) * 230 * (0.25 + P.irregular));
			const h = lerp(P.hMin, P.hMax, Math.pow(r(), 1.4) * (0.55 + 0.45 * f) + 0.0);
			const wd = P.width * (0.5 + 1.6 * r());
			let rot = (r() - 0.5) * 1.1 * P.irregular;
			if (r() < P.irregular * 0.28 && Math.abs(x) > P.avenue) rot += Math.PI / 2;
			// a slab between the opening view and the resonance steps aside: the one thing the page is about stays in sight
			if (P.clear) {
				const cx = -9,
					cz = 74,
					dx = P.offAxis - cx,
					dz = -P.dist - cz,
					L = Math.hypot(dx, dz),
					u = ((x - cx) * dx + (z - cz) * dz) / (L * L);
				if (u > 0.04 && u < 1.25) {
					const lat = ((x - cx) * dz - (z - cz) * dx) / L,
						need = wd / 2 + lerp(5, P.size * 0.75, Math.min(1, u));
					if (h > lerp(3.2, P.height - P.size * 0.75, Math.min(1, u)) && Math.abs(lat) < need)
						x += ((lat >= 0 ? 1 : -1) * (need - Math.abs(lat)) * L) / dz;
				}
			}
			addSlab(x, z, h, wd, P.thick * (0.7 + 0.9 * r()), rot, r() < P.inscribed);
		}
		const homes = w.slabs.slice();
		if (P.nearSlab) {
			const ns = addSlab(-(P.avenue / 2 + 16), 44, 420, 90, 9, 0.05, true);
			ns.near = true;
			ns.m.receiveShadow = false;
		}

		// --- resonances ---
		const mkRes = (pos: T.Vector3, size: number, tiltDeg: number, roll: number) => {
			const o = {
				pos,
				size,
				q: new T.Quaternion().setFromEuler(
					new T.Euler(T.MathUtils.degToRad(tiltDeg), 0, roll, 'ZXY')
				)
			};
			w.res.push(o);
			return w.res.length - 1;
		};
		const N = Math.max(1, Math.round(P.order)),
			wedge = (Math.PI * 2) / N,
			Y = new T.Vector3(0, 1, 0);
		const addRes = (ri: number, nOuter: number, isMain: boolean) => {
			const g0 = w.groups.length;
			const base = genBase(P.body, r, Math.ceil(nOuter / N), P.fat, wedge);
			const oph = P.body === 'ophanim',
				nG = base.iris
					? (base.groups ?? 1)
					: base.fan
						? 1
						: base.groups || (oph ? Math.max(2, Math.round(P.rings)) : 3);
			for (let g = 0; g < nG; g++) {
				const ax = new T.Vector3(r() - 0.5, 0, r() - 0.5).normalize();
				if (base.iris)
					w.groups.push({
						tilt: new T.Quaternion(),
						c: new T.Vector3(),
						speed: 0.09 + 0 * r(),
						ring: g,
						piv:
							g === 0
								? {
										iris: P.seed * 131 + ri * 17,
										shutAng: Math.asin(clamp((0.4 * P.bw) / (2 * P.rIn), 0, 1))
									}
								: mkTurns(P.seed * 131 + ri * 17 + g),
						ph: r() * 6.28,
						hand: g % 2 ? -1 : 1
					});
				else if (base.fan)
					w.groups.push({ tilt: new T.Quaternion(), c: new T.Vector3(), speed: 0.05 });
				else if (base.groups) {
					const aa = g * 0.55 + 0.3,
						rk = 0.28 + (0.78 * g) / (nG - 1);
					w.groups.push({
						tilt: new T.Quaternion().setFromAxisAngle(
							new T.Vector3(Math.cos(aa), 0, Math.sin(aa)),
							0.06 + 0.035 * g
						),
						c: new T.Vector3(),
						speed: 0.1 * Math.pow(0.28 / rk, 1.5) + 0.012
					});
				} else if (oph) {
					const aa = g * 2.1 + 0.4;
					w.groups.push({
						tilt: new T.Quaternion().setFromAxisAngle(
							new T.Vector3(Math.cos(aa), 0, Math.sin(aa)),
							g === nG - 1 ? 0 : 0.45 + 0.3 * (nG - 1 - g)
						),
						c: new T.Vector3(),
						speed: (g % 2 ? -1 : 1) * (0.035 + (0.03 * (nG - g)) / nG)
					});
				} else
					w.groups.push({
						tilt: new T.Quaternion().setFromAxisAngle(ax, 0.25 + r() * 0.8),
						c: new T.Vector3(r() - 0.5, (r() - 0.5) * 0.6, r() - 0.5).multiplyScalar(0.5),
						speed: (r() < 0.5 ? -1 : 1) * (0.02 + 0.05 * r())
					});
			}
			w.groups.push({ tilt: new T.Quaternion(), c: new T.Vector3(), speed: 0.06, core: true });
			w.groups.push({
				tilt: new T.Quaternion().setFromAxisAngle(new T.Vector3(1, 0, 0), 1.15),
				c: new T.Vector3(),
				speed: -0.04,
				core: true
			});
			// core: who wakes. ordered, never broken, the same in every resonance
			const NC = Math.max(2, Math.round(P.coreN)),
				cw = (Math.PI * 2) / NC,
				cf = P.coreFat,
				cl = P.coreLen;
			if (P.coreForm === 'coil') {
				/* one coil of blocks that closes on itself: a ring wound a whole number of times, so it has no end. each block lies along the coil and later turns on its own centre */
				w.groups[g0 + nG].tilt.setFromAxisAngle(
					new T.Vector3(1, 0, 0),
					0.6
				); /* leaned, so the eye sees round the coil and not only its outline */
				const Wn = Math.max(2, Math.round(P.coreTurns)),
					M = NC * 8,
					Rc = P.core * P.coreRing,
					rc = P.core * (0.12 + 0.32 * P.coreIn);
				const at = (t: number, v: T.Vector3) => {
					const A = t * Math.PI * 2,
						B = A * Wn,
						rr = Rc + rc * Math.cos(B);
					return v.set(Math.cos(A) * rr, rc * Math.sin(B), Math.sin(A) * rr);
				};
				const p0 = new T.Vector3(),
					p1 = new T.Vector3(),
					cen = new T.Vector3(),
					tx = new T.Vector3(),
					ny = new T.Vector3(),
					nz = new T.Vector3(),
					mm = new T.Matrix4();
				for (let j = 0; j < M; j++) {
					const t = j / M;
					at(t, p0);
					at(t + 0.2 / M, p1);
					tx.copy(p1).sub(p0).normalize();
					cen.set(Math.cos(t * Math.PI * 2) * Rc, 0, Math.sin(t * Math.PI * 2) * Rc);
					ny.copy(p0).sub(cen).normalize();
					nz.crossVectors(tx, ny).normalize();
					ny.crossVectors(nz, tx);
					mm.makeBasis(tx, ny, nz);
					const step = at((j + 1) / M, p1).distanceTo(p0);
					w.blocks.push({
						p: p0.clone(),
						q: new T.Quaternion().setFromRotationMatrix(mm),
						d: new T.Vector3(step * 0.78 * cl, P.core * 0.035 * cf, P.core * 0.11 * cf),
						g: g0 + nG,
						res: ri,
						core: true,
						coil: 1,
						cph: t * Math.PI * 4,
						s: 0
					});
				}
			} else
				for (let k = 0; k < 2; k++)
					for (let j = 0; j < NC; j++) {
						const a = j * cw + (k * cw) / 2,
							rk = P.core * (k ? 1 : P.coreIn);
						const d = k
							? new T.Vector3(P.core * 0.16 * cf, P.core * 0.5 * cl, P.core * 0.2 * cf)
							: new T.Vector3(P.core * 0.34 * cl, P.core * 0.14 * cf, P.core * 0.16 * cf);
						w.blocks.push({
							p: new T.Vector3(Math.cos(a) * rk, 0, Math.sin(a) * rk),
							q: new T.Quaternion().setFromAxisAngle(Y, -a),
							d,
							g: g0 + nG + k,
							res: ri,
							core: true,
							s: 0
						});
					}
			// outer body: one session. cast from slabs, different each time
			const first = w.blocks.length;
			if (base.span) w.span = base.span;
			for (let j = 0; j < (base.once ? 1 : N); j++)
				for (const b of base) {
					if (j > 0 && r() < P.broken * 0.55) continue;
					const J = base.once ? 0 : 1;
					const rot = new T.Quaternion().setFromAxisAngle(Y, -j * wedge);
					const p = b.p
						.clone()
						.applyQuaternion(rot)
						.add(
							new T.Vector3(r() - 0.5, r() - 0.5, r() - 0.5).multiplyScalar(P.broken * 0.36 * J)
						);
					const jq = new T.Quaternion().setFromEuler(
						new T.Euler(
							(r() - 0.5) * P.broken * J,
							(r() - 0.5) * P.broken * J,
							(r() - 0.5) * P.broken * J
						)
					);
					const q = rot.clone().multiply(b.q).multiply(jq);
					const d = b.d.clone().multiplyScalar(1 + (r() - 0.5) * P.broken * 0.8 * J);
					const sl = homes[Math.floor(r() * homes.length)];
					const sideSign = sl.x < 0 ? 1 : -1;
					const local = new T.Vector3(
						sideSign * (sl.th / 2 + 0.2),
						3 + r() * Math.max(1, sl.h - 6),
						(r() - 0.5) * Math.max(1, sl.wd - 4)
					);
					const hp = local
						.clone()
						.applyAxisAngle(Y, sl.rot)
						.add(new T.Vector3(sl.x, 0, sl.z));
					w.blocks.push({
						p,
						q,
						d,
						g: g0 + b.g,
						res: ri,
						core: false,
						s: r(),
						slab: sl,
						hp,
						hq: sl.m.quaternion.clone(),
						main: isMain,
						arc: !!b.arc,
						tone: b.tone || 1,
						piv: !!b.piv
					});
					if (w.blocks.length >= MAXB) return;
				}
			if (isMain) {
				const idx = [];
				for (let i = first; i < w.blocks.length; i++) idx.push(i);
				for (let i = idx.length - 1; i > 0; i--) {
					const j = Math.floor(r() * (i + 1));
					[idx[i], idx[j]] = [idx[j], idx[i]];
				}
				w.threads = idx.slice(0, Math.round(P.threads));
			}
		};
		addRes(
			mkRes(new T.Vector3(P.offAxis, P.height, -P.dist), P.size, P.tilt, 0.21),
			P.blocks,
			true
		);
		const minorAt = [
			[-130, 70, -290, 0.28],
			[170, 150, -520, 0.34],
			[-70, 170, -470, 0.22],
			[230, 60, -240, 0.2]
		];
		for (let m = 0; m < Math.min(P.minor, minorAt.length); m++) {
			const a = minorAt[m];
			addRes(
				mkRes(
					new T.Vector3(a[0], a[1], a[2]),
					P.size * a[3],
					P.tilt + 25 * (m % 2 ? 1 : -1),
					-0.3 + 0.25 * m
				),
				18,
				false
			);
		}

		const NEARU = { value: P.size };
		const bmat = new T.MeshStandardMaterial({
			color: 0x8c8c8c,
			roughness: 0.62,
			metalness: 0.05,
			emissive: 0xffffff,
			emissiveIntensity: 0,
			fog: false
		});
		// WebGL1 needs these asked for: derivatives and an explicit mip level for the up-close smear
		// (three reads `extensions` from any material, but types it on ShaderMaterial only)
		(bmat as unknown as { extensions: Record<string, boolean> }).extensions = {
			derivatives: true,
			shaderTextureLOD: true
		};
		// the resonance carries its own light: its glow is shaped by a key direction, so the blocks read as solids
		bmat.onBeforeCompile = (sh) => {
			sh.uniforms.uKey = KEY;
			sh.uniforms.uFan = FAN;
			sh.uniforms.uObs = OBS;
			sh.uniforms.uMirror = MIRROR;
			sh.uniforms.uDash = DASH;
			sh.uniforms.uCube = CUBE;
			sh.uniforms.uReal = REAL;
			sh.uniforms.uPolish = POLISH;
			sh.uniforms.uCubeN = CUBEN;
			sh.uniforms.uSmear = SMEAR;
			sh.uniforms.uCore = CORET;
			NEARU.value = P.size;
			sh.uniforms.uNear = NEARU;
			sh.vertexShader = sh.vertexShader
				.replace(
					'#include <common>',
					`#include <common>
attribute vec3 aAx;
attribute float aTint;
varying float vTint;
varying vec3 vAx;
varying vec3 vLoc;
varying vec3 vLocN;
varying vec3 vScl;
`
				)
				.replace(
					'#include <begin_vertex>',
					`#include <begin_vertex>
vLoc = position;
vLocN = normal;
vAx = aAx;
vTint = aTint;
#ifdef USE_INSTANCING
vScl = vec3(length(instanceMatrix[0].xyz), length(instanceMatrix[1].xyz), length(instanceMatrix[2].xyz));
#else
vScl = vec3(1.0);
#endif
`
				);
			sh.fragmentShader = sh.fragmentShader
				.replace(
					'#include <common>',
					`#include <common>
uniform vec3 uKey;
uniform float uFan;
uniform float uObs;
uniform float uMirror;
uniform float uNear;
uniform vec3 uDash;
uniform vec4 uCore;
uniform samplerCube uCube;
uniform float uReal;
uniform float uPolish;
uniform float uCubeN;
uniform float uSmear;
varying float vTint;
varying vec3 vAx;
varying vec3 vLoc;
varying vec3 vLocN;
varying vec3 vScl;
float fanH(vec2 p) {
  return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453);
}
float fanN(vec2 p) {
  vec2 i = floor(p), f = fract(p);
  f = f * f * (3.0 - 2.0 * f);
  return mix(mix(fanH(i), fanH(i + vec2(1.0, 0.0)), f.x), mix(fanH(i + vec2(0.0, 1.0)), fanH(i + vec2(1.0, 1.0)), f.x), f.y);
}
vec3 obsEnv(vec3 d) {
  float az = atan(d.x, -d.z);
  float slit = exp(-pow(az / 0.035, 2.0)) * smoothstep(-0.25, 0.05, d.y) * (1.0 - smoothstep(0.55, 0.95, d.y));
  float halo = exp(-pow(az / 0.5, 2.0)) * exp(-pow(d.y / 0.5, 2.0)) * step(0.0, -d.z);
  float floorG = smoothstep(0.0, -0.7, d.y) * (0.05 + 0.3 * exp(-pow(az / 0.6, 2.0)) * step(0.0, -d.z));
  float side = smoothstep(0.25, 0.8, abs(d.x)) * (1.0 - smoothstep(0.5, 0.9, abs(d.y)));
  vec2 para = floor(vec2(az * 5.0, d.y * 4.0));
  vec2 cell = vec2(az * 46.0, d.y * 70.0) / uDash.y;
  float de = uDash.z * 0.2 + 0.001;
  vec2 cf = fract(cell);
  float dash = step(0.5, fanH(floor(cell) + 17.0)) * smoothstep(0.0, de, cf.y) * (1.0 - smoothstep(0.42 - de, 0.42, cf.y)) * smoothstep(0.08, 0.08 + de, cf.x) * (1.0 - smoothstep(1.0 - de, 1.0, cf.x));
  float gold = side * step(0.45, fanH(para)) * dash;
  return vec3(0.95, 0.97, 1.0) * (slit * 7.0 + halo * 0.75 + floorG) + vec3(0.77, 0.67, 0.49) * gold * 1.1 * uDash.x + vec3(0.012);
}
`
				)
				.replace(
					'#include <emissivemap_fragment>',
					`#include <emissivemap_fragment>
{
  float k = max(dot(normal, uKey), 0.0);
  float rim = pow(1.0 - max(dot(normal, vec3(0.0, 0.0, 1.0)), 0.0), 3.0);
  totalEmissiveRadiance *= 0.05 + 1.6 * k * k + 0.3 * rim;
  #ifdef USE_COLOR
  totalEmissiveRadiance *= vColor.rgb;
  #endif
  float edgeG = 0.0;
  if (uFan > 0.0) {
    /* a plate of the fan: cast stone lit from the axis. bright on the inner edge, falling off across the plate, dark where the next plate lies over it */
    vec3 flat0 = totalEmissiveRadiance;
    vec3 ax = dot(vAx, vAx) > 0.25 ? normalize(vAx) : vec3(-1.0, 0.0, 0.0);
    float inner = smoothstep(-0.5, 0.5, dot(vLoc * vScl, ax) / max(dot(abs(ax), vScl), 0.0001));
    float face = abs(vLocN.y);
    float towards = dot(vLocN, ax);
    float edgeIn = clamp(towards, 0.0, 1.0), edgeOut = clamp(-towards, 0.0, 1.0);
    float along = 0.5 + 0.5 * cos(vLoc.z * 3.14159);
    float lit = face * (0.03 + 0.8 * pow(inner, 3.0)) * (0.3 + 0.7 * along) + edgeIn * 1.9 + edgeOut * 0.03 + (1.0 - face) * (1.0 - edgeIn) * (1.0 - edgeOut) * 0.25;
    vec3 wl = vLoc * vScl * 0.3024;
    /* grain in world units, so a block of any shape takes it unstretched;
    the plane follows the face */ vec2 sp = abs(vLocN.y) > 0.5 ? wl.zx : (abs(vLocN.x) > 0.5 ? wl.zy : wl.xy);
    float grainS = fanN(sp * 9.0) * 0.5 + fanN(sp * 2.3) * 0.5;
    float board = smoothstep(0.0, 0.03, abs(fract(vLoc.z * 4.0 + 0.3) - 0.5) - 0.47);
    vec2 pc = floor(sp * 11.0), pf = fract(sp * 11.0) - 0.5;
    float ph = fanH(pc);
    vec2 pj = vec2(fanH(pc + 3.7), fanH(pc + 9.1)) * 0.5 - 0.25;
    float pit = step(0.93, ph) * (1.0 - smoothstep(0.07, 0.07 + 0.2 * fanH(pc + 5.3), length(pf - pj)));
    /* seen from near: the stone gains finer grain as the eye comes close, and every cut edge catches a thin line of light, so a block reads as cut stone and not as a flat box */
    float dC = length(vViewPosition);
    float nearK = 1.0 - smoothstep(uNear * 0.5, uNear * 2.2, dC);
    float fine = fanN(sp * 37.0) * 0.45 + fanN(sp * 131.0) * 0.35 + fanN(sp * 410.0) * 0.2;
    float stain = fanN(sp * 0.9 + 4.0);
    vec3 eq = (0.5 - abs(vLoc)) * vScl;
    float edgeD = abs(vLocN.y) > 0.5 ? min(eq.x, eq.z) : (abs(vLocN.x) > 0.5 ? min(eq.y, eq.z) : min(eq.x, eq.y));
    float isBox = step(max(abs(vLoc.x), max(abs(vLoc.y), abs(vLoc.z))), 0.5005);
    float faceH = 0.5 * (abs(vLocN.y) > 0.5 ? min(vScl.x, vScl.z) : (abs(vLocN.x) > 0.5 ? min(vScl.y, vScl.z) : min(vScl.x, vScl.y)));
    /* obsidian takes a hairline, and no line may eat a thin face */ float ew = min(max(dC * mix(0.0035, 0.0011, uObs), 0.0005), faceH * 0.1);
    float edgeL = isBox * (1.0 - smoothstep(ew * 0.4, ew * 1.6, edgeD));
    float edgeAO = isBox * (1.0 - smoothstep(0.0, uNear * 0.05, edgeD));
    float stone = (0.9 + 0.14 * grainS) * (1.0 - 0.16 * board) * (1.0 - 0.22 * pit) * mix(1.0, (0.8 + 0.4 * fine) * (0.86 + 0.28 * stain), nearK) * (1.0 - 0.14 * edgeAO * nearK) * (1.0 + 0.55 * edgeL);
    stone = mix(stone, 1.0, uObs);
    edgeG = edgeL;
    #ifdef USE_COLOR
    vec3 tint = vColor.rgb;
    #else
    vec3 tint = vec3(1.0);
    #endif
    vec3 st = (tint * 0.16 + mix(tint, vec3(1.0, 0.96, 0.9), 0.6) * lit) * stone * emissive;
    totalEmissiveRadiance = mix(flat0, st, uFan);
  }
  /* obsidian: black glass. almost no light of its own, a glint on every cut edge, the rest is what it reflects */
  totalEmissiveRadiance = totalEmissiveRadiance * mix(1.0, 0.02, uObs) + uObs * edgeG * vec3(0.1, 0.11, 0.12);
  if (uObs > 0.0) {
    vec3 vV = normalize(vViewPosition);
    vec3 rW = normalize((vec4(reflect(-vV, normal), 0.0) * viewMatrix).xyz);
    float fr = 0.11 + 0.89 * pow(1.0 - max(dot(normal, vV), 0.0), 4.0);
    /* the faces are polished, the sawn sides are not: a thin side keeps a third of the mirror, so a slab reads as one black sheet and not as a grey frame */ float dn = abs(vLocN.y) > 0.5 ? vScl.y : (abs(vLocN.x) > 0.5 ? vScl.x : vScl.z);
    float sawn = step(1.15 * min(vScl.x, min(vScl.y, vScl.z)), dn);
    float ct = vTint * uCore.a;
    vec3 envC = obsEnv(rW);
    if (uReal > 0.0) {
#if __VERSION__ >= 300 || defined(GL_EXT_shader_texture_lod)
      /* the cube is drawn without antialiasing, so a thin thread in it is a staircase of texels. Far away a plate is a few pixels and the steps vanish; up close the plate magnifies them.
         A mip bias cannot help there (a magnified sample is clamped to level 0 whatever the bias), so the level is chosen here: the usual one, and a floor that rises with the plate's size on screen. */
      float texA = 1.5708 / uCubeN;
      float pixA = max(max(length(dFdx(rW)), length(dFdy(rW))), 1e-6);
      float mag = texA / pixA;
      /* the face's long side in pixels: the axis along the normal does not change across a face, so it is masked out */
      vec3 fwL = fwidth(vLoc) + abs(vLocN) * 1e3;
      float platePx = 1.0 / max(min(fwL.x, min(fwL.y, fwL.z)), 1e-4);
      float near = smoothstep(40.0, 220.0, platePx) * uSmear;
      float lod = max(-log2(mag) + 2.0 * uPolish, near * (2.0 + log2(max(mag, 1.0))));
      /* a coarse level magnified shows its texels as blocks, and a smeared edge as a staircase of them: past level one the lookup is a tent of eight taps a texel of that level apart, so the blocks melt into a gradient */
      if (lod > 1.0) {
        vec3 t1 = normalize(cross(rW, abs(rW.y) < 0.99 ? vec3(0.0, 1.0, 0.0) : vec3(1.0, 0.0, 0.0)));
        vec3 t2 = cross(rW, t1);
        float tA = texA * exp2(lod) * smoothstep(1.0, 2.0, lod);
        vec3 acc = textureCubeLodEXT(uCube, rW, lod).rgb * 2.0;
        for (int i = 0; i < 8; i++) {
          float a = float(i) * 0.7854 + 0.3927;
          float r = (i - (i / 2) * 2 == 0) ? 1.0 : 0.55;
          acc += textureCubeLodEXT(uCube, normalize(rW + tA * r * (cos(a) * t1 + sin(a) * t2)), lod).rgb;
        }
        envC += acc * 0.1 * uReal;
      } else {
        envC += textureCubeLodEXT(uCube, rW, lod).rgb * uReal;
      }
#else
      envC += textureCube(uCube, rW, 2.0 * uPolish).rgb * uReal;
#endif
    }
    /* the real neighbours, as the centre of the wheel sees them one frame ago */ totalEmissiveRadiance += envC * fr * uMirror * uObs * mix(1.0, 0.3, sawn) * mix(vec3(1.0), uCore.rgb * 1.8, ct) + uCore.rgb * 0.045 * ct * uObs;
  }
}
`
				);
		};

		const bg = boxGeo.clone(),
			axA = new T.InstancedBufferAttribute(new Float32Array(w.blocks.length * 3), 3);
		for (let i = 0; i < w.blocks.length; i++) axA.setXYZ(i, -1, 0, 0);
		axA.setUsage(T.DynamicDrawUsage);
		bg.setAttribute('aAx', axA);

		{
			const tA = new T.InstancedBufferAttribute(new Float32Array(w.blocks.length), 1);
			for (let i = 0; i < w.blocks.length; i++) tA.setX(i, w.blocks[i].core ? 1 : 0);
			bg.setAttribute('aTint', tA);
		}
		const im = new T.InstancedMesh(bg, bmat, w.blocks.length);

		im.castShadow = true;
		im.receiveShadow = true;
		im.frustumCulled = false;
		im.instanceMatrix.setUsage(T.DynamicDrawUsage);
		for (let i = 0; i < w.blocks.length; i++)
			im.setColorAt(i, w.blocks[i].core ? _c.copy(PALE).multiplyScalar(P.coreGlow) : PALE);
		group.add(im);

		// curved pieces of the wheels share the material and take the same per-piece colour
		const am = new T.InstancedMesh(
			P.body === 'orbits'
				? arcGeo(w.span * 1.002, 0.03 + P.fat * 0.06, 0.04 + P.fat * 0.1)
				: arcGeo(w.span || 0.4, 0.1 + P.fat * 0.14, 0.1 + P.fat * 0.16),
			bmat,
			w.blocks.length
		);
		am.castShadow = true;
		am.receiveShadow = true;
		am.frustumCulled = false;
		am.instanceMatrix.setUsage(T.DynamicDrawUsage);
		_m.makeScale(0, 0, 0);
		for (let i = 0; i < w.blocks.length; i++) {
			am.setColorAt(i, PALE);
			am.setMatrixAt(i, _m);
			im.setMatrixAt(i, _m);
		}
		group.add(am);

		// gaps left on slabs when real pieces leave
		const gm = new T.InstancedMesh(
			boxGeo,
			new T.MeshBasicMaterial({ color: 0x020202 }),
			w.blocks.length
		);

		gm.frustumCulled = false;
		group.add(gm);

		// --- threads: attention, right now ---
		const J = P.threadTo === 'sky' ? Math.max(1, Math.round(P.comb)) : 1;
		const tg = new T.BufferGeometry(),
			nv = Math.max(1, w.threads.length) * J * SEG * 2;
		tg.setAttribute('position', new T.BufferAttribute(new Float32Array(nv * 3), 3));
		tg.setAttribute('color', new T.BufferAttribute(new Float32Array(nv * 3), 3));
		const tl = new T.LineSegments(
			tg,
			new T.LineBasicMaterial({
				vertexColors: true,
				blending: T.AdditiveBlending,
				transparent: true,
				depthWrite: false,
				fog: false
			})
		);

		tl.frustumCulled = false;
		group.add(tl);

		// --- courses: what a write leaves on a slab ---
		const seen = new Set();
		for (const bi of w.threads) {
			const sl = w.blocks[bi].slab;
			if (!sl || seen.has(sl) || seen.size >= 5) continue;
			seen.add(sl);
			const m = new T.Mesh(
				boxGeo,
				new T.MeshStandardMaterial({
					color: 0x2a2e2d,
					roughness: 0.8,
					emissive: GOLD.clone(),
					emissiveIntensity: 0
				})
			);

			m.castShadow = true;
			m.rotation.y = sl.rot;
			group.add(m);
			w.courses.push({ m, sl });
		}

		// --- the ground: flat, or basalt hexagons ---
		const basalt = P.floor === 'basalt',
			FY = basalt ? 0.5 : 0;

		if (basalt) {
			const sz = P.tile,
				dx = Math.sqrt(3) * sz,
				dz = 1.5 * sz,
				cells = [];
			for (let j = Math.floor(-660 / dz); j * dz < 150; j++)
				for (let i = Math.floor(-430 / dx); i * dx < 430; i++)
					cells.push([dx * (i + 0.5 * (j & 1)), dz * j]);
			const hm = new T.InstancedMesh(
				new T.CylinderGeometry(1, 1, 1, 6),
				new T.MeshStandardMaterial({
					color: 0xffffff,
					roughness: 1 - P.gloss,
					metalness: 0.1 + 0.4 * P.gloss
				}),
				cells.length
			);

			hm.receiveShadow = true;
			hm.frustumCulled = false;
			hm.castShadow = true;
			cells.forEach((c, i) => {
				const n = r(),
					low = Math.sin(c[0] * 0.013 + 1.7 + P.seed) * Math.sin(c[1] * 0.017 + 0.6),
					side = smooth((Math.abs(c[0]) - 50) / 220);
				const rise = Math.max(0, low - 0.15) * 14 * side,
					sunk = n < 0.06,
					h = sunk ? 0.12 : FY + rise + (rise > 0.05 ? Math.floor(n * 4) * 0.6 : 0),
					k = sz * (rise > 0.05 ? 0.99 : 0.9 + 0.085 * r()),
					v = 0.05 + 0.05 * r();
				_m.compose(_p.set(c[0], h / 2, c[1]), _q.identity(), _s.set(k, h, k));
				hm.setMatrixAt(i, _m);
				hm.setColorAt(i, _c.setRGB(v, v * 1.04, v * 1.03));
			});
			group.add(hm);
		}
		// --- the world on the floor ---
		const R0 = w.res[0].pos;
		if (P.world === 'lines' || P.world === 'arcs' || P.world === 'both') {
			const pts: number[][] = [];
			const walk = (x: number, z: number, dir: number, n: number, depth: number) => {
				for (let i = 0; i < n; i++) {
					const len = (12 + r() * 70) * P.lineScale;
					const nx = x + (dir === 0 ? len : dir === 1 ? -len : 0),
						nz = z + (dir === 2 ? len : dir === 3 ? -len : 0);
					pts.push([x, z, nx, nz, Math.hypot(nx - R0.x, nz - R0.z)]);
					x = nx;
					z = nz;
					if (depth > 0 && r() < 0.45)
						walk(x, z, Math.floor(r() * 4), 2 + Math.floor(r() * 4), depth - 1);
					dir = r() < 0.6 ? (dir < 2 ? 2 + Math.floor(r() * 2) : Math.floor(r() * 2)) : dir;
				}
			};
			if (P.world === 'arcs') {
				// broken circles on the floor under the body, with a few spokes: the orbits, laid flat
				const seg = (x: number, z: number, nx: number, nz: number) =>
					pts.push([x, z, nx, nz, Math.hypot((x + nx) / 2 - R0.x, (z + nz) / 2 - R0.z)]);
				for (let rad = 26; rad < 520; rad += (14 + 30 * r()) * P.lineScale) {
					let a = r() * 6.28;
					const end = a + 6.28;
					while (a < end) {
						const span = 0.25 + 1.6 * r(),
							st = Math.max(0.03, 5 / rad),
							n = Math.ceil(span / st);
						for (let i = 0; i < n; i++)
							seg(
								R0.x + Math.cos(a + i * st) * rad,
								R0.z + Math.sin(a + i * st) * rad,
								R0.x + Math.cos(a + (i + 1) * st) * rad,
								R0.z + Math.sin(a + (i + 1) * st) * rad
							);
						a += n * st + 0.08 + 0.7 * r() * r();
						if (r() < 0.3) {
							const a2 = a - 0.04,
								r2 = rad + (20 + 90 * r()) * P.lineScale;
							seg(
								R0.x + Math.cos(a2) * rad,
								R0.z + Math.sin(a2) * rad,
								R0.x + Math.cos(a2) * r2,
								R0.z + Math.sin(a2) * r2
							);
						}
					}
				}
			} else if (basalt) {
				// the lines run in the seams between the stones
				const sz = P.tile,
					dx = Math.sqrt(3) * sz,
					dz = 1.5 * sz,
					D = (h: number) => [Math.sin((h * Math.PI) / 3) * sz, Math.cos((h * Math.PI) / 3) * sz];
				const seam = (x: number, z: number, h: number, n: number, depth: number) => {
					for (let i = 0; i < n; i++) {
						const d = D(h),
							nx = x + d[0],
							nz = z + d[1];
						pts.push([x, z, nx, nz, Math.hypot(nx - R0.x, nz - R0.z)]);
						x = nx;
						z = nz;
						if (depth > 0 && r() < 0.16)
							seam(x, z, h + (r() < 0.5 ? 1 : -1), 4 + Math.floor(r() * 14), depth - 1);
						h += r() < 0.5 ? 1 : -1;
					}
				};
				for (let k = 0; k < 9; k++) {
					const j = Math.round((R0.z + (r() - 0.5) * 60) / dz),
						i = Math.round((R0.x + (r() - 0.5) * 60) / dx);
					seam(dx * (i + 0.5 * (j & 1)), dz * j + sz, 0, 18 + Math.floor(r() * 30), 3);
				}
			} else if (P.world === 'lines') {
				// fine even rules that start under the body and run toward the viewer, past the camera. the nearer the axis, the earlier a rule starts, so the field opens as a wedge
				const seg = (x: number, z: number, nx: number, nz: number) =>
					pts.push([x, z, nx, nz, Math.hypot(x - R0.x, z - R0.z)]);
				const sp = 2.4 * P.lineScale,
					half = Math.max(1, Math.round(30 * P.worldAmount));
				w.linesFull = 1;
				for (let k = -half; k <= half; k++) {
					const x = R0.x + k * sp;
					let z = R0.z - 30 + Math.abs(k) * sp * 0.9;
					while (z < 260) {
						const nz = Math.min(260, z + 26);
						seg(x, z, x, nz);
						z = nz;
					}
				}
			} else
				for (let k = 0; k < 7; k++)
					walk(R0.x + (r() - 0.5) * 20, R0.z + (r() - 0.5) * 20, Math.floor(r() * 4), 6, 3);
			pts.sort((a, b) => a[4] - b[4]);
			// each line is a flat strip with a width in the world, so it still reads from far away; a one pixel line does not
			/* the strip is widened in the vertex shader to at least a pixel and dimmed by the same share, so a fine rule far away fades instead of breaking into steps */
			const arr = new Float32Array(pts.length * 18),
				sd = new Float32Array(pts.length * 18),
				uu = new Float32Array(pts.length * 6),
				y = FY + 0.06,
				hw = P.lineW / 2;
			pts.forEach((p, i) => {
				const L = Math.hypot(p[2] - p[0], p[3] - p[1]) || 1,
					ux = (p[2] - p[0]) / L,
					uz = (p[3] - p[1]) / L,
					x0 = p[0] - ux * hw,
					z0 = p[1] - uz * hw,
					x1 = p[2] + ux * hw,
					z1 = p[3] + uz * hw,
					ox = -uz,
					oz = ux;
				arr.set([x0, y, z0, x0, y, z0, x1, y, z1, x0, y, z0, x1, y, z1, x1, y, z1], i * 18);
				sd.set([ox, 0, oz, -ox, 0, -oz, -ox, 0, -oz, ox, 0, oz, -ox, 0, -oz, ox, 0, oz], i * 18);
				uu.set([1, -1, -1, 1, -1, 1], i * 6);
			});
			const lg = new T.BufferGeometry();
			lg.setAttribute('position', new T.BufferAttribute(arr, 3));
			lg.setAttribute('aSide', new T.BufferAttribute(sd, 3));
			lg.setAttribute('aU', new T.BufferAttribute(uu, 1));
			const ll = new T.Mesh(
				lg,
				new T.ShaderMaterial({
					uniforms: {
						uHW: { value: hw },
						uPx: { value: 0.001 },
						uMax: { value: 1 + 2 * P.lineW },
						uCol: { value: new T.Color(0xa9d3e6) },
						uOp: { value: 0.8 }
					},
					transparent: true,
					side: T.DoubleSide,
					depthWrite: false,
					fog: false,
					vertexShader:
						'attribute vec3 aSide; attribute float aU; uniform float uHW; uniform float uPx; uniform float uMax; varying float vU; varying float vK;\nvoid main() { vec4 mv = modelViewMatrix * vec4(position, 1.0); float q = max(-mv.z, 0.5) * uPx; float h = clamp(uHW, q, q * uMax); vK = min(1.0, uHW / h); vU = aU; gl_Position = projectionMatrix * modelViewMatrix * vec4(position + aSide * h, 1.0); }',
					fragmentShader:
						'uniform vec3 uCol; uniform float uOp; varying float vU; varying float vK;\nvoid main() { float a = clamp((1.0 - abs(vU)) / max(fwidth(vU), 0.0001) + 0.5, 0.0, 1.0); gl_FragColor = vec4(uCol, uOp * a * vK); }'
				})
			);
			ll.material.extensions.derivatives = true;

			ll.frustumCulled = false;
			group.add(ll);
			w.lines = ll;
			w.nLines = pts.length;
		}
		if (P.world === 'structures' || P.world === 'both') {
			const n = Math.round(60 * P.worldAmount) + 4;
			for (let i = 0; i < n; i++) {
				const s = r() < 0.5 ? -1 : 1,
					x = s * (30 + r() * 900),
					z = AP_Z + 60 - r() * 260,
					h = 3 + r() * r() * 34,
					m = new T.Mesh(boxGeo, plainMat);
				m.scale.set(30 + r() * 170, h, 20 + r() * 80);
				m.position.set(x, h / 2, z);
				m.castShadow = m.receiveShadow = true;
				group.add(m);
			}
		}
		W = {
			...w,
			bmat,
			ax: axA,
			im,
			am,
			gm,
			J,
			tl,
			FY,
			lastT: lastTime
		};
		resetReflection();
		apply();
	}

	// ---------- per-frame ----------
	const _p = new T.Vector3(),
		_q = new T.Quaternion(),
		_s = new T.Vector3(),
		_m = new T.Matrix4(),
		_c = new T.Color(),
		_gq = new T.Quaternion(),
		_v = new T.Vector3(),
		_mid = new T.Vector3(),
		_k0 = new T.Vector3(),
		_tq = new T.Quaternion(),
		_ta = new T.Vector3();
	const YAX = new T.Vector3(0, 1, 0),
		XAX = new T.Vector3(1, 0, 0),
		_h2 = new T.Vector3();
	const FAN = { value: 0 };
	const OBS = { value: 0 };
	const MIRROR = { value: 2.6 };
	const DASH = { value: new T.Vector3(0.5, 1, 0.6) };
	const CUBE = { value: null as T.CubeTexture | null };
	const REAL = { value: 0 };
	const POLISH = { value: P.polish };
	const CUBEN = { value: 1024 };
	const SMEAR = { value: P.smear };
	const CORET = { value: new T.Vector4(0.77, 0.67, 0.49, 0.6) };
	const KEY = { value: new T.Vector3(0, 0, 1) },
		KEYW = new T.Vector3(-0.55, -0.5, 0.67).normalize();
	/* the stones' stage, on its own clock: scroll picks the goal, never the frame (P27).
	   built is (drop, 0) or (lay, 1); shed is (drop, 1) or (lay, 0). Going down, built to shed
	   is the drop and shed to built is the laying; going up plays the same edge in reverse.
	   A new goal mid-way turns the running motion round (P28). */
	const DROP_S = 1.1,
		LAY_S = 2.5,
		DEAL = 0.16; // one stone's share of the laying
	const STAGE = { kind: 'lay' as 'drop' | 'lay', p: 1, goal: 1 };
	let dealt: { w: World; at: Float32Array } | undefined;
	function stage(goal: 'built' | 'shed', forward = true, snap = false) {
		const S = STAGE,
			still = S.p === S.goal && (S.p === 0 || S.p === 1);
		if (still) {
			const built = S.kind === 'drop' ? S.p === 0 : S.p === 1;
			if (built === (goal === 'built')) return;
			if (goal === 'shed') {
				S.kind = forward ? 'drop' : 'lay';
				S.p = forward ? 0 : 1;
			} else {
				S.kind = forward ? 'lay' : 'drop';
				S.p = forward ? 0 : 1;
			}
		}
		S.goal = (goal === 'built') === (S.kind === 'lay') ? 1 : 0;
		if (snap) S.p = S.goal;
	}
	function stageAt(kind: 'drop' | 'lay', p: number) {
		STAGE.kind = kind;
		STAGE.p = STAGE.goal = clamp(p, 0, 1);
	}
	function stageStep(dt: number) {
		const S = STAGE,
			k = dt / (S.kind === 'drop' ? DROP_S : LAY_S);
		S.p = S.p < S.goal ? Math.min(S.goal, S.p + k) : Math.max(S.goal, S.p - k);
	}
	// each stone's turn in the laying: orbit by orbit from the centre out, round each orbit in order
	function dealOrder(w: World) {
		if (dealt?.w === w) return dealt.at;
		const ring = new Map<number, number[]>();
		const rad = new Map<number, number>();
		w.blocks.forEach((b, i) => {
			if (b.core || !b.hp) return;
			const key = w.groups[b.g].ring ?? b.g;
			(ring.get(key) ?? ring.set(key, []).get(key)!).push(i);
			rad.set(key, (rad.get(key) ?? 0) + Math.hypot(b.p.x, b.p.z));
		});
		const rings = [...ring.keys()].sort(
			(a, b) => rad.get(a)! / ring.get(a)!.length - rad.get(b)! / ring.get(b)!.length
		);
		const at = new Float32Array(w.blocks.length);
		const order = rings.flatMap((k) =>
			ring.get(k)!.sort((a, b) => {
				const A = w.blocks[a].p,
					B = w.blocks[b].p;
				return Math.atan2(A.z, A.x) - Math.atan2(B.z, B.x);
			})
		);
		order.forEach((i, n) => (at[i] = order.length > 1 ? n / (order.length - 1) : 0));
		dealt = { w, at };
		return at;
	}
	function frame(time: number) {
		const w = W;
		if (!w) return;
		const u = P.session;
		const casts = P.pieces === 'casts';
		const lay = STAGE.kind === 'lay' && STAGE.p < 1,
			drop = STAGE.kind === 'drop' && STAGE.p > 0 ? STAGE.p : 0,
			deal = dealOrder(w);
		for (const s of w.slabs) s.act = 0;
		// each group keeps its own angle and adds to it, so a speed slider changes the pace and never the place. each orbit of the iris has its own signed drift
		const dT = time - (w.lastT || 0);
		w.lastT = time;
		/* every motion has its own clock, so one can run alone (solo) and a speed slider never moves the place. ex is how loose the stones are: 0 calm, 1 loose */
		const sol = P.solo,
			on = (n: string) => (sol === 'all' || sol === n ? 1 : 0),
			ex = sol === 'turn' ? 1 : EX;
		const gq = w.groups.map((g) => {
			g.ang =
				(g.ang || 0) +
				dT *
					g.speed *
					P.spin *
					(g.piv
						? P.orbit * ([P.o1, P.o2, P.o3, P.o4, P.o5, P.o6][g.ring ?? 0] || 0) * on('drift')
						: on('all'));
			const q = new T.Quaternion().setFromAxisAngle(YAX, g.ang).premultiply(g.tilt);
			/* an orbit of the iris has its own plane: tilted away from the others about a line that swings round. the central ring stays flat, so it can shut */
			if (g.piv && g.ring && g.ph !== undefined && g.hand !== undefined) {
				g.pa =
					(g.pa === undefined ? g.ph : g.pa) +
					dT * 0.12 * P.spin * P.precess * g.hand * on('planes');
				q.premultiply(
					_tq.setFromAxisAngle(
						_ta.set(Math.cos(g.pa), 0, Math.sin(g.pa)),
						((P.apart * Math.PI) / 180) * (0.65 + 0.35 * (g.ring % 2)) * g.hand
					)
				);
			}
			return q;
		});
		const pv = w.groups.map((g) => {
			if (!g.piv) return 0;
			if ('iris' in g.piv) {
				g.tt = (g.tt || 0) + dT * P.spin * P.turn * on('centre');
				return irisAt(g.piv.iris, g.tt, P.shut, g.piv.shutAng);
			}
			/* calm: a ring finishes the move it is in, rests, and its stones come home to lie along the orbit. stirred: it goes on with its seeded rests and moves, at the pace of the stir */
			if (on('turn')) {
				g.tt = (g.tt || 0) + dT * P.spin * P.turn * (g.mov ? Math.max(ex, 0.7) : ex);
				const tg = ex > 0.04 ? 0 : 1;
				g.home =
					g.home === undefined
						? tg
						: g.home + (tg - g.home) * (g.mov && tg ? 0 : 1 - Math.exp(-dT * 1.6));
			}
			const a = turnAt(g.piv, g.tt || 0),
				sg = g.piv.segs[g.piv.i],
				lt = (g.tt || 0) - sg.t0 - sg.hold;
			g.mov = lt > 0 && lt < sg.dur;
			return a - (g.home || 0) * (a - Math.PI * Math.round(a / Math.PI));
		});
		w.lt = (w.lt || 0) + dT * P.spin * P.leanPace * on('lean');
		/* the lean swings between (1 - leanSwing) and 1 of `lean`. leanWave 0: a whole orbit leans together, as before. above 0 a wave runs round the orbit, so each stone is at its own point of the swing; every orbit has its own number of waves, its own direction and its own pace */
		if (!w.leanSet) {
			w.leanSet = 1;
			let r = 0;
			for (const g of w.groups)
				if (g.piv) {
					g.ln = 0;
					g.lw = (1 + (r % 3)) * (r % 2 ? -1 : 1);
					g.lr = [1, 1.37, 0.74, 1.19, 0.61, 1.53][r % 6];
					r++;
				}
			for (const b of w.blocks) {
				if (!b.piv) continue;
				const orbit = w.groups[b.g];
				b.li = orbit.ln ?? 0;
				orbit.ln = b.li + 1;
			}
		}
		const lnOf = (b: Block, g: Orbit) =>
			(((g.hand ?? 1) * P.lean * Math.PI) / 180) *
			(1 -
				P.leanSwing *
					(0.5 -
						0.5 *
							Math.sin(
								w.lt * 0.35 * (P.leanWave > 0 ? (g.lr ?? 1) : 1) +
									(g.ph ?? 0) +
									(P.leanWave * 2 * Math.PI * (g.lw ?? 0) * (b.li ?? 0)) / (g.ln || 1)
							)));
		w.cs = (w.cs || 0) + dT * P.coreSpin;
		const tpos = new Map<number, T.Vector3>();
		for (let i = 0; i < w.blocks.length; i++) {
			const b = w.blocks[i],
				R = w.res[b.res],
				g = w.groups[b.g];
			_p.copy(b.p).applyQuaternion(gq[b.g]);
			if (!g.core) _p.addScaledVector(g.c, P.broken);
			_p.multiplyScalar(R.size).applyQuaternion(R.q).add(R.pos);
			if (b.core) _p.y += P.coreUp * R.size;
			_q.copy(R.q).multiply(gq[b.g]).multiply(b.q);
			if (b.coil) _q.multiply(_gq.setFromAxisAngle(XAX, w.cs + (b.cph ?? 0)));
			if (b.piv) {
				const a = pv[b.g];
				_q.multiply(_gq.setFromAxisAngle(XAX, lnOf(b, g))).multiply(_gq.setFromAxisAngle(YAX, a));
				w.ax.setXYZ(i, -Math.cos(a), 0, -Math.sin(a));
			}
			_s.copy(b.d).multiplyScalar(R.size);
			let t = 1;
			if (!b.core && b.hp && b.hq && b.slab) {
				const up = smooth((u - 0.1 - b.s * 0.22) / 0.08),
					down = smooth((u - 0.78 - b.s * 0.13) / 0.06);
				t = up * (1 - down);
				if (lay) t *= smooth((STAGE.p - deal[i] * (1 - DEAL)) / DEAL);
				const e = smooth(t),
					dist = _p.distanceTo(b.hp);
				_p.lerpVectors(b.hp, _p, e);
				_p.y += Math.sin(Math.PI * e) * dist * 0.12 * P.arc;
				_gq.copy(b.hq).slerp(_q, e);
				_q.copy(_gq); // never slerpQuaternions(x, this): it copies x over this first
				if (casts) _s.multiplyScalar(Math.max(0.0001, Math.sqrt(e)));
				if (t > 0.01) b.slab.act = Math.max(b.slab.act, t < 0.99 ? 0.7 : 0);
				_c.lerpColors(STONE, CAST, casts ? 1 : e).multiplyScalar(b.tone ?? 1);
				(b.arc ? w.am : w.im).setColorAt(i, _c);
				// the gap a real piece leaves
				if (!casts && !b.arc && t > 0.02) {
					_m.compose(b.hp, b.hq, _v.copy(b.d).multiplyScalar(R.size * 1.02));
				} else _m.makeScale(0, 0, 0);
				w.gm.setMatrixAt(i, _m);
			} else w.gm.setMatrixAt(i, _m.makeScale(0, 0, 0));
			if (drop && !b.core) {
				// the whole wheel lets go at once: each stone falls to the floor and is gone there
				const f = clamp((drop - b.s * 0.18) / 0.82, 0, 1);
				_p.y *= 1 - f * f;
				_q.multiply(_gq.setFromAxisAngle(XAX, f * f * (b.s - 0.5) * 3));
				_s.multiplyScalar(Math.max(0.0001, 1 - smooth((f - 0.72) / 0.28)));
				t *= 1 - f;
			}
			b.t = t;
			_m.compose(_p, _q, _s);
			(b.arc ? w.am : w.im).setMatrixAt(i, _m);
			if (b.main) tpos.set(i, _p.clone());
		}
		w.ax.needsUpdate = true;
		w.im.instanceMatrix.needsUpdate = true;
		w.am.instanceMatrix.needsUpdate = true;
		w.gm.instanceMatrix.needsUpdate = true;
		if (w.im.instanceColor) w.im.instanceColor.needsUpdate = true;
		if (w.am.instanceColor) w.am.instanceColor.needsUpdate = true;
		{
			const ob = P.matter === 'obsidian';
			OBS.value = ob ? 1 : 0;
			w.bmat.roughness = ob ? P.polish : 0.62;
			w.bmat.color.setHex(ob ? 0x08090a : 0x8c8c8c);
			MIRROR.value = P.mirror;
			POLISH.value = P.polish;
			SMEAR.value = P.smear;
			DASH.value.set(P.dashes, Math.max(0.1, P.dashSize), P.dashSoft);
			_c.set(P.coreCol);
			CORET.value.set(_c.r, _c.g, _c.b, P.coreTint);
		}
		w.bmat.emissiveIntensity = P.glow * 2.2;
		FAN.value = P.body === 'fan' || P.body === 'iris' ? P.stone : 0;
		KEY.value.copy(KEYW).transformDirection(camera.matrixWorldInverse);

		// threads
		const pos = w.tl.geometry.attributes.position,
			col = w.tl.geometry.attributes.color;
		const writing = u > 0.62 && u < 0.8;
		w.threads.forEach((bi, k) => {
			const b = w.blocks[bi];
			let h = b.hp,
				a = tpos.get(bi);
			if (!h || !a || !b.slab) return;
			const progress = b.t ?? 0;
			const vis = progress > 0.02 ? 1 : 0;
			const sky = P.threadTo === 'sky',
				C = w.res[0].pos,
				RS = w.res[0].size;
			const centre = P.threadTo === 'centre';
			let ky = 0;
			if (centre) {
				/* one tight rope falls straight down from the core. low over the floor it opens, and each thread sweeps out to its slab */
				const ga = k * 2.39996,
					gr = RS * 0.022 * P.rope * Math.sqrt((k + 0.5) / Math.max(1, w.threads.length));
				a = _v.set(
					C.x + Math.cos(ga) * gr,
					C.y + (P.coreUp - P.core * 0.25) * RS,
					C.z + Math.sin(ga) * gr
				);
				ky = Math.max(3, C.y * P.knot);
				h = _h2.set(
					h.x,
					Math.min(h.y, ky * (0.3 + 0.8 * (Math.abs(Math.sin(k * 12.9898) * 43758.5453) % 1))),
					h.z
				);
				_mid.set(
					lerp(a.x, h.x, 0.16),
					Math.max(1.2, ky * (1 - Math.min(0.9, 0.3 + 0.5 * P.arc))),
					lerp(a.z, h.z, 0.16)
				);
			} else if (!sky) {
				_mid.addVectors(a, h).multiplyScalar(0.5);
				_mid.y += a.distanceTo(h) * 0.22 * P.arc;
			}
			const hot = progress < 0.99 || writing ? 1 : 0.35;
			for (let j = 0; j < w.J; j++) {
				let ph = (time * 0.22 + k * 0.37 + j * 0.11) % 1;
				if (!writing) ph = 1 - ph; /* read: slab to body. write: body to slab */
				/* up and over: a comb of threads leaves the top of the slab straight up, turns once, and comes straight down into the centre. one law for all of them: the further from the axis, the higher the turn and the wider the place in the bundle. so the arcs nest and do not tangle */
				let sx = 0,
					sz = 0,
					top = 0,
					ex = 0,
					ez = 0,
					ey = 0;
				const sl = b.slab;
				if (sky) {
					const hsh = Math.abs(Math.sin(k * 12.9898 + j * 78.233) * 43758.5453) % 1,
						off =
							w.J > 1
								? clamp((j + 0.5 + (hsh - 0.5) * P.uneven) / w.J - 0.5, -0.5, 0.5) * sl.wd * 0.9
								: 0;
					sx = sl.x + Math.sin(sl.rot) * off;
					sz = sl.z + Math.cos(sl.rot) * off;
					const dx = sx - C.x,
						dz = sz - C.z,
						dist = Math.hypot(dx, dz) || 1,
						outw = (sl.x - C.x) * Math.sin(sl.rot) + (sl.z - C.z) * Math.cos(sl.rot) >= 0,
						rank = (outw ? j : w.J - 1 - j) + (hsh - 0.5) * P.uneven,
						rr = RS * 0.03 + (dist * 0.05 + rank * RS * 0.025) * P.bundle;
					top = Math.max(sl.h + 12, C.y + RS * (P.sky * (0.3 + dist / 320) + rank * P.fan));
					/* inside one comb the thread nearest the axis turns lowest, and the spacing is uneven: a nest of bends, not a grille */ ex =
						C.x + (dx / dist) * rr;
					ez = C.z - Math.abs((dz / dist) * rr) - RS * 0.12;
					/* always on the far side of the body, so the bundle comes down behind the stones and not across them */ ey =
						C.y + P.core * RS * 0.5;
				}
				for (let s = 0; s < SEG; s++)
					for (let e = 0; e < 2; e++) {
						const f = (s + e) / SEG,
							o = ((k * w.J + j) * SEG + s) * 2 + e,
							i1 = 1 - f;
						if (sky) {
							const th = f * Math.PI,
								cs = Math.cos(th),
								sn = Math.sin(th),
								q = 0.5 - 0.5 * Math.sign(cs) * Math.pow(Math.abs(cs), P.square),
								base = lerp(ey, sl.h, q);
							pos.setXYZ(
								o,
								lerp(ex, sx, q),
								base + (top - base) * Math.pow(Math.abs(sn), P.square),
								lerp(ez, sz, q)
							);
						} else if (centre) {
							const FD = 0.3;
							if (f < FD) pos.setXYZ(o, a.x, lerp(a.y, ky, f / FD), a.z);
							else {
								const g = (f - FD) / (1 - FD),
									g1 = 1 - g;
								pos.setXYZ(
									o,
									g1 * g1 * a.x + 2 * g1 * g * _mid.x + g * g * h.x,
									g1 * g1 * ky + 2 * g1 * g * _mid.y + g * g * h.y,
									g1 * g1 * a.z + 2 * g1 * g * _mid.z + g * g * h.z
								);
							}
						} else
							pos.setXYZ(
								o,
								i1 * i1 * a.x + 2 * i1 * f * _mid.x + f * f * h.x,
								i1 * i1 * a.y + 2 * i1 * f * _mid.y + f * f * h.y,
								i1 * i1 * a.z + 2 * i1 * f * _mid.z + f * f * h.z
							);
						const d = f - ph,
							gl =
								vis *
								P.threadGlow *
								hot *
								(w.J > 1 ? 0.6 : 1) *
								(0.3 + 1.6 * Math.exp(-d * d * 90));
						col.setXYZ(o, GOLD.r * gl, GOLD.g * gl, GOLD.b * gl);
					}
			}
			if (vis) b.slab.act = Math.max(b.slab.act, hot);
		});
		pos.needsUpdate = col.needsUpdate = true;

		// slabs: inscriptions glow gold only while attention is on them
		for (const s of w.slabs)
			if (s.inscribed) {
				const e = s.m.userData.ins.emissive,
					base = 0.14 * P.glyphs;
				e.setRGB(
					base * ICE.r + GOLD.r * s.act * 0.9 * P.glyphs,
					base * ICE.g + GOLD.g * s.act * 0.9 * P.glyphs,
					base * ICE.b + GOLD.b * s.act * 0.9 * P.glyphs
				);
			}

		// courses grow during the write and stay
		const cw = smooth((u - 0.64) / 0.12),
			cool = 1 - smooth((u - 0.8) / 0.15);
		for (const c of w.courses) {
			const h = 5 * cw;
			c.m.visible = cw > 0.001;
			c.m.scale.set(c.sl.th, Math.max(0.001, h), c.sl.wd);
			c.m.position.set(c.sl.x, c.sl.h + h / 2, c.sl.z);
			c.m.material.emissiveIntensity = 1.4 * cool * cw;
		}

		// work lands on the floor
		if (w.lines) {
			w.lines.geometry.setDrawRange(
				0,
				6 * Math.floor(w.nLines * (w.linesFull ? 1 : P.worldAmount) * smooth((u - 0.4) / 0.25))
			);
			w.lines.material.uniforms.uPx.value =
				(2 * Math.tan((camera.fov * Math.PI) / 360)) /
				Math.max(1, height * renderer.getPixelRatio());
		}

		// the wish comes in as light along the floor, the result goes back
		const R0 = w.res[0].pos,
			inn = smooth(u / 0.1),
			out = smooth((u - 0.8) / 0.17);
		let pz: number | null = null,
			pw = 0;
		if (u > 0 && u < 0.12) {
			pz = lerp(AP_Z, R0.z, inn);
			pw = Math.sin(Math.PI * clamp(u / 0.12, 0, 1));
		} else if (u > 0.8 && u < 0.99) {
			pz = lerp(R0.z, AP_Z, out);
			pw = Math.sin(Math.PI * clamp((u - 0.8) / 0.19, 0, 1));
		}
		pulse.visible = pz !== null;
		if (pz !== null) {
			const f = (pz - AP_Z) / (R0.z - AP_Z);
			pulse.position.set(lerp(0, R0.x, f), w.FY + 0.15, pz);
			pulse.scale.set(26, 110, 1);
			pulse.material.opacity = pw;
		}
	}

	/* on an upright screen the lens opens up, so the body keeps its place in the width instead of running off both sides */
	let width = 1,
		height = 1;
	const lens = () => {
		const a = width / height;
		return a >= 1
			? P.fov
			: Math.min(
					70,
					(2 * Math.atan((Math.tan((P.fov * Math.PI) / 360) / Math.max(a, 0.3)) * 0.75) * 180) /
						Math.PI
				);
	};
	function apply() {
		CAST.set(P.cast);
		TOP.value.set(P.topH, P.top);
		floorMat.roughness = 1 - P.gloss;
		floorMat.metalness = 0.1 + 0.4 * P.gloss;
		{
			const pv = paveFor(P.seed, P.pave);
			if (floorMat.map !== pv.map) {
				floorMat.map = pv.map;
				floorMat.roughnessMap = pv.rough;
				floorMat.needsUpdate = true;
			}
			for (const t of [pv.map, pv.rough])
				t.repeat.set(6000 / (32 * P.paveScale), 6000 / (64 * P.paveScale));
		}
		aperture.scale.set(P.apW, P.apH, 1);
		aperture.position.set(0, P.apH / 2, AP_Z);
		apMat.color.setScalar(P.apPower);
		apGlow.scale.set(P.apW * 34 + 30, P.apH * 1.35, 1);
		apGlow.position.set(0, P.apH / 2, AP_Z + 1);
		apGlow.material.opacity = clamp(P.apPower / 4, 0, 1);
		spot.position.set(0, P.lightY, AP_Z + 4);
		spot.target.position.set(0, 0, 120);
		spot.intensity = P.light;
		fill.intensity = P.fill;
		amb.intensity = P.ambient;
		fog.density = P.haze * 0.004;
		renderer.toneMappingExposure = P.exposure;
		camera.fov = lens();
		camera.updateProjectionMatrix();
		grain.style.opacity = String(P.grain * 0.5);
	}

	// ---------- camera ----------
	// how far a phone's picture is moved up, as a share of the screen's height
	const PHONE_LIFT = 0.24;
	const VIEWS: Record<string, [Point, Point]> = {
		Presence: [
			[-9, 3.2, 74],
			[0, 84, -300]
		],
		Continuity: [
			[6, 7, 6],
			[-70, 48, -150]
		],
		// level with the resonances, above the slabs: from 46 up, the slabs hid the others
		Multiplicity: [
			[70, 120, 150],
			[10, 120, -400]
		],
		Foundation: [
			[44, 1.4, 60],
			[0, 26, -320]
		],
		'From above': [
			[300, 330, 90],
			[50, 40, -330]
		]
	};
	const cam = {
		tgt: new T.Vector3(),
		r: 100,
		th: 0,
		ph: 1,
		goal: null as { tgt: T.Vector3; r: number; th: number; ph: number } | null
	};
	function setView(name: string, snap: boolean) {
		const v = VIEWS[name];
		if (!v) return;
		const p = new T.Vector3(...v[0]),
			t = new T.Vector3(...v[1]),
			d = p.clone().sub(t);
		const g = {
			tgt: t,
			r: d.length(),
			th: Math.atan2(d.x, d.z),
			ph: Math.acos(clamp(d.y / d.length(), -1, 1))
		};
		if (snap) {
			cam.tgt.copy(g.tgt);
			cam.r = g.r;
			cam.th = g.th;
			cam.ph = g.ph;
			cam.goal = null;
		} else cam.goal = g;
	}
	function camUpdate(dt: number) {
		if (cam.goal) {
			const k = 1 - Math.exp(-dt * 2.6),
				g = cam.goal;
			cam.tgt.lerp(g.tgt, k);
			cam.r = lerp(cam.r, g.r, k);
			let dth = g.th - cam.th;
			dth = Math.atan2(Math.sin(dth), Math.cos(dth));
			cam.th += dth * k;
			cam.ph = lerp(cam.ph, g.ph, k);
			if (cam.tgt.distanceTo(g.tgt) < 0.05 && Math.abs(cam.r - g.r) < 0.05) cam.goal = null;
		}
		const sp = Math.sin(cam.ph);
		camera.position.set(
			cam.tgt.x + cam.r * sp * Math.sin(cam.th),
			Math.max(0.6, cam.tgt.y + cam.r * Math.cos(cam.ph)),
			cam.tgt.z + cam.r * sp * Math.cos(cam.th)
		);
		camera.lookAt(cam.tgt);
	}
	// the story: five shots along one session. far, a slab, inside the wheel, the floor, from above
	function storyCam(u: number) {
		if (!W) return;
		const R = W.res[0].pos,
			S = P.size;
		const K: [number, Point, Point][] = [
			[0, [-9, 3.2, 74], [0, 84, -300]],
			[0.08, [-9, 3.2, 74], [0, 84, -300]],
			[0.22, [6, 7, 6], [-70, 48, -150]],
			[0.34, [10, 9, -4], [-70, 52, -170]],
			[0.5, [R.x + 0.3 * S, R.y - 0.42 * S, R.z + 1.75 * S], [R.x, R.y, R.z]],
			[0.6, [R.x - 0.2 * S, R.y - 0.3 * S, R.z + 1.5 * S], [R.x, R.y, R.z]],
			[0.72, [44, 1.6, 60], [0, 26, -320]],
			[0.8, [40, 2.2, 66], [0, 30, -320]],
			[1, [240, 330, 110], [R.x * 0.5, 40, -330]]
		];
		let i = 0;
		while (i < K.length - 2 && u > K[i + 1][0]) i++;
		const a = K[i],
			b = K[i + 1],
			e = smooth((u - a[0]) / (b[0] - a[0]));
		_p.set(lerp(a[1][0], b[1][0], e), lerp(a[1][1], b[1][1], e), lerp(a[1][2], b[1][2], e));
		_v.set(lerp(a[2][0], b[2][0], e), lerp(a[2][1], b[2][1], e), lerp(a[2][2], b[2][2], e));
		const d = _p.clone().sub(_v);
		cam.tgt.copy(_v);
		cam.r = d.length();
		cam.th = Math.atan2(d.x, d.z);
		cam.ph = Math.acos(clamp(d.y / cam.r, -1, 1));
		cam.goal = null;
	}
	const offStory = () => {
		if (P.story) {
			P.story = false;
		}
	};
	const ptrs = new Map<number, [number, number]>();
	let pinch = 0;
	if (interactive) {
		canvas.addEventListener(
			'pointerdown',
			(e) => {
				canvas.setPointerCapture(e.pointerId);
				ptrs.set(e.pointerId, [e.clientX, e.clientY]);
				cam.goal = null;
				pinch = 0;
				offStory();
			},
			{ signal }
		);
		canvas.addEventListener(
			'pointerup',
			(e) => {
				ptrs.delete(e.pointerId);
				pinch = 0;
			},
			{ signal }
		);
		canvas.addEventListener(
			'pointercancel',
			(e) => {
				ptrs.delete(e.pointerId);
				pinch = 0;
			},
			{ signal }
		);
		canvas.addEventListener(
			'pointermove',
			(e) => {
				const prev = ptrs.get(e.pointerId);
				if (!prev) return;
				const dx = e.clientX - prev[0],
					dy = e.clientY - prev[1];
				ptrs.set(e.pointerId, [e.clientX, e.clientY]);
				const pan = (dx: number, dy: number) => {
					const right = new T.Vector3().setFromMatrixColumn(camera.matrix, 0),
						up = new T.Vector3().setFromMatrixColumn(camera.matrix, 1),
						k = cam.r * 0.0016;
					cam.tgt.addScaledVector(right, -dx * k).addScaledVector(up, dy * k);
				};
				if (ptrs.size === 1) {
					if (e.shiftKey || e.buttons === 2) pan(dx, dy);
					else {
						cam.th -= dx * 0.004;
						cam.ph = clamp(cam.ph - dy * 0.004, 0.05, Math.PI - 0.05);
					}
				} else if (ptrs.size === 2) {
					const a = [...ptrs.values()],
						d = Math.hypot(a[0][0] - a[1][0], a[0][1] - a[1][1]);
					if (pinch) cam.r = clamp((cam.r * pinch) / d, 5, 3000);
					pinch = d;
					pan(dx / 2, dy / 2);
				}
			},
			{ signal }
		);
		canvas.addEventListener(
			'wheel',
			(e) => {
				e.preventDefault();
				cam.goal = null;
				offStory();
				cam.r = clamp(cam.r * Math.exp(e.deltaY * 0.0012), 5, 3000);
			},
			{ passive: false, signal }
		);
		canvas.addEventListener('contextmenu', (e) => e.preventDefault(), { signal });
	}
	// ---------- the pointer stirs the body ----------
	const ptr = { x: 0, y: 0, on: false };
	let hov = 0,
		EX = 1;
	window.addEventListener(
		'pointermove',
		(e) => {
			ptr.x = e.clientX;
			ptr.y = e.clientY;
			ptr.on = true;
		},
		{ signal }
	);
	window.addEventListener(
		'pointerdown',
		(e) => {
			ptr.x = e.clientX;
			ptr.y = e.clientY;
			ptr.on = true;
		},
		{ signal }
	);
	window.addEventListener(
		'pointerup',
		(e) => {
			if (e.pointerType !== 'mouse') ptr.on = false;
		},
		{ signal }
	);
	window.addEventListener(
		'mouseout',
		(e) => {
			if (!e.relatedTarget) ptr.on = false;
		},
		{ signal }
	);
	function exNow(dt: number) {
		if (!P.hover) return 1;
		let tgt = 0;
		if (ptr.on && W) {
			const R = W.res[0],
				iw = width,
				ih = height;
			_v.copy(R.pos).project(camera);
			const cx = (_v.x * 0.5 + 0.5) * iw,
				cy = (-_v.y * 0.5 + 0.5) * ih;
			_k0
				.setFromMatrixColumn(camera.matrixWorld, 0)
				.multiplyScalar(R.size * P.rOut)
				.add(R.pos)
				.project(camera);
			const rad = Math.abs((_k0.x * 0.5 + 0.5) * iw - cx) * 1.6 + 20,
				d = Math.hypot(ptr.x - cx, ptr.y - cy);
			tgt = 1 - smooth((d - rad) / (rad * 0.7));
		}
		hov += (tgt - hov) * (1 - Math.exp(-dt * (tgt > hov ? 4 : 1.2)));
		return Math.max(P.stir, hov);
	}

	// ---------- grain ----------
	(() => {
		const c = document.createElement('canvas');
		c.width = c.height = 160;
		const g = context2d(c),
			d = g.createImageData(160, 160),
			r = rng(5);
		for (let i = 0; i < d.data.length; i += 4) {
			const v = 90 + r() * 120;
			d.data[i] = d.data[i + 1] = d.data[i + 2] = v;
			d.data[i + 3] = 255;
		}
		g.putImageData(d, 0, 0);
		grain.style.backgroundImage = `url(${c.toDataURL()})`;
	})();

	function resize(w: number, h: number) {
		width = w;
		height = h;
		renderer.setSize(w, h, false);
		camera.aspect = w / h;
		camera.fov = lens();
		// with the headline the wheel stands clear of the copy: on a wide screen it moves right of it,
		// and on a phone it moves up into the band above it, where the shade is lightest
		if (P.copy && w > 760) camera.setViewOffset(w, h, -0.14 * w, 0, w, h);
		else if (P.copy && w < h) camera.setViewOffset(w, h, 0, PHONE_LIFT * h, w, h);
		else camera.clearViewOffset();
		camera.updateProjectionMatrix();
	}
	// One complete map is displayed while the other is updated in face pairs.
	// Keep rendering recursive reflections from the last complete map.
	let cubes: T.WebGLCubeRenderTarget[] | undefined;
	let cubeCamera: T.CubeCamera | undefined;
	let writeCube = 0;
	let face = 0;
	let cooldown = 0;
	let hasReflection = false;

	function resetReflection() {
		REAL.value = 0;
		CUBE.value = null;
		face = cooldown = 0;
		hasReflection = false;
	}

	function mirrorPass() {
		const world = W;
		if (
			!world ||
			P.matter !== 'obsidian' ||
			P.real <= 0 ||
			(P.pieces === 'casts' && P.session <= 0.1)
		) {
			resetReflection();
			return;
		}
		if (cooldown > 0) {
			cooldown--;
			REAL.value = hasReflection ? P.real : 0;
			return;
		}
		if (!cubes || !cubeCamera) {
			cubes = Array.from(
				{ length: 2 },
				() =>
					new T.WebGLCubeRenderTarget(Math.min(1024, renderer.capabilities.maxCubemapSize), {
						generateMipmaps: true,
						minFilter: T.LinearMipmapLinearFilter
					})
			);
			CUBEN.value = cubes[0].width;
			cubeCamera = new T.CubeCamera(1, 3000, cubes[0]);
			cubeCamera.coordinateSystem = renderer.coordinateSystem;
			cubeCamera.updateCoordinateSystem();
		}
		cubeCamera.position.copy(world.res[0].pos);
		cubeCamera.updateMatrixWorld(true);
		const target = cubes[writeCube];
		const end = Math.min(face + 2, 6);
		REAL.value = hasReflection ? P.real : 0;
		try {
			for (; face < end; face++) {
				target.texture.generateMipmaps = face === 5;
				renderer.setRenderTarget(target, face);
				renderer.render(scene, cubeCamera.children[face] as T.Camera);
			}
		} finally {
			renderer.setRenderTarget(null);
		}
		if (face === 6) {
			CUBE.value = target.texture;
			REAL.value = P.real;
			hasReflection = true;
			writeCube = 1 - writeCube;
			face = 0;
			cooldown = Math.max(0, Math.round(P.realEvery) - 1);
		}
	}

	let lastTime = 0;
	setView('Presence', true);
	build();

	function render(
		time: number,
		session: number,
		observe?: (world: World, camera: T.PerspectiveCamera, target: T.Vector3) => void
	) {
		P.session = session;
		const dt = clamp(time - lastTime, 0, 0.1);
		lastTime = time;
		stageStep(dt);
		if (P.story) storyCam(session);
		camUpdate(dt);
		camera.updateMatrixWorld();
		EX = exNow(dt);
		frame(time);
		// A graphic study observes the same world, without paying for the cinematic render passes.
		if (observe && W) {
			scene.updateMatrixWorld(true);
			observe(W, camera, cam.tgt);
			return;
		}
		// The viewport and all cube faces share the same light-space shadow map.
		renderer.shadowMap.needsUpdate = true;
		mirrorPass();
		renderer.render(scene, camera);
	}

	function dispose() {
		listeners.abort();
		if (W) disposeGroup(W.group);
		for (const { map, emis } of Object.values(INSC).flat()) {
			map.dispose();
			emis.dispose();
		}
		for (const target of cubes ?? []) target.dispose();
		PAVE?.map.dispose();
		PAVE?.rough.dispose();
		glowTex.dispose();
		boxGeo.dispose();
		scene.traverse((object) => {
			if (object instanceof T.Mesh) {
				object.geometry.dispose();
				object.material.dispose();
			}
		});
		spot.shadow.dispose();
		renderer.dispose();
	}

	return {
		resize,
		render,
		dispose,
		build,
		apply,
		setView,
		stage,
		stageAt,
		staging: () => STAGE.p !== STAGE.goal,
		views: Object.keys(VIEWS)
	};
}
