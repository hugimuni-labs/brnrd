/* eslint-disable @typescript-eslint/ban-ts-comment -- The canvas choreography is ported from the approved JavaScript prototype. */
// @ts-nocheck
import { rememberFirstAsk } from './firstAsk';

function bindDesktopBeatNavigation(root, listen) {
	const desktop = matchMedia('(min-width: 860px) and (any-pointer: fine)');
	const beats = [...root.querySelectorAll('.beat')];
	const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
	let target;
	listen(document, 'scrollend', () => {
		target = undefined;
	});

	function step(direction) {
		const scroller = document.scrollingElement;
		const end = scroller.scrollHeight - scroller.clientHeight;
		const stops = [0, ...beats.map((beat) => beat.getBoundingClientRect().top + scrollY), end];
		const from = target ?? scrollY;
		const next =
			direction > 0
				? stops.find((stop) => stop > from + 1)
				: stops.findLast((stop) => stop < from - 1);
		if (next === undefined) return target !== undefined;
		target = reducedMotion.matches ? undefined : next;
		window.scrollTo({ top: next, behavior: reducedMotion.matches ? 'auto' : 'smooth' });
		return true;
	}

	listen(window, 'keydown', (event) => {
		if (
			!desktop.matches ||
			event.defaultPrevented ||
			event.altKey ||
			event.ctrlKey ||
			event.metaKey ||
			event.target.closest?.('input, textarea, select, button, [contenteditable], [role="button"]')
		)
			return;

		let direction = 0;
		if (event.key === 'ArrowDown') direction = 1;
		if (event.key === 'ArrowUp') direction = -1;
		if (event.code === 'Space') direction = event.shiftKey ? -1 : 1;
		if (direction && step(direction)) event.preventDefault();
	});

	listen(
		window,
		'wheel',
		(event) => {
			const mode = event.deltaMode;
			if (
				!desktop.matches ||
				event.defaultPrevented ||
				!event.cancelable ||
				event.ctrlKey ||
				event.shiftKey ||
				event.altKey ||
				event.metaKey ||
				event.deltaX ||
				!event.deltaY
			)
				return;

			// Pixel-mode events must carry both a legacy notch
			// and a quantized pixel delta. High-resolution scrolls go to native snap.
			const legacy = event.wheelDeltaY;
			const notch =
				mode === WheelEvent.DOM_DELTA_LINE ||
				(mode === WheelEvent.DOM_DELTA_PIXEL &&
					legacy &&
					legacy % 120 === 0 &&
					(event.deltaY % 120 === 0 || event.deltaY % 100 === 0));
			if (notch && step(Math.sign(event.deltaY))) event.preventDefault();
		},
		{ passive: false }
	);
}

