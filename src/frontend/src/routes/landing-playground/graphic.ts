import * as T from 'three';
import type { World } from '$lib/landingScene/scene';
import type { StudySettings } from './studies';

type Point = [number, number];
type Face = {
	points: Point[];
	depth: number;
	kind: 'slab' | 'body' | 'core';
	weight: number;
	seed: number;
};

const corners = [
	[-1, -1, -1],
	[1, -1, -1],
	[1, 1, -1],
	[-1, 1, -1],
	[-1, -1, 1],
	[1, -1, 1],
	[1, 1, 1],
	[-1, 1, 1]
];
const sides = [
	[0, 3, 2, 1],
	[4, 5, 6, 7],
	[0, 4, 7, 3],
	[1, 2, 6, 5],
	[0, 1, 5, 4],
	[3, 7, 6, 2]
];

// Homogeneous clipping also handles slabs that intersect the near plane.
const planes = [
	(v: T.Vector4) => v.w + v.x,
	(v: T.Vector4) => v.w - v.x,
	(v: T.Vector4) => v.w + v.y,
	(v: T.Vector4) => v.w - v.y,
	(v: T.Vector4) => v.w + v.z,
	(v: T.Vector4) => v.w - v.z
];

function clip(vertices: T.Vector4[]) {
	for (const plane of planes) {
		const next: T.Vector4[] = [];
		for (let i = 0; i < vertices.length; i++) {
			const a = vertices[i];
			const b = vertices[(i + 1) % vertices.length];
			const da = plane(a);
			const db = plane(b);
			if (da >= 0) next.push(a);
			if ((da >= 0) !== (db >= 0)) next.push(a.clone().lerp(b, da / (da - db)));
		}
		vertices = next;
		if (!vertices.length) break;
	}
	return vertices;
}

function noise(n: number) {
	const value = Math.sin(n * 127.1 + 19.7) * 43758.5453;
	return value - Math.floor(value);
}

