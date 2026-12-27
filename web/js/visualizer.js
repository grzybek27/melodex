// Spektrum na żywo z Web Audio AnalyserNode. Jedna pętla requestAnimationFrame dla wszystkich płócien;
// pauza, gdy karta jest ukryta albo nic nie gra; przy prefers-reduced-motion rzadkie, wygładzone klatki.
import { player } from './player.js';
import { reducedMotion } from './util.js';
import { canvasColors } from './theme.js';

const active = new Set();
let raf = 0;
let freq = null;
let lastFrame = 0;

/**
 * Tworzy wizualizer na <canvas>.
 * mode: 'bars' | 'radial' | 'mini'; anchor(): {x, y, r} — środek i promień dla trybu radial.
 */
export function createVisualizer(canvas, { mode = 'bars', bars = 64, anchor, fill = false } = {}) {
  const v = {
    canvas, ctx: canvas.getContext('2d'), mode, bars, anchor, fill,
    levels: new Float32Array(Math.max(bars, 96)),
    setMode(m) { v.mode = m; },
    start() { active.add(v); resize(v); kick(); },
    stop() { active.delete(v); v.ctx.clearRect(0, 0, canvas.width, canvas.height); },
  };
  v.ro = new ResizeObserver(() => resize(v));
  v.ro.observe(canvas);
  canvas.addEventListener('melodex:theme', () => { if (active.has(v)) drawOne(v); });
  v.destroy = () => { v.stop(); v.ro.disconnect(); };
  return v;
}

function resize(v) {
  const dpr = Math.min(devicePixelRatio || 1, 2);
  const r = v.canvas.getBoundingClientRect();
  v.w = r.width; v.h = r.height;
  v.canvas.width = Math.max(1, Math.round(r.width * dpr));
  v.canvas.height = Math.max(1, Math.round(r.height * dpr));
  v.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  if (active.has(v)) drawOne(v); // bez odsłuchu płótno zostaje puste
}

export function kick() {
  if (!raf && active.size && !document.hidden) raf = requestAnimationFrame(loop);
}
document.addEventListener('visibilitychange', () => { if (document.hidden) { cancelAnimationFrame(raf); raf = 0; } else kick(); });
player.addEventListener('state', kick);

function loop(ts) {
  raf = 0;
  if (document.hidden || !active.size) return;
  const slow = reducedMotion();
  if (!slow || ts - lastFrame > 250) {
    lastFrame = ts;
    sample();
    let anyMoving = false;
    for (const v of active) anyMoving = drawOne(v) || anyMoving;
    // Gdy nic nie gra i słupki opadły do zera, zatrzymujemy pętlę (oszczędność CPU/baterii).
    if (!player.playing && !anyMoving) return;
  }
  raf = requestAnimationFrame(loop);
}

function sample() {
  const an = player.analyser;
  if (!an || !player.playing) { freq = null; return; }
  if (!freq || freq.length !== an.frequencyBinCount) freq = new Uint8Array(an.frequencyBinCount);
  an.getByteFrequencyData(freq);
}

/** Logarytmiczne pasma od ~40 Hz do ~16 kHz, wartości 0..1 z wygładzaniem opadania. */
function bandLevels(v, n) {
  const out = v.levels;
  const slow = reducedMotion();
  const an = player.analyser;
  let moving = false;
  for (let i = 0; i < n; i++) {
    let target = 0;
    if (freq && an) {
      const nyq = an.context.sampleRate / 2;
      const f0 = 40 * Math.pow(16000 / 40, i / n), f1 = 40 * Math.pow(16000 / 40, (i + 1) / n);
      const a = Math.floor((f0 / nyq) * freq.length), b = Math.max(a + 1, Math.ceil((f1 / nyq) * freq.length));
      let m = 0;
      for (let j = a; j < b && j < freq.length; j++) m = Math.max(m, freq[j]);
      target = Math.pow(m / 255, 1.6) * 0.9; // 10% zapasu od góry
    }
    const k = target > out[i] ? (slow ? 0.5 : 0.6) : (slow ? 0.3 : 0.12);
    out[i] += (target - out[i]) * k;
    if (out[i] > 0.004) moving = true; else out[i] = 0;
  }
  return moving;
}

