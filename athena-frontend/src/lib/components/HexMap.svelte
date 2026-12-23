<script lang="ts">
	/**
	 * Blockout map: a finite pointy-top hex grid on a canvas, with sparse
	 * raised (height 1/2) hexes drawn as hexagonal prisms. Rows are drawn
	 * top-to-bottom, so a raised hex covers the tiles above it and is
	 * covered by the tiles below it. Placeholder mechs/NPCs are circles.
	 * Pan with left mouse drag, zoom with the wheel (anchored under cursor).
	 */

	type Camera = { x: number; y: number; zoom: number };
	type Side = 'mech' | 'npc';

	type Unit = {
		r: number;
		c: number;
		side: Side;
		name: string;
		you?: boolean;
		hp: { value: number; max: number };
		heat: { value: number; max: number };
	};

	const HEX_SIZE = 40; // hex radius in world px
	const MAP_ROWS = 10;
	const MAP_COLS = 14;
	const LIFT = HEX_SIZE * 0.5; // prism depth per height level
	const ZOOM_MIN = 0.2;
	const ZOOM_MAX = 8;
	const WHEEL_SENSITIVITY = 0.0015;

	const ROW_HEIGHT = 1.5 * HEX_SIZE;
	const COL_WIDTH = Math.sqrt(3) * HEX_SIZE;
	const UNIT_R = HEX_SIZE * 0.55; // placeholder token radius

	// Sparse elevation, keyed "row,col". A height-2 plateau with a
	// height-1 skirt, plus a lone height-1 ridge.
	const heights = new Map<string, number>([
		['2,5', 2],
		['3,4', 2],
		['3,5', 2],
		['2,4', 1],
		['2,6', 1],
		['3,3', 1],
		['4,4', 1],
		['4,5', 1],
		['7,8', 1],
		['7,9', 1]
	]);

	// NPC 3 sits near the top-right corner under an Aegis Shield: their
	// hex plus every adjacent hex (burst 1) is tinted.
	const SHIELD_CENTER = { r: 1, c: 12 };

	function adjacentTiles(r: number, c: number): { r: number; c: number }[] {
		const odd = Math.abs(r % 2) === 1;
		return odd
			? [
					{ r: r - 1, c },
					{ r: r - 1, c: c + 1 },
					{ r, c: c - 1 },
					{ r, c: c + 1 },
					{ r: r + 1, c },
					{ r: r + 1, c: c + 1 }
				]
			: [
					{ r: r - 1, c: c - 1 },
					{ r: r - 1, c },
					{ r, c: c - 1 },
					{ r, c: c + 1 },
					{ r: r + 1, c: c - 1 },
					{ r: r + 1, c }
				];
	}

	const shieldTiles = new Set(
		[SHIELD_CENTER, ...adjacentTiles(SHIELD_CENTER.r, SHIELD_CENTER.c)]
			.filter(({ r, c }) => r >= 0 && r < MAP_ROWS && c >= 0 && c < MAP_COLS)
			.map(({ r, c }) => `${r},${c}`)
	);

	// Placeholder units. mech 2 stands on the height-2 plateau; mech 3 is
	// the player's own mech (cyan). Mech hp/heat mirror the roster in
	// +page.svelte (map bars only).
	const units: Unit[] = [
		{
			r: 1,
			c: 2,
			side: 'mech',
			name: 'mech 1',
			hp: { value: 10, max: 12 },
			heat: { value: 0, max: 8 }
		},
		{
			r: 3,
			c: 5,
			side: 'mech',
			name: 'mech 2',
			hp: { value: 9, max: 12 },
			heat: { value: 2, max: 8 }
		},
		{
			r: 8,
			c: 3,
			side: 'mech',
			name: 'mech 3',
			you: true,
			hp: { value: 11, max: 12 },
			heat: { value: 1, max: 8 }
		},
		{
			r: 4,
			c: 9,
			side: 'npc',
			name: 'npc 1',
			hp: { value: 6, max: 10 },
			heat: { value: 1, max: 6 }
		},
		{
			r: 6,
			c: 1,
			side: 'npc',
			name: 'npc 2',
			hp: { value: 10, max: 14 },
			heat: { value: 3, max: 6 }
		},
		{
			r: 1,
			c: 12,
			side: 'npc',
			name: 'npc 3',
			hp: { value: 8, max: 10 },
			heat: { value: 0, max: 6 }
		}
	];

	let container: HTMLDivElement;
	let canvas: HTMLCanvasElement;

	let {
		onUnitClick,
		selectedName
	}: { onUnitClick?: (name: string) => void; selectedName?: string } = $props();

	// Camera is imperative state; draw() is called explicitly, not reactively.
	let cam: Camera = {
		x: (MAP_COLS * COL_WIDTH) / 2,
		y: (MAP_ROWS * ROW_HEIGHT) / 2,
		zoom: 1
	};
	let dragging = false;
	let last: { x: number; y: number } = { x: 0, y: 0 };
	let downAt: { x: number; y: number } | null = null;

	$effect(() => {
		const ro = new ResizeObserver(() => resize());
		ro.observe(container);
		return () => ro.disconnect();
	});

	// Selection arrives from outside (click), not via pan/zoom, so redraw
	// reactively whenever the selected unit prop changes.
	$effect(() => draw());

	function hexCenter(r: number, c: number): { x: number; y: number } {
		const odd = Math.abs(r % 2) === 1;
		return { x: c * COL_WIDTH + (odd ? COL_WIDTH / 2 : 0), y: r * ROW_HEIGHT };
	}

	function heightAt(r: number, c: number): number {
		return heights.get(`${r},${c}`) ?? 0;
	}

	function resize() {
		const dpr = window.devicePixelRatio || 1;
		canvas.width = Math.max(1, Math.round(container.clientWidth * dpr));
		canvas.height = Math.max(1, Math.round(container.clientHeight * dpr));
		draw();
	}

	function draw() {
		const ctx = canvas.getContext('2d');
		if (!ctx) return;
		const dpr = window.devicePixelRatio || 1;
		const w = canvas.width / dpr;
		const h = canvas.height / dpr;

		// Pull the theme straight from app.css tokens.
		const styles = getComputedStyle(canvas);
		const token = (name: string, fallback: string) =>
			styles.getPropertyValue(name).trim() || fallback;
		const bg = token('--bg', '#f4f3ee');
		const line = token('--line', '#dcd9cf');
		const lineSoft = token('--line-soft', '#ebe8e0');
		const panel = token('--panel', '#ffffff');
		const accent = token('--accent', '#0b7a3d');
		const down = token('--down', '#b3261e');
		const heat = token('--heat', '#4f94cd');
		const select = token('--select', '#00b8d4');
		const shield = token('--shield', '#f6d6d6');

		// Everything off-map is a flat void shade.
		ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
		ctx.fillStyle = lineSoft;
		ctx.fillRect(0, 0, w, h);

		// world -> screen: screen = (world - cam) * zoom + viewport/2
		ctx.setTransform(
			dpr * cam.zoom,
			0,
			0,
			dpr * cam.zoom,
			dpr * (w / 2 - cam.x * cam.zoom),
			dpr * (h / 2 - cam.y * cam.zoom)
		);
		ctx.lineWidth = 1 / cam.zoom; // constant 1px on screen

		// Only iterate hexes inside the visible world window, clamped to
		// the finite map.
		const halfW = w / 2 / cam.zoom;
		const halfH = h / 2 / cam.zoom;
		const rMin = Math.max(0, Math.floor((cam.y - halfH - HEX_SIZE) / ROW_HEIGHT) - 2);
		const rMax = Math.min(MAP_ROWS - 1, Math.ceil((cam.y + halfH + HEX_SIZE) / ROW_HEIGHT) + 2);
		const cMin = Math.max(0, Math.floor((cam.x - halfW - COL_WIDTH) / COL_WIDTH) - 2);
		const cMax = Math.min(MAP_COLS - 1, Math.ceil((cam.x + halfW + COL_WIDTH) / COL_WIDTH) + 2);

		for (let r = rMin; r <= rMax; r++) {
			// Flat tiles: fill + grid stroke.
			for (let c = cMin; c <= cMax; c++) {
				if (heightAt(r, c) > 0) continue;
				const { x, y } = hexCenter(r, c);
				fillHex(ctx, x, y, shieldTiles.has(`${r},${c}`) ? shield : bg);
				strokeHex(ctx, x, y, line);
			}
			// Prism walls: the base hexagon filled with the wall shade.
			for (let c = cMin; c <= cMax; c++) {
				const hgt = heightAt(r, c);
				if (hgt === 0) continue;
				const { x, y } = hexCenter(r, c);
				fillHex(ctx, x, y, line);
			}
			// Prism top faces, lifted by their height.
			for (let c = cMin; c <= cMax; c++) {
				const hgt = heightAt(r, c);
				if (hgt === 0) continue;
				const { x, y } = hexCenter(r, c);
				fillHex(ctx, x, y - hgt * LIFT, shieldTiles.has(`${r},${c}`) ? shield : panel);
				strokeHex(ctx, x, y - hgt * LIFT, line);
			}
		}

		// Units on top; a unit standing on a raised hex is lifted with it.
		// Mechs get a heat bar straddling the icon's top edge and an HP bar
		// on its bottom edge; NPCs are bare. The name sits across the lower
		// half of every icon, drawn over the icon itself.
		for (const u of units) {
			const { x, y } = hexCenter(u.r, u.c);
			const cy = y - heightAt(u.r, u.c) * LIFT;

			// Blue line tracing the inside edge of the selected unit's hex.
			if (u.name === selectedName) {
				ctx.beginPath();
				hexPath(ctx, x, cy, HEX_SIZE - 3);
				ctx.lineWidth = 2 / cam.zoom;
				ctx.strokeStyle = select;
				ctx.stroke();
			}

			ctx.beginPath();
			ctx.arc(x, cy, UNIT_R, 0, Math.PI * 2);
			// Own mech is cyan; other mechs green; NPCs red.
			ctx.fillStyle = u.you ? select : u.side === 'mech' ? accent : down;
			ctx.fill();
			ctx.lineWidth = 2 / cam.zoom;
			ctx.strokeStyle = panel;
			ctx.stroke();

			if (u.side === 'mech') {
				unitBar(ctx, x, cy - UNIT_R + 1, u.heat.value / u.heat.max, heat, line, lineSoft);
				unitBar(ctx, x, cy + UNIT_R - 1, u.hp.value / u.hp.max, down, line, lineSoft);
			}

			ctx.font = "11px 'Share Tech Mono', 'Courier New', monospace";
			ctx.textAlign = 'center';
			ctx.lineJoin = 'round';
			ctx.lineWidth = 3 / cam.zoom;
			ctx.strokeStyle = '#000000';
			ctx.strokeText(u.name, x, cy + UNIT_R * 0.5 + 6);
			ctx.fillStyle = '#ffffff';
			ctx.fillText(u.name, x, cy + UNIT_R * 0.5 + 6);
		}
	}

	function hexPath(ctx: CanvasRenderingContext2D, cx: number, cy: number, radius = HEX_SIZE) {
		for (let i = 0; i < 6; i++) {
			const angle = (Math.PI / 180) * (60 * i - 90);
			const px = cx + radius * Math.cos(angle);
			const py = cy + radius * Math.sin(angle);
			if (i === 0) ctx.moveTo(px, py);
			else ctx.lineTo(px, py);
		}
		ctx.closePath();
	}

	function fillHex(ctx: CanvasRenderingContext2D, cx: number, cy: number, color: string) {
		ctx.beginPath();
		hexPath(ctx, cx, cy);
		ctx.fillStyle = color;
		ctx.fill();
	}

	function strokeHex(ctx: CanvasRenderingContext2D, cx: number, cy: number, color: string) {
		ctx.beginPath();
		hexPath(ctx, cx, cy);
		ctx.strokeStyle = color;
		ctx.stroke();
	}

	// Small horizontal bar drawn over a unit icon.
	function unitBar(
		ctx: CanvasRenderingContext2D,
		cx: number,
		cy: number,
		frac: number,
		fill: string,
		edge: string,
		track: string
	) {
		const w = 46;
		const h = 5;
		const x = cx - w / 2;
		const y = cy - h / 2;
		ctx.fillStyle = track;
		ctx.fillRect(x, y, w, h);
		if (frac > 0) {
			ctx.fillStyle = fill;
			ctx.fillRect(x, y, w * Math.min(frac, 1), h);
		}
		ctx.lineWidth = 1 / cam.zoom;
		ctx.strokeStyle = edge;
		ctx.strokeRect(x, y, w, h);
	}

	function onDown(e: MouseEvent) {
		if (e.button !== 0) return;
		dragging = true;
		downAt = { x: e.clientX, y: e.clientY };
		last = downAt;
		canvas.style.cursor = 'grabbing';
	}

	function onMove(e: MouseEvent) {
		if (dragging) {
			cam.x -= (e.clientX - last.x) / cam.zoom;
			cam.y -= (e.clientY - last.y) / cam.zoom;
			last = { x: e.clientX, y: e.clientY };
			draw();
		} else {
			canvas.style.cursor = unitAt(e.clientX, e.clientY) ? 'pointer' : 'grab';
		}
	}

	function onUp(e: MouseEvent) {
		if (!dragging) return;
		dragging = false;
		// A release without movement counts as a click.
		if (downAt && Math.hypot(e.clientX - downAt.x, e.clientY - downAt.y) < 4) {
			const hit = unitAt(e.clientX, e.clientY);
			if (hit) onUnitClick?.(hit.name);
		}
		downAt = null;
		canvas.style.cursor = unitAt(e.clientX, e.clientY) ? 'pointer' : 'grab';
	}

	// Unit token under a screen point, if any (later entries draw on top).
	function unitAt(clientX: number, clientY: number): Unit | null {
		const rect = canvas.getBoundingClientRect();
		const wx = cam.x + (clientX - rect.left - rect.width / 2) / cam.zoom;
		const wy = cam.y + (clientY - rect.top - rect.height / 2) / cam.zoom;
		for (let i = units.length - 1; i >= 0; i--) {
			const u = units[i];
			const { x, y } = hexCenter(u.r, u.c);
			const cy = y - heightAt(u.r, u.c) * LIFT;
			const dx = wx - x;
			const dy = wy - cy;
			if (dx * dx + dy * dy <= UNIT_R * UNIT_R) return u;
		}
		return null;
	}

	// Wheel must be non-passive so preventDefault() works; bind manually.
	function wheel(node: HTMLElement) {
		const handler = (e: WheelEvent) => {
			e.preventDefault();
			const rect = canvas.getBoundingClientRect();
			const mx = e.clientX - rect.left - rect.width / 2;
			const my = e.clientY - rect.top - rect.height / 2;
			const factor = Math.exp(-e.deltaY * WHEEL_SENSITIVITY);
			const zoom = Math.min(Math.max(cam.zoom * factor, ZOOM_MIN), ZOOM_MAX);
			// Keep the world point under the cursor fixed while zooming.
			cam.x += mx / cam.zoom - mx / zoom;
			cam.y += my / cam.zoom - my / zoom;
			cam.zoom = zoom;
			draw();
		};
		node.addEventListener('wheel', handler, { passive: false });
		return { destroy: () => node.removeEventListener('wheel', handler) };
	}
</script>

<div class="hexmap" bind:this={container}>
	<canvas bind:this={canvas} use:wheel onmousedown={onDown}></canvas>
</div>

<svelte:window onmousemove={onMove} onmouseup={onUp} />

<style>
	.hexmap {
		position: relative;
		width: 100%;
		height: 100%;
		overflow: hidden;
	}

	canvas {
		display: block;
		width: 100%;
		height: 100%;
		cursor: grab;
	}
</style>
