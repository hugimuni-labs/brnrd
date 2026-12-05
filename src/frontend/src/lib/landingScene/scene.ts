import * as T from 'three';
import { presenceCamera, sceneSettings, type SceneSettings } from './settings';

interface Slab {
	m: T.Mesh;
	x: number;
	z: number;
	h: number;
	wd: number;
	th: number;
	rot: number;
	inscription: T.MeshStandardMaterial | null;
	act: number;
}

interface BlockTransform {
	p: T.Vector3;
	q: T.Quaternion;
	d: T.Vector3;
	g: number;
	res: number;
}

type Block = BlockTransform &
	(
		| { core: true; s: 0 }
		| {
				core: false;
				s: number;
				slab: Slab;
				hp: T.Vector3;
				hq: T.Quaternion;
				t: number;
		  }
	);

function context2d(canvas: HTMLCanvasElement): CanvasRenderingContext2D {
	const context = canvas.getContext('2d');
	if (!context) throw new Error('Canvas 2D context unavailable');
	return context;
}

// The playground's geometry, material and session model, scoped to one renderer.
export function createScene(
	canvas: HTMLCanvasElement,
	context: WebGLRenderingContext | WebGL2RenderingContext,
	grain: HTMLElement
) {
	const P = { ...sceneSettings };
	const AP_Z = -600;
	const GOLD = new T.Color(0xc5ab7c),
		PALE = new T.Color(0xdfe4e1),
		STONE = new T.Color(0x2a2e2d);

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
	const instances: T.InstancedMesh[] = [];
	const materials = new Set<T.Material>();
	const geometries = new Set<T.BufferGeometry>();
	const textures = new Set<T.Texture>();
	renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
	renderer.shadowMap.enabled = true;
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

	// aperture: you
	function gradTex(
		draw: (g: CanvasRenderingContext2D, width: number, height: number) => void,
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
		const both = (fn: (g: CanvasRenderingContext2D, color: string) => void) => {
			fn(ga, 'rgba(236,240,238,.92)');
			fn(gb, 'rgba(255,255,255,1)');
		};
		// rows of small marks in paragraphs: stored text, as pages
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
					const len = 3 + r() * 13;
					both((g, c) => {
						g.fillStyle = c;
						g.fillRect(x, y, len, 2.4);
					});
					x += len + 3;
				}
			}
			y += 10 + r() * 16;
		}
		// branching growth: how pages link
		const branch = (x: number, y: number, ang: number, len: number, depth: number, wd: number) => {
			if (depth <= 0 || len < 4) return;
			const x2 = x + Math.cos(ang) * len,
				y2 = y + Math.sin(ang) * len;
			both((g, c) => {
				g.strokeStyle = c;
				g.lineWidth = wd;
				g.beginPath();
				g.moveTo(x, y);
				g.lineTo(x2, y2);
				g.stroke();
			});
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
	const INS = [makeInscription(11), makeInscription(23), makeInscription(37)];

	// ---------- world ----------
	const boxGeo = new T.BoxGeometry(1, 1, 1);
	const MAXB = 900,
		SEG = 24;

	function genBase(
		type: SceneSettings['body'],
		r: () => number,
		n: number,
		fat: number,
		wedge: number
	) {
		const out = [];
		const Y = new T.Vector3(0, 1, 0);
		if (type === 'rings') {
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

	function build() {
		const r = rng(P.seed);
		const group = new T.Group();
		scene.add(group);
		const slabs: Slab[] = [];
		const blocks: Block[] = [];
		const groups: { tilt: T.Quaternion; c: T.Vector3; speed: number; core?: true }[] = [];
		const res: { pos: T.Vector3; size: number; q: T.Quaternion }[] = [];
		let threads: number[] = [];
		const courses: { m: T.Mesh<T.BoxGeometry, T.MeshStandardMaterial>; sl: Slab }[] = [];
		let lines: T.LineSegments | undefined;
		let nLines = 0;

		// --- slabs: the self ---
		const plainMat = new T.MeshStandardMaterial({
			color: 0x1b1e1d,
			roughness: 0.86,
			metalness: 0.02
		});
		const addSlab = (
			x: number,
			z: number,
			h: number,
			wd: number,
			th: number,
			rot: number,
			inscribed: boolean
		) => {
			const geo = new T.BoxGeometry(th, h, wd);
			const uv = geo.attributes.uv,
				u0 = r(),
				v0 = r();
			for (let i = 0; i < 8; i++)
				uv.setXY(i, u0 + (uv.getX(i) * wd) / 44, v0 + (uv.getY(i) * h) / 88);
			let mat = plainMat;
			if (inscribed) {
				const t = INS[Math.floor(r() * INS.length)];
				mat = new T.MeshStandardMaterial({
					color: 0x3c4240,
					roughness: 0.82,
					metalness: 0.02,
					map: t.map,
					emissiveMap: t.emis,
					emissive: 0x000000
				});
			}
			const m = new T.Mesh(
				geo,
				inscribed ? [mat, mat, plainMat, plainMat, plainMat, plainMat] : mat
			);
			m.position.set(x, h / 2, z);
			m.rotation.y = rot;
			m.castShadow = m.receiveShadow = true;
			group.add(m);
			const s = { m, x, z, h, wd, th, rot, inscription: inscribed ? mat : null, act: 0 };
			slabs.push(s);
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
				const [cx, cy, cz] = presenceCamera.position;
				const dx = P.offAxis - cx,
					dz = -P.dist - cz,
					L = Math.hypot(dx, dz),
					u = ((x - cx) * dx + (z - cz) * dz) / (L * L);
				if (u > 0.04 && u < 1.25) {
					const lat = ((x - cx) * dz - (z - cz) * dx) / L,
						need = wd / 2 + lerp(5, P.size * 0.75, Math.min(1, u));
					if (h > lerp(cy, P.height - P.size * 0.75, Math.min(1, u)) && Math.abs(lat) < need)
						x += ((lat >= 0 ? 1 : -1) * (need - Math.abs(lat)) * L) / dz;
				}
			}
			addSlab(x, z, h, wd, P.thick * (0.7 + 0.9 * r()), rot, r() < P.inscribed);
		}
		const homes = slabs.slice();
		if (P.nearSlab) addSlab(-(P.avenue / 2 + 16), 44, 420, 90, 9, 0.05, true);

		// --- resonances ---
		const mkRes = (pos: T.Vector3, size: number, tiltDeg: number, roll: number) => {
			const o = {
				pos,
				size,
				q: new T.Quaternion().setFromEuler(
					new T.Euler(T.MathUtils.degToRad(tiltDeg), 0, roll, 'ZXY')
				)
			};
			res.push(o);
			return res.length - 1;
		};
		const N = Math.max(1, Math.round(P.order)),
			wedge = (Math.PI * 2) / N,
			Y = new T.Vector3(0, 1, 0);
		const addRes = (ri: number, nOuter: number, isMain: boolean) => {
			const g0 = groups.length;
			for (let g = 0; g < 3; g++) {
				const ax = new T.Vector3(r() - 0.5, 0, r() - 0.5).normalize();
				groups.push({
					tilt: new T.Quaternion().setFromAxisAngle(ax, 0.25 + r() * 0.8),
					c: new T.Vector3(r() - 0.5, (r() - 0.5) * 0.6, r() - 0.5).multiplyScalar(0.5),
					speed: (r() < 0.5 ? -1 : 1) * (0.02 + 0.05 * r())
				});
			}
			groups.push({ tilt: new T.Quaternion(), c: new T.Vector3(), speed: 0.06, core: true });
			groups.push({
				tilt: new T.Quaternion().setFromAxisAngle(new T.Vector3(1, 0, 0), 1.15),
				c: new T.Vector3(),
				speed: -0.04,
				core: true
			});
			// core: who wakes. ordered, never broken, the same in every resonance
			for (let k = 0; k < 2; k++)
				for (let j = 0; j < N; j++) {
					const a = j * wedge + (k * wedge) / 2,
						rk = P.core * (k ? 1 : 0.56);
					const d = k
						? new T.Vector3(P.core * 0.16, P.core * 0.5, P.core * 0.2)
						: new T.Vector3(P.core * 0.34, P.core * 0.14, P.core * 0.16);
					blocks.push({
						p: new T.Vector3(Math.cos(a) * rk, 0, Math.sin(a) * rk),
						q: new T.Quaternion().setFromAxisAngle(Y, -a),
						d,
						g: g0 + 3 + k,
						res: ri,
						core: true,
						s: 0
					});
				}
			// outer body: one session. cast from slabs, different each time
			const base = genBase(P.body, r, Math.ceil(nOuter / N), P.fat, wedge);
			const first = blocks.length;
			for (let j = 0; j < N; j++)
				for (const b of base) {
					if (j > 0 && r() < P.broken * 0.55) continue;
					const rot = new T.Quaternion().setFromAxisAngle(Y, -j * wedge);
					const p = b.p
						.clone()
						.applyQuaternion(rot)
						.add(new T.Vector3(r() - 0.5, r() - 0.5, r() - 0.5).multiplyScalar(P.broken * 0.36));
					const jq = new T.Quaternion().setFromEuler(
						new T.Euler((r() - 0.5) * P.broken, (r() - 0.5) * P.broken, (r() - 0.5) * P.broken)
					);
					const q = rot.clone().multiply(b.q).multiply(jq);
					const d = b.d.clone().multiplyScalar(1 + (r() - 0.5) * P.broken * 0.8);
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
					blocks.push({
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
						t: 0
					});
					if (blocks.length >= MAXB) return;
				}
			if (isMain) {
				const idx = [];
				for (let i = first; i < blocks.length; i++) idx.push(i);
				for (let i = idx.length - 1; i > 0; i--) {
					const j = Math.floor(r() * (i + 1));
					[idx[i], idx[j]] = [idx[j], idx[i]];
				}
				threads = idx.slice(0, Math.round(P.threads));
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

		const bmat = new T.MeshStandardMaterial({
			color: 0xffffff,
			roughness: 0.62,
			metalness: 0.05,
			emissive: 0xffffff,
			emissiveIntensity: 0,
			fog: false
		});
		// the resonance carries its own light: its glow is shaped by a key direction, so the blocks read as solids
		bmat.onBeforeCompile = (sh) => {
			sh.uniforms.uKey = KEY;
			sh.fragmentShader = sh.fragmentShader
				.replace('#include <common>', '#include <common>\nuniform vec3 uKey;')
				.replace(
					'#include <emissivemap_fragment>',
					'#include <emissivemap_fragment>\n  { float k = max(dot(normal, uKey), 0.0); float rim = pow(1.0 - max(dot(normal, vec3(0.0, 0.0, 1.0)), 0.0), 3.0); totalEmissiveRadiance *= 0.1 + 1.5 * k * k + 0.25 * rim; }'
				);
		};

		const im = new T.InstancedMesh(boxGeo, bmat, blocks.length);
		im.castShadow = true;
		im.receiveShadow = true;
		im.frustumCulled = false;
		im.instanceMatrix.setUsage(T.DynamicDrawUsage);
		for (let i = 0; i < blocks.length; i++) im.setColorAt(i, PALE);
		group.add(im);

		// gaps left on slabs when real pieces leave
		const gm = new T.InstancedMesh(
			boxGeo,
			new T.MeshBasicMaterial({ color: 0x020202 }),
			blocks.length
		);
		gm.frustumCulled = false;
		group.add(gm);

		// --- threads: attention, right now ---
		const tg = new T.BufferGeometry(),
			nv = Math.max(1, threads.length) * SEG * 2;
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
		const seen = new Set<Slab>();
		for (const bi of threads) {
			const b = blocks[bi];
			if (b.core) continue;
			const sl = b.slab;
			if (seen.has(sl) || seen.size >= 5) continue;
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
			courses.push({ m, sl });
		}

		// --- the world on the floor ---
		const R0 = res[0].pos;
		if (P.world === 'lines' || P.world === 'both') {
			const pts: [number, number, number, number, number][] = [];
			const walk = (x: number, z: number, dir: number, n: number, depth: number) => {
				for (let i = 0; i < n; i++) {
					const len = 12 + r() * 70;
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
			for (let k = 0; k < 7; k++)
				walk(R0.x + (r() - 0.5) * 20, R0.z + (r() - 0.5) * 20, Math.floor(r() * 4), 6, 3);
			pts.sort((a, b) => a[4] - b[4]);
			const arr = new Float32Array(pts.length * 6);
			pts.forEach((p, i) => arr.set([p[0], 0.12, p[1], p[2], 0.12, p[3]], i * 6));
			const lg = new T.BufferGeometry();
			lg.setAttribute('position', new T.BufferAttribute(arr, 3));
			const ll = new T.LineSegments(
				lg,
				new T.LineBasicMaterial({ color: 0xbfc8c6, transparent: true, opacity: 0.55 })
			);
			ll.frustumCulled = false;
			group.add(ll);
			lines = ll;
			nLines = pts.length;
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
		return { slabs, blocks, groups, res, threads, courses, bmat, im, gm, tl, lines, nLines };
	}

	// ---------- per-frame ----------
	const _p = new T.Vector3(),
		_q = new T.Quaternion(),
		_s = new T.Vector3(),
		_m = new T.Matrix4(),
		_c = new T.Color(),
		_v = new T.Vector3(),
		_mid = new T.Vector3();
	const YAX = new T.Vector3(0, 1, 0);
	const KEY = { value: new T.Vector3(0, 0, 1) },
		KEYW = new T.Vector3(-0.55, -0.5, 0.67).normalize();
	camera.position.set(...presenceCamera.position);
	camera.lookAt(...presenceCamera.target);
	camera.updateMatrixWorld();
	const w = build();
	const threadTips = new Map(w.threads.map((index) => [index, new T.Vector3()]));
	const groupRotations = w.groups.map(() => new T.Quaternion());

	function frame(time: number) {
		const u = P.session;
		const casts = P.pieces === 'casts';
		for (const s of w.slabs) s.act = 0;
		w.groups.forEach((g, index) =>
			groupRotations[index].setFromAxisAngle(YAX, time * g.speed * P.spin).premultiply(g.tilt)
		);
		for (let i = 0; i < w.blocks.length; i++) {
			const b = w.blocks[i],
				R = w.res[b.res],
				g = w.groups[b.g];
			_p.copy(b.p).applyQuaternion(groupRotations[b.g]);
			if (!g.core) _p.addScaledVector(g.c, P.broken);
			_p.multiplyScalar(R.size).applyQuaternion(R.q).add(R.pos);
			_q.copy(R.q).multiply(groupRotations[b.g]).multiply(b.q);
			_s.copy(b.d).multiplyScalar(R.size);
			if (!b.core) {
				const up = smooth((u - 0.1 - b.s * 0.22) / 0.08),
					down = smooth((u - 0.78 - b.s * 0.13) / 0.06);
				const t = up * (1 - down);
				const e = smooth(t),
					dist = _p.distanceTo(b.hp);
				_p.lerpVectors(b.hp, _p, e);
				_p.y += Math.sin(Math.PI * e) * dist * 0.12 * P.arc;
				_q.slerpQuaternions(b.hq, _q, e);
				if (casts) _s.multiplyScalar(Math.max(0.0001, Math.sqrt(e)));
				if (t > 0.01) b.slab.act = Math.max(b.slab.act, t < 0.99 ? 0.7 : 0);
				_c.lerpColors(STONE, PALE, casts ? 1 : e);
				w.im.setColorAt(i, _c);
				// the gap a real piece leaves
				if (!casts && t > 0.02) {
					_m.compose(b.hp, b.hq, _v.copy(b.d).multiplyScalar(R.size * 1.02));
				} else _m.makeScale(0, 0, 0);
				w.gm.setMatrixAt(i, _m);
				b.t = t;
			} else w.gm.setMatrixAt(i, _m.makeScale(0, 0, 0));
			_m.compose(_p, _q, _s);
			w.im.setMatrixAt(i, _m);
			threadTips.get(i)?.copy(_p);
		}
		w.im.instanceMatrix.needsUpdate = true;
		w.gm.instanceMatrix.needsUpdate = true;
		if (w.im.instanceColor) w.im.instanceColor.needsUpdate = true;
		w.bmat.emissiveIntensity = P.glow * 2.2;
		KEY.value.copy(KEYW).transformDirection(camera.matrixWorldInverse);

		// threads
		const pos = w.tl.geometry.attributes.position,
			col = w.tl.geometry.attributes.color;
		const writing = u > 0.62 && u < 0.8;
		w.threads.forEach((bi, k) => {
			const b = w.blocks[bi],
				a = threadTips.get(bi);
			if (b.core || !a) return;
			const h = b.hp;
			const vis = b.t > 0.02 ? 1 : 0;
			_mid.addVectors(a, h).multiplyScalar(0.5);
			_mid.y += a.distanceTo(h) * 0.22 * P.arc;
			let ph = (time * 0.22 + k * 0.37) % 1;
			if (!writing) ph = 1 - ph; // read: slab to body. write: body to slab
			const hot = b.t < 0.99 || writing ? 1 : 0.35;
			for (let s = 0; s < SEG; s++)
				for (let e = 0; e < 2; e++) {
					const f = (s + e) / SEG,
						o = (k * SEG + s) * 2 + e,
						i1 = 1 - f;
					pos.setXYZ(
						o,
						i1 * i1 * a.x + 2 * i1 * f * _mid.x + f * f * h.x,
						i1 * i1 * a.y + 2 * i1 * f * _mid.y + f * f * h.y,
						i1 * i1 * a.z + 2 * i1 * f * _mid.z + f * f * h.z
					);
					const d = f - ph,
						gl = vis * P.threadGlow * hot * (0.3 + 1.6 * Math.exp(-d * d * 90));
					col.setXYZ(o, GOLD.r * gl, GOLD.g * gl, GOLD.b * gl);
				}
			if (vis) b.slab.act = Math.max(b.slab.act, hot);
		});
		pos.needsUpdate = col.needsUpdate = true;

		// slabs: inscriptions glow gold only while attention is on them
		for (const s of w.slabs)
			if (s.inscription) {
				const e = s.inscription.emissive,
					base = 0.05 * P.glyphs;
				e.setRGB(
					base + GOLD.r * s.act * 0.9 * P.glyphs,
					base + GOLD.g * s.act * 0.9 * P.glyphs,
					base + GOLD.b * s.act * 0.9 * P.glyphs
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
		if (w.lines)
			w.lines.geometry.setDrawRange(
				0,
				2 * Math.floor(w.nLines * P.worldAmount * smooth((u - 0.4) / 0.25))
			);

		// the wish comes in as light along the floor, the result goes back
		const R0 = w.res[0].pos,
			inn = smooth(u / 0.1),
			out = smooth((u - 0.8) / 0.17);
		let pz = null,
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
			pulse.position.set(lerp(0, R0.x, f), 0.15, pz);
			pulse.scale.set(26, 110, 1);
			pulse.material.opacity = pw;
		}
	}

	function apply() {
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
		camera.fov = P.fov;
		camera.updateProjectionMatrix();
	}

	apply();
	grain.style.opacity = String(P.grain * 0.5);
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

	scene.traverse((object) => {
		if (object instanceof T.InstancedMesh) instances.push(object);
		if (!(object instanceof T.Mesh || object instanceof T.LineSegments)) return;
		geometries.add(object.geometry);
		const surface: T.Material | T.Material[] = object.material;
		for (const material of Array.isArray(surface) ? surface : [surface]) {
			materials.add(material);
			if (material instanceof T.MeshStandardMaterial && material.emissiveMap)
				textures.add(material.emissiveMap);
			if (
				(material instanceof T.MeshStandardMaterial || material instanceof T.MeshBasicMaterial) &&
				material.map
			)
				textures.add(material.map);
		}
	});
	for (const inscription of INS) {
		textures.add(inscription.map);
		textures.add(inscription.emis);
	}

	return {
		resize(width: number, height: number) {
			renderer.setSize(width, height, false);
			camera.aspect = width / height;
			camera.updateProjectionMatrix();
		},
		render(time: number, session: number) {
			P.session = session;
			frame(time);
			renderer.render(scene, camera);
		},
		dispose() {
			for (const mesh of instances) mesh.dispose();
			for (const geometry of geometries) geometry.dispose();
			for (const material of materials) material.dispose();
			for (const texture of textures) texture.dispose();
			spot.shadow.dispose();
			renderer.dispose();
		}
	};
}