function gradient(ctx, x0, y0, x1, y1) {
  const g = ctx.createLinearGradient(x0, y0, x1, y1);
  const { from, to } = canvasColors();
  g.addColorStop(0, from);
  g.addColorStop(1, to);
  return g;
}

function drawOne(v) {
  const { ctx, w, h } = v;
  if (!w || !h) return false;
  ctx.clearRect(0, 0, w, h);
  if (v.mode === 'mini') return drawMini(v);
  if (v.mode === 'radial') return drawRadial(v);
  return drawBars(v);
}

function drawMini(v) {
  const { ctx, w, h } = v;
  const n = 5;
  const moving = bandLevels(v, n);
  const bw = w / n - 2;
  ctx.fillStyle = gradient(ctx, 0, h, 0, 0);
  for (let i = 0; i < n; i++) {
    const bh = Math.max(2, v.levels[i] * h);
    ctx.beginPath();
    ctx.roundRect ? ctx.roundRect(i * (bw + 2), h - bh, bw, bh, 1) : ctx.rect(i * (bw + 2), h - bh, bw, bh);
    ctx.fill();
  }
  return moving;
}

function drawBars(v) {
  const { ctx, w, h } = v;
  const n = Math.min(v.bars, Math.max(24, Math.floor(w / 14)));
  const moving = bandLevels(v, n);
  const gap = 4;
  const bw = (w - gap * (n - 1)) / n;
  const base = h - 8;
  // Słupki kończą się pod tekstem (tytuł, wykonawca, linia techniczna), żeby go nie zasłaniać.
  const a = v.anchor?.();
  const room = a && Number.isFinite(a.textBottom) ? base - a.textBottom - 16 : h * 0.3;
  const maxH = v.fill ? h - 10 : Math.max(32, Math.min(h * 0.3, room));
  ctx.fillStyle = gradient(ctx, 0, 0, w, 0);
  for (let i = 0; i < n; i++) {
    const bh = Math.max(3, v.levels[i] * maxH);
    const x = i * (bw + gap);
    ctx.globalAlpha = 0.6;
    ctx.beginPath();
    ctx.roundRect ? ctx.roundRect(x, base - bh, bw, bh, [4, 4, 0, 0]) : ctx.rect(x, base - bh, bw, bh);
    ctx.fill();
  }
  ctx.globalAlpha = 1;
  return moving;
}

function drawRadial(v) {
  const { ctx, w, h } = v;
  const n = 96;
  const { light } = canvasColors();
  const moving = bandLevels(v, n);
  const a = v.anchor?.() || { x: w / 2, y: h / 2, r: Math.min(w, h) * 0.2 };
  const inner = a.r + 14;
  const maxL = Math.min(w, h) * 0.16;
  ctx.lineCap = 'round';
  ctx.lineWidth = Math.max(2, (2 * Math.PI * inner) / n - 3);
  for (let i = 0; i < n; i++) {
    // Lustrzane odbicie: bas u góry, symetrycznie na obie strony.
    const lvl = v.levels[i < n / 2 ? i * 2 : (n - 1 - i) * 2];
    const ang = (i / n) * Math.PI * 2 - Math.PI / 2;
    const len = 3 + lvl * maxL;
    const cos = Math.cos(ang), sin = Math.sin(ang);
    ctx.strokeStyle = `hsl(${262 - (i < n / 2 ? i : n - i) * 2.2} 85% ${light})`;
    ctx.globalAlpha = 0.5 + lvl * 0.5;
    ctx.beginPath();
    ctx.moveTo(a.x + cos * inner, a.y + sin * inner);
    ctx.lineTo(a.x + cos * (inner + len), a.y + sin * (inner + len));
    ctx.stroke();
  }
  ctx.globalAlpha = 1;
  return moving;
}