export function createGraphic(canvas: HTMLCanvasElement, p: StudySettings & { copy: boolean }) {
	const ctx = canvas.getContext('2d');
	if (!ctx) throw new Error('The graphic study requires a 2D canvas');
	const g = ctx;
	const perspective = new T.PerspectiveCamera();
	const ortho = new T.OrthographicCamera();
	const vp = new T.Matrix4();
	const model = new T.Matrix4();
	const scale = new T.Matrix4();
	const instance = new T.Matrix4();
	const framing = new T.Matrix4();
	let width = 1;
	let height = 1;

	function screen(v: T.Vector4): Point {
		return [width * (0.5 + (v.x / v.w) * 0.5), height * (0.5 - (v.y / v.w) * 0.5)];
	}

	function point(x: number, y: number, z: number) {
		return new T.Vector4(x, y, z, 1).applyMatrix4(vp);
	}

	function draw(world: World, camera: T.PerspectiveCamera, target: T.Vector3) {
		width = Math.max(1, canvas.clientWidth);
		height = Math.max(1, canvas.clientHeight);
		const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
		const w = Math.round(width * dpr);
		const h = Math.round(height * dpr);
		if (canvas.width !== w || canvas.height !== h) {
			canvas.width = w;
			canvas.height = h;
		}
		g.setTransform(dpr, 0, 0, dpr, 0, 0);
		const dark = p.ground === 'night';
		const paper = dark ? '#111512' : '#eeeae0';
		const ink = dark ? '#d4d7c7' : '#30382f';
		const gold = p.accent ? (dark ? '#c5ab7c' : '#8b6538') : ink;
		g.globalAlpha = 1;
		g.fillStyle = paper;
		g.fillRect(0, 0, width, height);

		// Projection is independent of the scene's camera choreography.
		perspective.copy(camera);
		perspective.clearViewOffset();
		perspective.updateMatrixWorld(true);
		const half = Math.max(
			1,
			camera.position.distanceTo(target) * Math.tan((camera.fov * Math.PI) / 360)
		);
		ortho.left = -half * camera.aspect;
		ortho.right = half * camera.aspect;
		ortho.top = half;
		ortho.bottom = -half;
		ortho.near = camera.near;
		ortho.far = camera.far;
		ortho.position.copy(camera.position);
		ortho.quaternion.copy(camera.quaternion);
		ortho.updateProjectionMatrix();
		ortho.updateMatrixWorld(true);
		const view = p.projection === 'orthographic' ? ortho : perspective;
		vp.multiplyMatrices(view.projectionMatrix, view.matrixWorldInverse);
		const zoom = p.framing === 'fragment' ? 1.65 : p.framing === 'plate' ? 0.78 : 1;
		let shiftX = p.framing === 'fragment' ? 0.28 : p.framing === 'observer' ? 0.14 : 0;
		const shiftY = width < height && p.framing === 'observer' ? -0.18 : 0;
		if (width < height && p.framing === 'observer') shiftX = 0;
		// Frame in clip space so clipping happens at the final viewport, not the original lens.
		framing.set(zoom, 0, 0, shiftX * 2, 0, zoom, 0, -shiftY * 2, 0, 0, 1, 0, 0, 0, 0, 1);
		vp.premultiply(framing);

		const faces: Face[] = [];
		function box(matrix: T.Matrix4, kind: Face['kind'], weight: number, seed: number) {
			model.multiplyMatrices(vp, matrix);
			const verts = corners.map(
				(c) => new T.Vector4(c[0] / 2, c[1] / 2, c[2] / 2, 1).applyMatrix4(model)
			);
			for (let i = 0; i < sides.length; i++) {
				const polygon = clip(sides[i].map((j) => verts[j]));
				if (polygon.length < 3) continue;
				const points = polygon.map(screen);
				let area = 0;
				for (let j = 0; j < points.length; j++) {
					const a = points[j];
					const b = points[(j + 1) % points.length];
					area += a[0] * b[1] - b[0] * a[1];
				}
				if (area >= -0.5) continue;
				const depth = polygon.reduce((sum, v) => sum + v.z / v.w, 0) / polygon.length;
				faces.push({
					points,
					depth,
					kind,
					weight: weight * (0.45 + (i % 3) * 0.27),
					seed: seed * 6 + i
				});
			}
		}

		if (p.showArchitecture) {
			world.slabs.forEach((s, i) => {
				scale.makeScale(s.th, s.h, s.wd);
				instance.multiplyMatrices(s.m.matrixWorld, scale);
				box(instance, 'slab', s.inscribed ? 0.7 + s.act * 0.3 : 0.3, i);
			});
			world.courses.forEach((course, i) => {
				if (course.m.visible) box(course.m.matrixWorld, 'slab', 1, i + 1000);
			});
		}
		if (p.showBody && p.medium !== 'field') {
			world.blocks.forEach((b, i) => {
				if (!b.core && (b.t ?? 0) < 0.01) return;
				// Curved legacy pieces are represented by their instance frames in graphic studies.
				const mesh = b.arc ? world.am : world.im;
				mesh.getMatrixAt(i, instance);
				instance.premultiply(mesh.matrixWorld);
				box(instance, b.core ? 'core' : 'body', b.core ? 1 : 0.8, i + 2000);
			});
		}

		faces.sort((a, b) => b.depth - a.depth);
		for (const f of faces) {
			g.beginPath();
			f.points.forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y)));
			g.closePath();
			const color = f.kind === 'core' ? gold : ink;
			if (p.medium === 'field') {
				g.globalAlpha = 0.15;
				g.strokeStyle = ink;
				g.lineWidth = 0.55;
				g.stroke();
				continue;
			}
			g.globalAlpha = 1;
			g.fillStyle = paper;
			g.fill();
			g.save();
			g.clip();
			g.fillStyle = color;
			g.strokeStyle = color;
			const xs = f.points.map((v) => v[0]);
			const ys = f.points.map((v) => v[1]);
			const x0 = Math.max(0, Math.min(...xs));
			const x1 = Math.min(width, Math.max(...xs));
			const y0 = Math.max(0, Math.min(...ys));
			const y1 = Math.min(height, Math.max(...ys));
			if (x1 > x0 && y1 > y0) {
				if (p.medium === 'solid') {
					g.globalAlpha = 0.16 + f.weight * 0.62;
					g.fillRect(x0, y0, x1 - x0, y1 - y0);
				} else if (p.medium === 'etch') {
					// The first projected edge supplies a local direction; activity changes density.
					const [a, b] = f.points;
					const angle = Math.atan2(b[1] - a[1], b[0] - a[0]);
					const span = Math.hypot(x1 - x0, y1 - y0);
					const count = Math.min(100, Math.ceil(span * (0.06 + p.density * f.weight * 0.4)));
					g.translate((x0 + x1) / 2, (y0 + y1) / 2);
					g.rotate(angle + Math.PI / 4);
					g.globalAlpha = 0.68;
					g.lineWidth = 0.55;
					g.beginPath();
					for (let i = 0; i < count; i++) {
						const y = -span + (i / count) * span * 2;
						g.moveTo(-span, y);
						g.lineTo(span, y);
					}
					g.stroke();
				} else if (p.medium === 'notation') {
					// A synthetic register of inscriptions/attention, not invented readable records.
					const pitch = Math.max(5, 15 - 9 * p.density * f.weight);
					g.font = '6px monospace';
					g.globalAlpha = 0.7;
					const marks = ['·', '—', '+', ':', '∴'];
					const cols = Math.min(140, Math.ceil((x1 - x0) / pitch));
					const rows = Math.min(120, Math.ceil((y1 - y0) / pitch));
					for (let row = 0; row < rows; row++) {
						for (let col = 0; col < cols; col++) {
							const n = noise(f.seed * 10007 + row * 149 + col);
							if (n < 0.25) continue;
							g.fillText(
								marks[Math.min(4, Math.floor(n * 5))],
								x0 + col * pitch,
								y0 + row * pitch
							);
						}
					}
				} else {
					const step = Math.max(2, 7 - 5 * p.density * f.weight);
					const cols = Math.max(1, Math.ceil((x1 - x0) / step));
					const rows = Math.max(1, Math.ceil((y1 - y0) / step));
					const count = Math.min(2400, cols * rows);
					g.globalAlpha = 0.65;
					for (let i = 0; i < count; i++) {
						const a = noise(f.seed * 10007 + i * 2);
						const b = noise(f.seed * 10007 + i * 2 + 1);
						g.fillRect(x0 + a * (x1 - x0), y0 + b * (y1 - y0), 0.85, 0.85);
					}
				}
			}
			g.restore();
			g.globalAlpha = 0.65;
			g.strokeStyle = color;
			g.lineWidth = 0.65;
			g.stroke();
		}

		// Read the actual attention paths, including their travelling intensity.
		if (p.showThreads) {
			const pos = world.tl.geometry.attributes.position;
			const col = world.tl.geometry.attributes.color;
			g.strokeStyle = gold;
			g.lineWidth = 0.65;
			for (let i = 0; i + 1 < pos.count; i += 2) {
				const strength = col.getX(i) + col.getX(i + 1);
				if (strength < 0.025) continue;
				const a = point(pos.getX(i), pos.getY(i), pos.getZ(i));
				const b = point(pos.getX(i + 1), pos.getY(i + 1), pos.getZ(i + 1));
				if (a.w <= 0 || b.w <= 0 || Math.abs(a.z) > a.w || Math.abs(b.z) > b.w) continue;
				const [ax, ay] = screen(a);
				const [bx, by] = screen(b);
				g.globalAlpha = Math.min(0.9, 0.12 + strength * 0.6);
				g.beginPath();
				g.moveTo(ax, ay);
				g.lineTo(bx, by);
				g.stroke();
			}
		}

		if (p.medium === 'field') {
			// A bodyless reading: contours of influence around the same resonance centres.
			// These are a diagrammatic convention, not a simulated physical field.
			g.strokeStyle = ink;
			g.lineWidth = 0.55;
			for (const res of world.res) {
				for (let ring = 1; ring <= 9; ring++) {
					g.beginPath();
					let started = false;
					for (let i = 0; i <= 80; i++) {
						const angle = (i / 80) * Math.PI * 2;
						const radius = res.size * (0.22 + ring * 0.14);
						const v = new T.Vector3(
							Math.cos(angle) * radius,
							0,
							Math.sin(angle) * radius
						);
						v.applyQuaternion(res.q).add(res.pos);
						const projected = point(v.x, v.y, v.z);
						if (projected.w <= 0 || Math.abs(projected.z) > projected.w) {
							started = false;
							continue;
						}
						const [x, y] = screen(projected);
						if (started) g.lineTo(x, y);
						else g.moveTo(x, y);
						started = true;
					}
					g.globalAlpha = 0.5 - ring * 0.035;
					g.stroke();
				}
			}
		}

		g.globalAlpha = 1;
		// In this composition the headline occupies a deliberate absence in the field.
		if (p.copy && p.framing === 'peripheral') {
			g.fillStyle = paper;
			const side = width < height ? 0.09 : 0.2;
			g.fillRect(width * side, height * 0.39, width * (1 - 2 * side), height * 0.37);
		}
	}

	return draw;
}