export function mountWeaver(root) {
	const displayFont = getComputedStyle(root).getPropertyValue('--disp');
	const $ = (s) => root.querySelector(s),
		$$ = (s) => [...root.querySelectorAll(s)];
	const controller = new AbortController();
	const listen = (target, event, handler, options) =>
		target.addEventListener(event, handler, { ...options, signal: controller.signal });
	bindDesktopBeatNavigation(root, listen);
	const timers = new Set();
	const later = (fn, delay) => {
		const id = setTimeout(() => {
			timers.delete(id);
			fn();
		}, delay);
		timers.add(id);
		return id;
	};
	let raf;
	const draw = () => {
		cancelAnimationFrame(raf);
		raf = requestAnimationFrame(frame);
	};
	const motion = matchMedia('(prefers-reduced-motion: reduce)');
	let RM = motion.matches;
	listen(motion, 'change', () => {
		RM = motion.matches;
		if (RM) stopHand();
		draw();
	});
	let stopHand = () => {};
	const MONO = 'ui-monospace,SFMono-Regular,Menlo,Consolas,monospace';
	const C = {
		BG: '#150914',
		DARK: '#0c050b',
		BONE: '#f3e2c6',
		MAG: '#ff2d78',
		ORG: '#ff7a1c',
		AMB: '#ffc53d',
		TEAL: '#35d6c0',
		BODY: '#35162f',
		BODY2: '#40193a',
		EDGE: '#5c2b50',
		STEEL: '#4a2743',
		STEEL2: '#6d4563',
		FLESH: '#e8245f',
		BELLY: '#8a1245',
		HOT: '#ff5a36',
		SHADE: '#22081e'
	};

	/* ---------- story state ---------- */
	const J = [
		'find Sunday trains, book nothing',
		'change the landing on my website',
		"fill my Amazon basket, don't pay",
		'free up space on this Mac, delete nothing'
	];
	const S = {
		ask1: '',
		ask2: '',
		ask3: '',
		asked1: false,
		asked2: false,
		asked3: false,
		l3: 0,
		m3: 0,
		t3: 0,
		beat: 1,
		verdict: '',
		wake: 0,
		l1: 0,
		l2: 0,
		sw: 0,
		cl: 0,
		m1: 0,
		m2: 0,
		fv: 7,
		t: 0,
		two: 0,
		flash: 0,
		night: 0,
		morn: 0,
		dc: [74, 16, 54],
		t1: 0,
		t2: 0
	};
	const i1 = $('#i1');
	let edited = false;
	let saved = false;
	listen(i1, 'input', () => {
		edited = true;
	});
	function describe() {
		const jobs = [S.ask1, S.ask2, S.ask3].flatMap((job, i) => {
			if (!job) return [];
			const engine = i === 1 || S.beat >= 3 ? 'Codex' : 'Claude';
			const state = S.beat < 5 ? 'working' : i === 0 ? 'ready for your approval' : 'done';
			return [job + '. ' + engine + ', ' + state + '.'];
		});
		const scene =
			S.beat === 3
				? 'A crescent moon rises as the story shows an enabled switch from Claude to Codex.'
				: S.beat >= 5
					? 'The sun rises. The weaver remembers the jobs and their results.'
					: jobs.length
						? 'The weaver reaches a limb to each job.'
						: 'The weaver is asleep. No jobs yet.';
		$('#weaver-status').textContent = [scene, ...jobs].join(' ');
	}
	function texts() {
		$$('[data-a1]').forEach((e) => (e.textContent = S.ask1 || J[0]));
	}

	function addJob(text) {
		text = (text || '').trim();
		const have = [S.ask1, S.ask2, S.ask3].filter(Boolean);
		if (!text) text = J.find((j) => !have.includes(j));
		if (have.length >= 3) {
			$('#a1').textContent = 'Three at once here. At home it takes as many as you have.';
			return;
		}
		if (have.includes(text)) return;
		const n = have.length + 1;
		S['ask' + n] = text;
		S['asked' + n] = true;
		S['t' + n] = S.t;
		S.flash = 1;
		const btn = $('#f1 .btn');
		btn.classList.remove('call');
		btn.textContent = n < 3 ? 'Ask too' : 'Ask';
		const now = have.concat(text),
			nx = J.find((j) => !now.includes(j)) || '';
		i1.value = n < 3 ? nx : '';
		if (n >= 3) i1.placeholder = 'it takes as many as you have';
		$$('#chips .chip').forEach((c) => {
			c.hidden = now.includes(c.textContent);
		});
		$('#a1').textContent = [
			'It is awake. One limb is on it.',
			'Two at once. The first never stopped.',
			'Three at once. Nothing gets lost.'
		][n - 1];
		if (n === 1) {
			$('#n1').innerHTML = '';
			const a = document.createElement('a');
			a.className = 'next';
			a.href = '#b3';
			a.textContent = 'what happens at night ↓';
			$('#n1').append(a);
		}
		edited = false;
		texts();
		describe();
		if (RM) draw();
	}
	function ask1() {
		if (!S.asked1) addJob(i1.value || J[0]);
	}
	function ask2() {
		if (!S.asked1) addJob(J[0]);
		if (!S.asked2) addJob(J[1]);
	}
	listen($('#f1'), 'submit', (e) => {
		e.preventDefault();
		const text = i1.value.trim();
		if (!saved && edited && text) {
			rememberFirstAsk(text);
			saved = true;
		}
		addJob(text);
		i1.blur();
	});
	$$('#chips .chip').forEach((c) => listen(c, 'click', () => addJob(c.textContent)));
	function copy(btn, get) {
		listen(btn, 'click', async () => {
			const v = get();
			try {
				await navigator.clipboard.writeText(v);
			} catch {
				const ta = document.createElement('textarea');
				ta.value = v;
				document.body.append(ta);
				ta.select();
				try {
					document.execCommand('copy');
				} catch {
					// The install line and job remain selectable.
				}
				ta.remove();
			}
			btn.textContent = 'copied';
			later(() => (btn.textContent = 'copy'), 1400);
		});
	}
	copy($('#cp1'), () => $('#cmd').textContent);
	copy($('#cp2'), () => S.ask1 || J[0]);
	texts();
	/* nobody clicked for 10 seconds: a white glove pointer comes in big, shrinks onto ASK and clicks. Any sign of the visitor cancels it. */
	if (!RM) {
		const btn = $('#f1 .btn'),
			hand = document.createElement('span');
		hand.className = 'hand';
		hand.setAttribute('aria-hidden', 'true');
		hand.innerHTML =
			'<svg viewBox="0 0 32 40"><path d="M10 33h18v6H10z" fill="#fff" stroke="#150914" stroke-width="2" stroke-linejoin="round"/><path d="M11 2.5c1.700 0 3 1.300 3 3V16h1v-3c0-1.500 1.200-2.600 2.600-2.600s2.600 1.100 2.600 2.600v1.200c.4-1 1.400-1.700 2.500-1.700 1.500 0 2.600 1.200 2.600 2.600v1.300c.4-.7 1.200-1.200 2.100-1.200 1.400 0 2.400 1.100 2.400 2.500V25c0 5-3.500 8.500-9 8.500h-4.600c-2.800 0-4.900-1.300-6.700-3.900L3 22.800c-.9-1.400-.5-3 .7-3.800 1.200-.8 2.800-.5 3.700.6l.6.900V5.500c0-1.700 1.300-3 3-3z" fill="#fff" stroke="#150914" stroke-width="2" stroke-linejoin="round"/><path d="M14.500 17v6M20 17v6M25.300 18v5" stroke="#150914" stroke-width="1.400" stroke-linecap="round"/></svg>';
		root.append(hand);
		let dead = false,
			timer = 0;
		const put = (dx, dy, sc) => {
			const r = btn.getBoundingClientRect();
			hand.style.transform =
				'translate(' +
				(r.left + r.width / 2 - 15 + dx) +
				'px,' +
				(r.top + r.height / 2 - 4 + dy) +
				'px) scale(' +
				sc +
				')';
		};
		const stop = (stopHand = () => {
			if (dead) return;
			dead = true;
			clearTimeout(timer);
			hand.style.opacity = 0;
			btn.classList.remove('press');
		});
		['focus', 'input', 'pointerdown'].forEach((e) => listen(i1, e, stop, { once: true }));
		listen(
			window,
			'scroll',
			() => {
				if (scrollY > 40) stop();
			},
			{ passive: true }
		);
		listen(window, 'keydown', stop, { once: true });
		$$('#chips .chip,#f1 .btn').forEach((e) => listen(e, 'pointerdown', stop, { once: true }));
		const WAIT = +(new URLSearchParams(location.search).get('wait') || 10) * 1000;
		timer = later(() => {
			if (dead) return;
			hand.style.transition = 'none';
			put(30, 50, 7);
			hand.getBoundingClientRect();
			hand.style.transition = '';
			hand.style.opacity = 1;
			put(0, 6, 1.25);
			timer = later(() => {
				if (dead) return;
				hand.style.transitionDuration = '.14s,.25s';
				put(0, 1, 1.05);
				btn.classList.add('press');
				timer = later(() => {
					if (dead) return;
					dead = true;
					btn.classList.remove('press');
					put(0, 6, 1.25);
					ask1();
					later(() => {
						hand.style.opacity = 0;
					}, 800);
				}, 190);
			}, 1450);
		}, WAIT);
	}

	/* ---------- which beat ---------- */
	const beats = $$('.beat'),
		pips = $$('.pips b'),
		stageEl = $('.stage');
	function whichBeat() {
		const wide = innerWidth >= 860,
			top = wide ? 0 : stageEl.getBoundingClientRect().bottom;
		const line = top + (innerHeight - top) * (wide ? 0.55 : 0.5);
		let b = 1,
			bi = 0;
		beats.forEach((s, i) => {
			if (s.getBoundingClientRect().top <= line) {
				b = +s.dataset.b;
				bi = i;
			}
		});
		if (b !== S.beat) {
			S.beat = b;
			if (b >= 3) ask2();
			describe();
			if (RM) draw();
		}
		pips.forEach((p, i) => p.classList.toggle('on', i === bi));
	}
	listen(window, 'scroll', whichBeat, { passive: true });
	listen(window, 'resize', whichBeat);

	/* ---------- canvas ---------- */
	const cv = $('#cv'),
		ctx = cv.getContext('2d');
	let W = 0,
		H = 0,
		DPR = 1,
		L = {};
	function layout() {
		const r = cv.getBoundingClientRect();
		W = r.width;
		H = r.height;
		DPR = Math.min(devicePixelRatio || 1, 2.5);
		cv.width = Math.round(W * DPR);
		cv.height = Math.round(H * DPR);
		if (W < 700) {
			const ch = 78,
				cw = (W - 32) / 3;
			const s = Math.min((W - 10) / 335, (H - 40 - ch - 20) / 345);
			L = {
				s,
				cx: W / 2 - 10 * s,
				cy: 40 + 208 * s,
				cw,
				ch,
				y: H - ch - 10,
				x1: 10 + 2 * (cw + 6),
				x2: 10,
				x3: 16 + cw,
				y3: H - ch - 10,
				fs: 11,
				side3: 1
			};
		} else {
			const s = Math.min(W / 480, H / 455),
				cx = W / 2 - 6 * s,
				cy = H * 0.5 + 42 * s;
			const cw = Math.max(130, Math.min(250, cx - 112 * s - 26)),
				ch = 98,
				y = Math.min(cy + 62 * s, H - ch - 8);
			L = {
				s,
				cx,
				cy,
				cw,
				ch,
				y,
				x1: cx + 98 * s + 20,
				x2: cx - 112 * s - 16 - cw,
				x3: cx - 112 * s - 16 - cw,
				y3: y - ch - 14,
				fs: 15,
				side3: -1
			};
		}
	}
	const observer = new ResizeObserver(() => {
		layout();
		if (RM) draw();
	});
	observer.observe(cv);
	layout();

	const lerp = (a, b, t) => a + (b - a) * t,
		cl01 = (v) => (v < 0 ? 0 : v > 1 ? 1 : v),
		sm = (v, a = 0, b = 1) => {
			v = cl01((v - a) / (b - a));
			return v * v * (3 - 2 * v);
		};
	const L2 = (a, b, t) => [lerp(a[0], b[0], t), lerp(a[1], b[1], t)];
	function mix(c1, c2, t) {
		const p = (c) => [1, 3, 5].map((i) => parseInt(c.slice(i, i + 2), 16)),
			a = p(c1),
			b = p(c2);
		return 'rgb(' + a.map((v, i) => Math.round(lerp(v, b[i], t))).join(',') + ')';
	}
	function poly(pts, fill, stroke, lw) {
		ctx.beginPath();
		pts.forEach((p, i) => (i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1])));
		ctx.closePath();
		if (fill) {
			ctx.fillStyle = fill;
			ctx.fill();
		}
		if (stroke) {
			ctx.strokeStyle = stroke;
			ctx.lineWidth = lw || 1.5;
			ctx.lineJoin = 'round';
			ctx.stroke();
		}
	}
	function line(a, b, col, lw) {
		ctx.beginPath();
		ctx.moveTo(a[0], a[1]);
		ctx.lineTo(b[0], b[1]);
		ctx.strokeStyle = col;
		ctx.lineWidth = lw;
		ctx.lineCap = 'round';
		ctx.stroke();
	}
	function dot(p, r, col, glow) {
		ctx.save();
		if (glow) {
			ctx.shadowColor = col;
			ctx.shadowBlur = glow;
		}
		ctx.beginPath();
		ctx.arc(p[0], p[1], r, 0, 7);
		ctx.fillStyle = col;
		ctx.fill();
		ctx.restore();
	}

	const BAY = [0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5],
		TILES = {};
	function tile(level, col, px) {
		const k = level + col + px;
		if (TILES[k]) return TILES[k];
		const c = document.createElement('canvas');
		c.width = c.height = px * 4;
		const g = c.getContext('2d');
		g.fillStyle = col;
		for (let i = 0; i < 16; i++)
			if (BAY[i] < level) g.fillRect((i % 4) * px, (i >> 2) * px, px, px);
		return (TILES[k] = ctx.createPattern(c, 'repeat'));
	}
	/* bands from density a (top) to b (bottom); the caller clips */
	function dither(x, y, w, h, col, a, b, alpha, cell) {
		const px = Math.max(2, Math.round((cell || 2.5) * DPR)),
			n = 10;
		ctx.save();
		ctx.setTransform(1, 0, 0, 1, 0, 0);
		ctx.globalAlpha = alpha == null ? 1 : alpha;
		for (let i = 0; i < n; i++) {
			const lv = Math.round(16 * (a + ((b - a) * (i + 0.5)) / n));
			if (lv <= 0) continue;
			ctx.fillStyle = tile(lv, col, px);
			ctx.fillRect(
				Math.floor(x * DPR),
				Math.floor((y + (h * i) / n) * DPR),
				Math.ceil(w * DPR),
				Math.ceil((h / n) * DPR) + 1
			);
		}
		ctx.restore();
	}
	const AW = [
		[-52, -36],
		[-106, -94],
		[-60, -180],
		[50, -186],
		[128, -132],
		[130, -64]
	];
	const SL = [
		[-52, -36],
		[-94, -66],
		[-60, -104],
		[8, -104],
		[60, -84],
		[86, -52]
	];
	function cat(P, t) {
		const m = P.length - 1;
		let k = Math.min(Math.floor(t), m - 1),
			f = t - k;
		const p0 = P[Math.max(k - 1, 0)],
			p1 = P[k],
			p2 = P[k + 1],
			p3 = P[Math.min(k + 2, m)];
		return [0, 1].map(
			(i) =>
				0.5 *
				(2 * p1[i] +
					(-p0[i] + p2[i]) * f +
					(2 * p0[i] - 5 * p1[i] + 4 * p2[i] - p3[i]) * f * f +
					(-p0[i] + 3 * p1[i] - 3 * p2[i] + p3[i]) * f * f * f)
		);
	}
	const NSEG = 11;
	function spine(w, t) {
		const P = AW.map((a, i) => {
			const p = L2(SL[i], a, w);
			if (i) {
				const k = 0.6 + 0.9 * w;
				p[0] += Math.sin(t * 0.9 + i * 1.7) * 1.6 * k * (i / 5 + 0.4);
				p[1] += Math.cos(t * 0.75 + i * 1.3) * 1.8 * k * (i / 5 + 0.4);
			}
			return p;
		});
		const fine = [],
			acc = [0];
		for (let i = 0; i <= 90; i++) {
			fine.push(cat(P, (i / 90) * 5));
			if (i)
				acc.push(acc[i - 1] + Math.hypot(fine[i][0] - fine[i - 1][0], fine[i][1] - fine[i - 1][1]));
		}
		const tot = acc[90],
			out = [];
		let j = 0;
		for (let i = 0; i <= NSEG; i++) {
			const d = (tot * i) / NSEG;
			while (j < 89 && acc[j + 1] < d) j++;
			const f = (d - acc[j]) / (acc[j + 1] - acc[j] || 1);
			out.push(L2(fine[j], fine[j + 1], cl01(f)));
		}
		const segs = out.map((p, i) => {
			const a = out[Math.max(i - 1, 0)],
				b = out[Math.min(i + 1, NSEG)];
			let u = [b[0] - a[0], b[1] - a[1]];
			const l = Math.hypot(u[0], u[1]) || 1;
			u = [u[0] / l, u[1] / l];
			let n = [-u[1], u[0]],
				sg = 1;
			if (n[0] * (p[0] - 10) + n[1] * (p[1] + 66) < 0) {
				n = [-n[0], -n[1]];
				sg = -1;
			}
			const k = i / NSEG;
			return { p, u, n, sg, r: 12.5 + 9 * Math.sin(Math.PI * Math.pow(k, 0.85)) };
		});
		segs.sp = tot / NSEG;
		return segs;
	}
	function ik(Hp, T, len, cen) {
		let d = Math.hypot(T[0] - Hp[0], T[1] - Hp[1]) || 1;
		const l = Math.max(len, d * 0.56);
		const a = Math.acos(cl01(d / (2 * l))),
			b = Math.atan2(T[1] - Hp[1], T[0] - Hp[0]);
		const k1 = [Hp[0] + l * Math.cos(b + a), Hp[1] + l * Math.sin(b + a)],
			k2 = [Hp[0] + l * Math.cos(b - a), Hp[1] + l * Math.sin(b - a)];
		const f = (p) => Math.hypot(p[0] - cen[0], p[1] - cen[1]);
		return f(k1) > f(k2) ? k1 : k2;
	}
	function leg(Hp, T, len, tip, glow) {
		const K = ik(Hp, T, len, [0, -40]);
		line(Hp, K, C.DARK, 5);
		line(K, T, C.DARK, 3.8);
		line(Hp, K, '#e6cdaa', 2.9);
		line(K, T, '#e6cdaa', 1.8);
		dot(K, 2.4, C.DARK);
		dot(K, 1.2, '#e6cdaa');
		if (tip) dot(T, 2.3, tip, glow ? 9 : 0);
	}

	function cart(p, col, label, live, alpha, rot) {
		if (alpha <= 0.01) return;
		ctx.save();
		ctx.globalAlpha = alpha;
		ctx.translate(p[0], p[1]);
		ctx.rotate(rot || 0);
		const body = mix('#5a3a52', col, live);
		for (let i = -3; i <= 3; i += 2)
			poly(
				[
					[i * 6 - 2, 17],
					[i * 6 + 2, 17],
					[i * 6 + 2, 24],
					[i * 6 - 2, 24]
				],
				C.BONE
			);
		if (live > 0.5) {
			ctx.shadowColor = col;
			ctx.shadowBlur = 16 * live;
		}
		poly(
			[
				[-31, -9],
				[-22, -18],
				[31, -18],
				[31, 9],
				[22, 18],
				[-31, 18]
			],
			body,
			C.DARK,
			1.6
		);
		ctx.shadowBlur = 0;
		poly(
			[
				[-31, -9],
				[-22, -18],
				[-12, -18],
				[-31, 1]
			],
			mix('#7a5a70', C.BONE, live)
		);
		poly(
			[
				[-24, 9],
				[24, 9],
				[20, 14],
				[-24, 14]
			],
			C.DARK
		);
		ctx.fillStyle = C.DARK;
		ctx.font = '800 13px ' + displayFont;
		ctx.textAlign = 'center';
		ctx.textBaseline = 'middle';
		ctx.fillText(label, 1, -3.5);
		ctx.restore();
	}

	function wrap(text, maxW, maxL) {
		const words = text.split(/\s+/),
			lines = [];
		let cur = '';
		for (const w of words) {
			const tr = cur ? cur + ' ' + w : w;
			if (ctx.measureText(tr).width <= maxW || !cur) cur = tr;
			else {
				lines.push(cur);
				cur = w;
			}
		}
		if (cur) lines.push(cur);
		if (lines.length > maxL) {
			lines.length = maxL;
			let l = lines[maxL - 1];
			while (l && ctx.measureText(l + '…').width > maxW) l = l.slice(0, -1);
			lines[maxL - 1] = l.replace(/\s+$/, '') + '…';
		}
		return lines.map((l) => {
			while (l.length > 1 && ctx.measureText(l).width > maxW) l = l.slice(0, -2) + '…';
			return l;
		});
	}

	function card(x, y, text, acc, num, alpha, made, t0, brain, bcol) {
		const { cw, ch, fs } = L;
		const m = Math.floor((cw - 24) / 6),
			c = (S.t + t0) * 7,
			row = Math.floor(c / m),
			pos = (c % m) / m,
			q = made > 0.5 ? (x < L.x1 ? 0.04 : 1) : row % 2 ? 1 - pos : pos;
		if (alpha > 0.01) {
			ctx.save();
			ctx.globalAlpha = alpha;
			poly(
				[
					[x, y],
					[x + cw - 10, y],
					[x + cw, y + 10],
					[x + cw, y + ch],
					[x, y + ch]
				],
				made > 0.5 ? '#2b1226' : '#1d0c1a',
				acc,
				1.5
			);
			ctx.save();
			ctx.beginPath();
			ctx.rect(x + 1, y + ch * 0.8, cw - 2, ch * 0.2 - 1);
			ctx.clip();
			dither(x, y + ch * 0.8, cw, ch * 0.2, acc, 0.1, 0.45, alpha * 0.5);
			ctx.restore();
			ctx.fillStyle = acc;
			ctx.fillRect(x, y, 3 + made * 3, ch);
			for (let r = 0; r < 2; r++) {
				const yy = y + 9 + r * 6,
					full = r === 0 || made > 0.5,
					to = full ? m : Math.floor(pos * m);
				for (let i = 0; i < m; i++) {
					const ii = row % 2 && !full ? m - 1 - i : i;
					ctx.globalAlpha = alpha * (i < to ? 1 : 0.16);
					ctx.fillStyle = i < to ? acc : C.BONE;
					ctx.fillRect(x + 12 + ii * 6, yy, 4, 2.4);
				}
			}
			ctx.globalAlpha = alpha;
			ctx.font = '600 9.5px ui-monospace,Menlo,monospace';
			ctx.textAlign = 'left';
			ctx.textBaseline = 'alphabetic';
			const ok = made > 0.5 && num === '01' && S.verdict !== 'agree',
				lab = made > 0.5 ? (ok ? 'YOUR OK?' : 'DONE') : 'WORKING';
			if (made > 0.5) {
				ctx.font = '700 9.5px ui-monospace,Menlo,monospace';
				const tw = ctx.measureText(lab).width + 10;
				ctx.fillStyle = ok ? C.BONE : C.TEAL;
				const badgeY = cw < 136 ? y + 6 : y + 22;
				ctx.fillRect(x + cw - tw - 10, badgeY, tw, 14);
				ctx.fillStyle = C.DARK;
				ctx.fillText(lab, x + cw - tw - 5, badgeY + 10.5);
				ctx.font = '600 9.5px ui-monospace,Menlo,monospace';
				ctx.fillStyle = ok ? C.BONE : C.TEAL;
				ctx.fillText(num, x + 12, y + 32);
			} else {
				ctx.fillStyle = acc;
				ctx.fillText(num, x + 12, y + 32);
			}
			{
				ctx.font = '700 8.5px ui-monospace,Menlo,monospace';
				const bw = ctx.measureText(brain).width + 8;
				ctx.fillStyle = bcol;
				ctx.fillRect(x + 30, y + 22.5, bw, 13);
				ctx.fillStyle = C.DARK;
				ctx.fillText(brain, x + 34, y + 32);
				if (made <= 0.5) {
					ctx.font = '600 9.5px ui-monospace,Menlo,monospace';
					ctx.fillStyle = acc;
					ctx.fillText('WORKING', x + 36 + bw, y + 32, Math.max(1, cw - 40 - bw));
				}
			}
			ctx.fillStyle = C.BONE;
			ctx.font = '600 ' + fs + 'px system-ui,-apple-system,sans-serif';
			wrap(text, cw - 22, ch > 80 ? 3 : 2).forEach((l, i) =>
				ctx.fillText(l, x + 12, y + 32 + (fs + 3) * (i + 1))
			);
			ctx.restore();
		}
		return [x + 12 + q * (cw - 24), y + 9 + (made > 0.5 ? 0 : 6)];
	}

	function limb(hip, n, target, e, acc, t, ph, sd) {
		if (e <= 0.01) return;
		const fold = [hip[0] + n[0] * 16, hip[1] + n[1] * 16],
			T = L2(fold, target, sm(e));
		const mid = [(hip[0] + T[0]) / 2, (hip[1] + T[1]) / 2],
			side = sd || (hip[0] < 0 ? -1 : 1);
		const ctl = [
			mid[0] + side * ((side < 0 ? 84 : 34) + Math.sin(t * 1.1 + ph) * 5) * sm(e),
			mid[1] + (side < 0 ? 34 : -10)
		];
		const pt = (f) => [
			(1 - f) * (1 - f) * hip[0] + 2 * f * (1 - f) * ctl[0] + f * f * T[0],
			(1 - f) * (1 - f) * hip[1] + 2 * f * (1 - f) * ctl[1] + f * f * T[1]
		];
		const J = [0, 0.36, 0.7, 0.93, 1].map(pt),
			w = [4.2, 3.2, 2.3, 1.2];
		for (let i = 0; i < 4; i++) line(J[i], J[i + 1], C.DARK, w[i] + 2.2);
		for (let i = 0; i < 4; i++) line(J[i], J[i + 1], i === 3 ? acc : '#e6cdaa', w[i]);
		for (let i = 1; i < 4; i++) {
			dot(J[i], w[i - 1] * 0.75, C.DARK);
			dot(J[i], w[i - 1] * 0.4, acc);
		}
		dot(T, 2.4, acc, 10);
	}

	/* silk: the job's own words spun out of the mouth as a thread, down to the job's card */
	function silk(M, T, e, acc, t, ph, txt) {
		if (e <= 0.01 || !txt) return;
		const reach = sm(e),
			mid = [(M[0] + T[0]) / 2, (M[1] + T[1]) / 2 + 24 + Math.sin(t * 0.9 + ph) * 3];
		const pt = (f) => [
			(1 - f) * (1 - f) * M[0] + 2 * f * (1 - f) * mid[0] + f * f * T[0],
			(1 - f) * (1 - f) * M[1] + 2 * f * (1 - f) * mid[1] + f * f * T[1]
		];
		let len = 0,
			pv = M;
		for (let i = 1; i <= 14; i++) {
			const q = pt(i / 14);
			len += Math.hypot(q[0] - pv[0], q[1] - pv[1]);
			pv = q;
		}
		ctx.save();
		ctx.lineCap = 'round';
		ctx.beginPath();
		ctx.moveTo(M[0], M[1]);
		for (let i = 1; i <= 28; i++) {
			const f = (i / 28) * reach,
				q = pt(f);
			ctx.lineTo(q[0], q[1]);
		}
		ctx.strokeStyle = acc;
		ctx.lineWidth = 0.8;
		ctx.globalAlpha = 0.4;
		ctx.stroke();
		ctx.shadowBlur = 0;
		const N = Math.max(8, Math.floor(len / 5.6)),
			src = (txt + '   ').toUpperCase(),
			m = src.length,
			adv = RM ? 0 : t * 7 + ph * 3,
			k0 = Math.floor(adv),
			fr = adv - k0;
		const dx = T[0] - M[0],
			dy = T[1] - M[1],
			fwd = Math.abs(dx) < Math.abs(dy) ? dy > 0 : dx > 0;
		ctx.font = '700 6.2px ui-monospace,Menlo,monospace';
		ctx.textAlign = 'center';
		ctx.textBaseline = 'middle';
		ctx.lineJoin = 'round';
		ctx.lineWidth = 2.2;
		ctx.strokeStyle = C.DARK;
		for (let k = 0; k < N; k++) {
			const f = (k + fr) / N;
			if (f > reach || f > 0.97) continue;
			const idx = fwd ? k - k0 : k0 - k,
				ch = src[((idx % m) + m) % m];
			if (ch === ' ') continue;
			const q = pt(f);
			ctx.globalAlpha = Math.min(1, f * 16) * Math.min(1, (0.97 - f) * 20);
			ctx.strokeText(ch, q[0], q[1]);
			ctx.fillStyle = acc;
			ctx.fillText(ch, q[0], q[1]);
		}
		ctx.restore();
	}

	function frame(now) {
		const dt = Math.min(0.05, (now - (frame.last || now)) / 1000);
		frame.last = now;
		if (!RM) S.t += dt;
		const to = (k, tg, dur) => {
			S[k] = RM ? tg : S[k] + Math.max(-dt / dur, Math.min(dt / dur, tg - S[k]));
		};
		const b = S.beat;
		to('wake', S.asked1 ? 1 : 0, 1.1);
		to('l1', S.asked1 ? 1 : 0, 0.9);
		to('l2', S.asked2 ? 1 : 0, 0.9);
		to('l3', S.asked3 ? 1 : 0, 0.9);
		to('m3', b >= 5 ? 1 : 0, 0.5);
		to('two', S.asked2 ? 1 : 0, 1.1);
		to('night', b === 3 ? 1 : 0, 0.8);
		to('morn', b >= 5 ? 1 : 0, 1.4);
		S.flash = RM ? 0 : Math.max(0, S.flash - dt / 1.3);
		to('sw', b >= 3 ? 1 : 0, 2.1);
		to('cl', b >= 6 ? 1 : 0, 1.2);
		to('m1', b >= 4 ? 1 : 0, 0.5);
		to('m2', b >= 5 ? 1 : 0, 0.5);
		const cap = [8, 8, 9, 13, 17, 21, 24.01][b];
		S.fv = RM ? cap : Math.min(cap, S.fv + dt * (S.fv < cap - 1 ? 2.2 : 0.12));
		if (S.fv > cap) S.fv = cap;
		const t = S.t,
			w = sm(S.wake),
			zz = W < 700 ? 1 - w : 0,
			s = L.s * (1 + 0.24 * zz),
			cx = L.cx,
			cy = L.cy + zz * L.ch * 0.72;
		if (!ctx) return;
		ctx.setTransform(DPR, 0, 0, DPR, 0, 0);
		ctx.clearRect(0, 0, W, H);
		ctx.translate(cx, cy);
		ctx.scale(s, s);
		const swT = sm(S.sw, 0.7, 1),
			tint = S.cl > 0.5 ? mix(C.TEAL, C.AMB, sm(S.cl, 0.5, 1)) : mix(C.ORG, C.TEAL, swT);

		/* backdrop */
		{
			const DC = [
					[58, 15, 48],
					[74, 16, 54],
					[74, 16, 54],
					[22, 10, 44],
					[104, 38, 30],
					[104, 38, 30],
					[14, 52, 58]
				][b],
				HL = ['#7a1a52', '#7a1a52', '#7a1a52', '#3a2a7a', '#d0662a', '#d0662a', '#1f8a86'][b];
			for (let i = 0; i < 3; i++)
				S.dc[i] = RM ? DC[i] : S.dc[i] + (DC[i] - S.dc[i]) * Math.min(1, dt * 3);
			ctx.beginPath();
			ctx.arc(14, -78, 176, 0, 7);
			ctx.fillStyle = 'rgb(' + S.dc.map(Math.round).join(',') + ')';
			ctx.fill();
			ctx.save();
			ctx.beginPath();
			ctx.arc(14, -78, 176, 0, 7);
			ctx.clip();
			dither(
				cx + (14 - 176) * s,
				cy + (-78 - 176) * s,
				352 * s,
				352 * s * 0.42,
				HL,
				0.42,
				0,
				0.55 + 0.3 * w,
				3
			);
			dither(cx + (14 - 176) * s, cy + (-78 + 10) * s, 352 * s, 166 * s, C.SHADE, 0, 0.72, 1, 3);
			/* the moon of the night screen: it comes up with the night and sets as the sun rises */
			if (S.night > 0.01) {
				const mn = sm(S.night),
					mx = 104,
					my = 135 - 130 * mn;
				ctx.save();
				ctx.beginPath();
				ctx.arc(mx, my, 36, 0, 7);
				ctx.clip();
				ctx.globalAlpha = mn;
				ctx.fillStyle = C.BONE;
				ctx.fillRect(mx - 40, my - 40, 80, 80);
				ctx.fillStyle = '#b9b2e8';
				for (const [dx, dy, z] of [
					[-20, -8, 6],
					[-12, 12, 4],
					[-24, 8, 3],
					[-8, -22, 3]
				])
					ctx.fillRect(mx + dx, my + dy, z, z);
				ctx.fillStyle = 'rgb(' + S.dc.map(Math.round).join(',') + ')';
				ctx.beginPath();
				ctx.arc(mx + 17, my - 9, 33, 0, 7);
				ctx.fill();
				ctx.globalAlpha = 1;
				ctx.restore();
			}
			/* the sun of the morning screen */
			if (S.morn > 0.01) {
				const sy = 140 - 140 * sm(S.morn);
				ctx.save();
				ctx.beginPath();
				ctx.arc(104, sy, 50, 0, 7);
				ctx.clip();
				ctx.fillStyle = '#ff7a1c';
				ctx.globalAlpha = 0.5 * S.morn;
				ctx.fillRect(50, sy - 55, 110, 110);
				ctx.globalAlpha = 1;
				dither(cx + 54 * s, cy + (sy - 50) * s, 100 * s, 100 * s, C.AMB, 0.9, 0.2, S.morn, 3);
				ctx.restore();
			}
			/* a field of characters: the asks, woven into the dark */
			{
				const src = (
						(S.ask1 || J[0]) +
						' · ' +
						(S.ask2 || J[1]) +
						' · ' +
						(S.ask3 ? S.ask3 + ' · ' : '')
					).toUpperCase(),
					n = src.length,
					fl = S.flash,
					front = (1 - fl) * 230;
				ctx.font = '600 9px ui-monospace,Menlo,monospace';
				ctx.textAlign = 'center';
				ctx.textBaseline = 'middle';
				for (let j = 0; j < 23; j++)
					for (let i = 0; i < 24; i++) {
						const h = (i * 73 + j * 151 + i * j * 7) % 11;
						if (h > 4) continue;
						const x = -160 + i * 15,
							y = -250 + j * 15,
							d = Math.hypot(x - 14, y + 78);
						if (d > 172) continue;
						const ch = src[(i + j * 5 + Math.floor(t * (0.4 + h * 0.15))) % n];
						if (ch === ' ') continue;
						const hit =
								fl > 0 ? Math.max(0, 1 - Math.abs(d - front) / 34) * Math.min(1, fl * 3) : 0,
							tw = 0.5 + 0.5 * Math.sin(t * 1.3 + i * 1.9 + j * 0.7);
						ctx.globalAlpha = (0.07 + 0.09 * tw) * (0.4 + 0.6 * w) + hit * 0.85;
						ctx.fillStyle = hit > 0.3 ? C.AMB : S.night > 0.5 ? '#8f86ff' : '#ff7ab0';
						ctx.fillText(ch, x, y);
					}
				ctx.globalAlpha = 1;
			}
			/* night: stars */
			if (S.night > 0.01)
				for (let k = 0; k < 46; k++) {
					const a2 = k * 2.399,
						rr = 28 + ((k * 53) % 140),
						x = 14 + Math.cos(a2) * rr,
						y = -78 + Math.sin(a2) * rr * 0.95;
					if (y > -10) continue;
					const tw = 0.4 + 0.6 * Math.abs(Math.sin(t * 1.1 + k));
					ctx.globalAlpha = S.night * tw;
					ctx.fillStyle = k % 5 ? C.BONE : C.AMB;
					const z = k % 7 ? 1.6 : 2.6;
					ctx.fillRect(x, y, z, z);
				}
			ctx.globalAlpha = 1;
			ctx.restore();
		}
		ctx.beginPath();
		ctx.arc(14, -78, 190, 0, 7);
		ctx.strokeStyle = C.MAG;
		ctx.globalAlpha = 0.34 + 0.3 * w;
		ctx.lineWidth = 1.6;
		ctx.stroke();
		ctx.globalAlpha = 1;
		poly(
			[
				[-330, 128],
				[330, 128],
				[330, 170],
				[-330, 170]
			],
			C.BG
		);
		line([-300, 128], [300, 128], C.MAG, 1.4);
		poly(
			[
				[-120, 128],
				[120, 128],
				[96, 140],
				[-96, 140]
			],
			'#0c050b'
		);

		const segs = spine(w, t),
			sp = segs.sp;

		/* limbs out to the work, and the work itself: drawn first, so a limb passes behind the device, never over it */
		const loc = (p) => [(p[0] - cx) / s, (p[1] - cy) / s];
		ctx.save();
		ctx.setTransform(DPR, 0, 0, DPR, 0, 0);
		const b13 = swT > 0.5 ? 'CODEX' : 'CLAUDE',
			c13 = swT > 0.5 ? C.TEAL : C.ORG,
			V = '#b88cff';
		/* limbs first, then the cards over them, so a limb never crosses the text of another job */
		const cards = [
			[L.x1, L.y, S.ask1 || J[0], C.MAG, '01', sm(S.l1, 0.5, 1), S.m1, 0, b13, c13],
			[L.x2, L.y, S.ask2 || J[1], C.AMB, '02', sm(S.l2, 0.5, 1), S.m2, 3.7, 'CODEX', C.TEAL],
			[L.x3, L.y3, S.ask3 || J[2], V, '03', sm(S.l3, 0.5, 1), S.m3, 6.1, b13, c13]
		];
		const tgt = cards.map((c) => {
			const d = c.slice();
			d[5] = 0;
			return card(...d);
		});
		ctx.restore();
		const g1 = segs[10],
			g2 = segs[4],
			g3 = segs[6],
			hipO = (g) => [g.p[0] + g.n[0] * g.r * 0.8, g.p[1] + g.n[1] * g.r * 0.8],
			lc = [mix(C.ORG, C.TEAL, swT), C.TEAL, mix(C.ORG, C.TEAL, swT)];
		const legs = tgt.map(loc);
		limb(hipO(g1), g1.n, legs[0], S.l1, lc[0], t, 0);
		limb(hipO(g2), g2.n, legs[1], S.l2, lc[1], t, 2);
		limb(hipO(g3), g3.n, legs[2], S.l3, lc[2], t, 4, L.side3);
		const hd = segs[NSEG].p,
			mo = [hd[0], hd[1] + 33];
		silk(mo, legs[0], S.l1, lc[0], t, 0, S.ask1);
		silk(mo, legs[1], S.l2, lc[1], t, 2, S.ask2);
		silk(mo, legs[2], S.l3, lc[2], t, 4, S.ask3);
		ctx.save();
		ctx.setTransform(DPR, 0, 0, DPR, 0, 0);
		cards.forEach((c, i) => {
			card(...c);
			if (c[5] > 0.5) dot(tgt[i], 3, lc[i], 10);
		});
		ctx.restore();

		/* brains */
		const seatY = -58,
			out = sm(S.sw, 0.2, 0.6) * (1 - sm(S.cl)),
			live1 = cl01(1 - sm(S.sw, 0, 0.25) + sm(S.cl, 0.4, 1));
		const flick = S.sw > 0.02 && S.sw < 0.25 ? 0.55 + 0.45 * Math.sin(t * 38) : 1;
		const two = sm(S.two),
			xa = lerp(0, -40, two),
			xb = 26 * (1 - sm(S.sw, 0.6, 1) * (1 - sm(S.cl))),
			p1 = L2([xa, seatY], [-176, -168], out),
			cin = sm(S.two, 0.2, 1),
			p2 = L2([44, -290], [xb, seatY], cin);
		/* device: a small desktop computer */
		poly(
			[
				[-96, 110],
				[78, 110],
				[90, 128],
				[-108, 128]
			],
			C.BODY2,
			C.DARK,
			1.5
		);
		for (let r = 0; r < 3; r++)
			for (let k = 0; k < 15 - r; k++) {
				const x0 = -90 - r * 3 + k * (10.6 + r * 0.45),
					y0 = 113 + r * 5;
				poly(
					[
						[x0, y0],
						[x0 + 8, y0],
						[x0 + 8.4, y0 + 3.4],
						[x0 - 0.4, y0 + 3.4]
					],
					r === 2 && k > 3 && k < 9 ? C.EDGE : '#5c3a58'
				);
			}
		poly(
			[
				[-72, -34],
				[40, -34],
				[40, 108],
				[-72, 108]
			],
			C.BODY
		);
		poly(
			[
				[-72, -34],
				[-66, -34],
				[-66, 108],
				[-72, 108]
			],
			C.EDGE
		);
		line([-72, 62], [40, 62], C.DARK, 1.5);
		/* slots for the brains */
		poly(
			[
				[-70, -42],
				[38, -42],
				[40, -34],
				[-72, -34]
			],
			'#241020',
			C.DARK,
			1.3
		);
		[-40, 0, 26].forEach((x) => {
			for (let k = -3; k <= 3; k += 2)
				poly(
					[
						[x + k * 6 - 2, -40],
						[x + k * 6 + 2, -40],
						[x + k * 6 + 2, -36.5],
						[x + k * 6 - 2, -36.5]
					],
					C.DARK
				);
		});
		ctx.strokeStyle = C.DARK;
		ctx.lineWidth = 1.5;
		ctx.strokeRect(-72, -34, 112, 142);
		/* screen: a terminal that shows what was asked */
		const scrLive = cl01(1 - sm(S.sw, 0.08, 0.25) + sm(S.sw, 0.72, 0.9)) * flick;
		poly(
			[
				[-64, -26],
				[32, -26],
				[32, 54],
				[-64, 54]
			],
			'#2a1326',
			C.DARK,
			1.4
		);
		ctx.save();
		ctx.shadowColor = tint;
		ctx.shadowBlur = 14 * w * scrLive;
		poly(
			[
				[-58, -21],
				[20, -21],
				[27, -14],
				[27, 49],
				[-58, 49]
			],
			mix('#120810', mix('#2a1018', tint, 0.14), w * scrLive)
		);
		ctx.restore();
		ctx.save();
		ctx.beginPath();
		ctx.moveTo(-58, -21);
		ctx.lineTo(20, -21);
		ctx.lineTo(27, -14);
		ctx.lineTo(27, 49);
		ctx.lineTo(-58, 49);
		ctx.closePath();
		ctx.clip();
		dither(cx - 58 * s, cy + 20 * s, 86 * s, 30 * s, tint, 0, 0.32, w * scrLive * 0.45, 2);
		{
			const b1 = swT > 0.5 ? 'codex' : 'claude',
				wrapc = (str, n) => {
					const o = [];
					let cur = '';
					str.split(' ').forEach((wd) => {
						if ((cur + ' ' + wd).trim().length > n && cur) {
							o.push(cur);
							cur = wd;
						} else cur = (cur + ' ' + wd).trim();
					});
					if (cur) o.push(cur);
					return o.map((l) => l.slice(0, n));
				};
			const trows = [];
			const add = (txt, col, t0) => {
				wrapc(txt, 19).forEach((l, k) => trows.push([l, col, t0 + k * 0.5]));
			};
			if (S.asked1) {
				add('> ' + S.ask1, C.BONE, S.t1);
				add(
					b1 + (S.m1 > 0.5 ? ': made. your ok?' : ': on it'),
					swT > 0.5 ? C.TEAL : C.ORG,
					S.t1 + 1.4
				);
			}
			if (S.asked2) {
				add('> ' + S.ask2, C.BONE, S.t2);
				add(S.m2 > 0.5 ? 'codex: made' : 'codex: on it', C.TEAL, S.t2 + 1.4);
			}
			if (S.asked3) {
				add('> ' + S.ask3, C.BONE, S.t3);
				add(b1 + (S.m3 > 0.5 ? ': made' : ': on it'), swT > 0.5 ? C.TEAL : C.ORG, S.t3 + 1.4);
			}
			if (out > 0.5 && S.cl < 0.5) trows.push(['claude: out till 8', C.ORG, -9]);
			const show = trows.slice(-8);
			ctx.font = '600 6.1px ' + MONO;
			ctx.textAlign = 'left';
			ctx.textBaseline = 'alphabetic';
			show.forEach((r, k) => {
				const n = RM ? 99 : Math.floor((t - r[2]) * 26);
				if (n <= 0) return;
				ctx.globalAlpha = scrLive * (0.55 + 0.45 * w);
				ctx.fillStyle = r[1];
				ctx.fillText(r[0].slice(0, n), -54, -12 + k * 7.6);
			});
			if (show.length < 8 && (!S.asked1 || Math.sin(t * 5) > 0)) {
				const k = show.length;
				ctx.globalAlpha = scrLive;
				ctx.fillStyle = tint;
				ctx.fillRect(-54, -17 + k * 7.6, 4, 6);
			}
			ctx.globalAlpha = 1;
		}
		ctx.restore();
		/* the box under the screen: disk slot, vents, light, name */
		poly(
			[
				[-60, 70],
				[-14, 70],
				[-14, 76],
				[-60, 76]
			],
			C.DARK
		);
		line([-56, 73], [-18, 73], '#5c3a58', 1);
		for (let k = 0; k < 6; k++)
			line([-60 + k * 5, 84], [-60 + k * 5, 100], 'rgba(12,5,11,.55)', 1.6);
		dot([28, 73], 3.2, C.DARK);
		dot([28, 73], 1.7, mix('#3a1420', tint, w), 7 * w);
		ctx.font = '800 7px ' + displayFont;
		ctx.textAlign = 'right';
		ctx.textBaseline = 'alphabetic';
		ctx.fillStyle = '#8a6a84';
		ctx.fillText('BRNRD-1', 34, 100);

		/* one flat ribbon cable: the tail, plugged into the computer */
		{
			const P = [segs[3].p, segs[2].p, [-96, -40], [-79, -8]],
				N = [segs[3].n, segs[2].n, [0.7, -0.7], [0, 1]],
				cols = [C.BONE, C.MAG, C.BONE, C.ORG, C.BONE, C.TEAL, C.BONE];
			const at = (i, k) => [P[i][0] + N[i][0] * k, P[i][1] + N[i][1] * k];
			const path = (k) => {
				ctx.beginPath();
				const a = at(0, k);
				ctx.moveTo(a[0], a[1]);
				for (let i = 1; i < P.length; i++) {
					const q = at(i, k),
						pq = at(i - 1, k);
					ctx.quadraticCurveTo(pq[0], pq[1], (pq[0] + q[0]) / 2, (pq[1] + q[1]) / 2);
					if (i === P.length - 1) ctx.lineTo(q[0], q[1]);
				}
			};
			ctx.lineCap = 'butt';
			ctx.lineJoin = 'round';
			cols.forEach((c, i) => {
				path((i - 3) * 2.9);
				ctx.strokeStyle = C.DARK;
				ctx.lineWidth = 3.4;
				ctx.stroke();
				ctx.strokeStyle = c;
				ctx.globalAlpha = i % 2 ? 1 : 0.85;
				ctx.lineWidth = 2;
				ctx.stroke();
				ctx.globalAlpha = 1;
			});
			if (w > 0.2) {
				const f = (t * 0.6) % 1,
					i0 = Math.min(2, Math.floor(f * 3)),
					q = L2(P[i0], P[i0 + 1], f * 3 - i0);
				dot(q, 2.2, tint, 8);
			}
			poly(
				[
					[-82, -20],
					[-72, -20],
					[-72, 4],
					[-82, 4]
				],
				C.STEEL2,
				C.DARK,
				1.4
			);
			poly(
				[
					[-79, -17],
					[-75, -17],
					[-75, 1],
					[-79, 1]
				],
				C.DARK
			);
		}

		/* a wire from each brain to the job it runs */
		{
			const wire = (from, g, col, a) => {
				if (a <= 0.02) return;
				const to = [g.p[0] - g.n[0] * g.r * 0.6, g.p[1] - g.n[1] * g.r * 0.6],
					c = [(from[0] + to[0]) / 2, Math.min(from[1], to[1]) - 10];
				ctx.globalAlpha = a;
				ctx.beginPath();
				ctx.moveTo(from[0], from[1]);
				ctx.quadraticCurveTo(c[0], c[1], to[0], to[1]);
				ctx.strokeStyle = C.DARK;
				ctx.lineWidth = 4;
				ctx.stroke();
				ctx.strokeStyle = col;
				ctx.lineWidth = 1.7;
				ctx.stroke();
				const f = (t * 0.9) % 1,
					q = [
						(1 - f) * (1 - f) * from[0] + 2 * f * (1 - f) * c[0] + f * f * to[0],
						(1 - f) * (1 - f) * from[1] + 2 * f * (1 - f) * c[1] + f * f * to[1]
					];
				dot(q, 2.1, col, 8);
				ctx.globalAlpha = 1;
			};
			wire([p1[0] + 18, p1[1] - 18], segs[10], C.ORG, S.l1 * (1 - swT) * (1 - out));
			wire([p2[0] + 18, p2[1] - 18], segs[10], C.TEAL, S.l1 * swT * cin);
			wire([p2[0] - 18, p2[1] - 18], segs[4], C.TEAL, S.l2 * cin);
			wire([p1[0] - 14, p1[1] - 18], segs[6], C.ORG, S.l3 * (1 - swT) * (1 - out));
			wire([p2[0], p2[1] - 18], segs[6], C.TEAL, S.l3 * swT * cin);
		}

		cart(p1, C.ORG, 'CLAUDE', live1 * flick * (0.35 + 0.65 * w), 1, -0.22 * out);
		cart(p2, C.TEAL, 'CODEX', 1, cin, 0);

		/* legs that tend: device, brains, weave */
		const seatL = [(out > 0.5 ? xb : xa) - 29, seatY - 16],
			seatR = [(cin > 0.5 ? xb : xa) + 29, seatY - 16];
		const fold = (g, k) => [
			g.p[0] - g.n[0] * (g.r + 9) + g.u[0] * k,
			g.p[1] - g.n[1] * (g.r + 9) + g.u[1] * k
		];
		const hipIn = (g) => [g.p[0] - g.n[0] * g.r * 0.75, g.p[1] - g.n[1] * g.r * 0.75];
		const tap = (k) => Math.max(0, Math.sin(t * 2.2 + k)) * 2.2;
		const tg = {
			4: [-66, -36 - tap(1)],
			5: [seatL[0], seatL[1] - tap(2.4)],
			8: [seatR[0], seatR[1] - tap(4)]
		};
		for (let i = 4; i <= 10; i++) {
			const g = segs[i],
				T = tg[i] ? L2(fold(g, 6), tg[i], w) : fold(g, 6 + Math.sin(t * 1.6 + i) * 3);
			leg(hipIn(g), T, tg[i] ? 30 : 12, tg[i] && w > 0.6 ? C.AMB : null, i === 9);
		}

		/* body, tail to head */
		for (let i = 3; i < NSEG; i++) {
			const g = segs[i],
				r = g.r,
				hl = sp * 0.66,
				mach = false;
			ctx.save();
			ctx.translate(g.p[0], g.p[1]);
			ctx.rotate(Math.atan2(g.u[1], g.u[0]));
			ctx.scale(1, g.sg);
			if (!mach) {
				const wg = Math.sin(t * 1.3 + i * 0.9) * 1.6;
				poly(
					[
						[-hl * 0.3, r * 0.8],
						[hl * 0.3, r * 0.8],
						[-2, r + 5 + wg * 0.6]
					],
					'#a3154b',
					C.DARK,
					1.2
				);
			}
			poly(
				[
					[-hl, -r * 0.5],
					[-hl * 0.45, -r],
					[hl * 0.5, -r],
					[hl, -r * 0.55],
					[hl, r * 0.6],
					[hl * 0.4, r],
					[-hl * 0.5, r],
					[-hl, r * 0.55]
				],
				mach ? C.STEEL : C.FLESH,
				C.DARK,
				1.7
			);
			poly(
				[
					[-hl, -r * 0.5],
					[-hl * 0.45, -r],
					[hl * 0.5, -r],
					[hl, -r * 0.55],
					[hl * 0.92, -r * 0.34],
					[-hl * 0.92, -r * 0.3]
				],
				mach ? '#2a1326' : C.BELLY
			);
			poly(
				[
					[-hl * 0.94, r * 0.2],
					[hl * 0.96, r * 0.06],
					[hl, r * 0.6],
					[hl * 0.4, r],
					[-hl * 0.5, r],
					[-hl, r * 0.55]
				],
				mach ? C.STEEL2 : i % 2 ? '#ff5a36' : C.ORG
			);
			if (mach) {
				[-0.5, 0, 0.5].forEach((k) => line([hl * k, -r * 0.82], [hl * k, r * 0.9], C.BONE, 1.5));
				dot([-hl * 0.25, r * 0.5], 1.6, C.DARK);
				dot([hl * 0.25, r * 0.5], 1.6, C.DARK);
			} else {
				poly(
					[
						[-hl * 0.3, r * 0.6],
						[hl * 0.5, r * 0.46],
						[hl * 0.36, r * 0.8],
						[-hl * 0.36, r * 0.84]
					],
					C.AMB
				);
				const pulse = 0.5 + 0.5 * Math.sin(t * 2.6 - i * 0.75);
				dot([hl * 0.1, -r * 0.02], 2.1, C.DARK);
				dot([hl * 0.1, -r * 0.02], 1.25, tint, 6 * pulse * w);
			}
			if (!mach) {
				ctx.save();
				ctx.beginPath();
				[
					[-hl, -r * 0.5],
					[-hl * 0.45, -r],
					[hl * 0.5, -r],
					[hl, -r * 0.55],
					[hl, r * 0.6],
					[hl * 0.4, r],
					[-hl * 0.5, r],
					[-hl, r * 0.55]
				].forEach((q, k) => (k ? ctx.lineTo(q[0], q[1]) : ctx.moveTo(q[0], q[1])));
				ctx.closePath();
				ctx.clip();
				const R = (r + hl) * s;
				dither(
					cx + g.p[0] * s - R,
					cy + g.p[1] * s - R * 0.1,
					2 * R,
					R * 1.1,
					'#4a0d33',
					0.05,
					0.6,
					0.8,
					2
				);
				ctx.restore();
			}
			if (i === 3) {
				poly(
					[
						[-hl, -r * 0.5],
						[-hl * 0.45, -r],
						[-hl * 0.5, r],
						[-hl, r * 0.55]
					],
					C.BONE,
					C.DARK,
					1.2
				);
				[-0.6, -0.2, 0.2, 0.6].forEach((k) =>
					line([-hl * 0.72, r * k], [-hl * 0.3, r * k], C.DARK, 1.4)
				);
			}
			ctx.restore();
		}

		/* head: a creature's bone mask, upright so the face reads, with ^n^ glowing in its dark visor */
		{
			const g = segs[NSEG],
				bl = RM ? 1 : Math.sin(t * 0.7) > 0.985 ? 0 : 1;
			ctx.save();
			ctx.translate(g.p[0], g.p[1] + Math.sin(t * 1.3) * 1.2 * w);
			ctx.scale(1.2, 1.2);
			ctx.textAlign = 'center';
			ctx.textBaseline = 'alphabetic';
			ctx.lineJoin = 'round';
			[1, -1].forEach((sd) => {
				ctx.beginPath();
				ctx.moveTo(14 * sd, -17);
				ctx.quadraticCurveTo(
					(30 + Math.sin(t * 1.1 + sd) * 3) * sd,
					-34,
					(44 + Math.sin(t * 0.8 + sd) * 4) * sd,
					-26 + Math.cos(t * 0.9 + sd) * 3
				);
				ctx.strokeStyle = '#e6cdaa';
				ctx.lineWidth = 1.3;
				ctx.stroke();
			});
			const op = Math.sin(t * 2) * 0.9 * w;
			poly(
				[
					[-9, 18],
					[-4, 19],
					[-3 - op, 29]
				],
				C.BONE,
				C.DARK,
				1
			);
			poly(
				[
					[9, 18],
					[4, 19],
					[3 + op, 29]
				],
				C.BONE,
				C.DARK,
				1
			);
			poly(
				[
					[-23, -14],
					[-10, -21],
					[10, -21],
					[23, -14],
					[29, -1],
					[21, 13],
					[8, 20],
					[-8, 20],
					[-21, 13],
					[-29, -1]
				],
				C.BONE,
				C.DARK,
				1.7
			);
			poly(
				[
					[-5, -21],
					[5, -21],
					[3, -11],
					[-3, -11]
				],
				C.MAG
			);
			poly(
				[
					[-19, -10],
					[19, -10],
					[23, -1],
					[15, 10],
					[0, 13],
					[-15, 10],
					[-23, -1]
				],
				C.DARK
			);
			ctx.save();
			ctx.globalAlpha = 0.75 + 0.25 * w;
			ctx.shadowColor = C.AMB;
			ctx.shadowBlur = 4 + 5 * w;
			ctx.font = '800 15px ' + MONO;
			ctx.fillStyle = C.AMB;
			ctx.fillText(bl ? '^n^' : '-n-', Math.sin(t * 0.6) * 0.6 * w, 5);
			ctx.restore();
			ctx.restore();
		}

		if (!RM) draw();
	}
	whichBeat();
	draw();
	return () => {
		controller.abort();
		observer.disconnect();
		cancelAnimationFrame(raf);
		timers.forEach(clearTimeout);
	};
}
