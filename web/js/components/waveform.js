// Pasek przewijania jako waveform (<canvas>). Odtworzona część w kolorze akcentu, klik/przeciągnięcie przewija.
// Gdy brak danych (ładowanie / błąd), rysuje zwykły cienki pasek postępu.
import { fmtTime, clamp } from '../util.js';
import { canvasColors } from '../theme.js';
import { showTip, hideTip } from './toast.js';

export class Waveform {
  /** @param {HTMLElement} host element z <canvas> w środku; onSeek(sekundy) */
  constructor(host, { onSeek }) {
    this.host = host;
    this.canvas = host.querySelector('canvas');
    this.ctx = this.canvas.getContext('2d');
    this.peaks = null;
    this.range = null;
    this.loop = null;
    this.time = 0;
    this.duration = 0;
    this.hoverX = null;
    this.dragging = false;
    this.onSeek = onSeek;

    new ResizeObserver(() => this._resize()).observe(host);
    this.canvas.addEventListener('melodex:theme', () => this.draw());
    host.addEventListener('pointerdown', (e) => {
      if (!this.duration || e.button !== 0) return;
      this.dragging = true;
      host.setPointerCapture(e.pointerId);
      this._dragTo(e);
    });
    host.addEventListener('pointermove', (e) => {
      const r = host.getBoundingClientRect();
      this.hoverX = clamp(e.clientX - r.left, 0, r.width);
      if (this.dragging) this._dragTo(e);
      if (this.duration) showTip(e.clientX, r.top, fmtTime((this.hoverX / r.width) * this.duration));
      this.draw();
    });
    const end = (e) => {
      if (this.dragging) {
        this.dragging = false;
        this.onSeek(this._xToTime(e.clientX));
      }
    };
    host.addEventListener('pointerup', end);
    host.addEventListener('pointercancel', () => { this.dragging = false; });
    host.addEventListener('pointerleave', () => { this.hoverX = null; hideTip(); this.draw(); });
    host.addEventListener('keydown', (e) => {
      if (!this.duration) return;
      const step = { ArrowLeft: -5, ArrowRight: 5, PageDown: -30, PageUp: 30 }[e.key];
      if (step != null) { e.preventDefault(); e.stopPropagation(); this.onSeek(this.time + step); }
      if (e.key === 'Home') { e.preventDefault(); this.onSeek(0); }
      if (e.key === 'End') { e.preventDefault(); this.onSeek(this.duration - 1); }
    });
  }

  _xToTime(clientX) {
    const r = this.host.getBoundingClientRect();
    return (clamp(clientX - r.left, 0, r.width) / r.width) * this.duration;
  }

  _dragTo(e) {
    this.time = this._xToTime(e.clientX);
    this.draw();
  }

  setPeaks(peaks) {
    this.peaks = Array.isArray(peaks) && peaks.length ? peaks : null;
    this._cache = null;
    this.draw();
  }

  /** Zaznacza fragment {start, duration} w sekundach; null usuwa zaznaczenie. */
  setRange(range) {
    this.range = range;
    this.draw();
  }

  /** Pętla: osobno od fragmentu demo i przed nim. */
  setLoop(range) {
    this.loop = range;
    this.draw();
  }

  _drawRange() {
    const range = this.loop || this.range;
    if (!range || !this.duration) return;
    const { ctx, w, h } = this;
    const a = clamp(range.start / this.duration, 0, 1) * w;
    const b = clamp((range.start + range.duration) / this.duration, 0, 1) * w;
    const color = canvasColors();
    ctx.fillStyle = color.range;
    ctx.fillRect(a, 0, b - a, h);
    ctx.fillStyle = color.to;
    ctx.fillRect(a, 0, 2, h);
    ctx.fillRect(Math.max(a, b - 2), 0, 2, h);
  }

  setTime(time, duration) {
    if (this.dragging) return;
    this.time = time;
    this.duration = duration;
    this.host.setAttribute('aria-valuemax', String(Math.round(duration)));
    this.host.setAttribute('aria-valuenow', String(Math.round(time)));
    this.host.setAttribute('aria-valuetext', `${fmtTime(time)} z ${fmtTime(duration)}`);
    this.draw();
  }

  _resize() {
    const dpr = Math.min(devicePixelRatio || 1, 2);
    const { width, height } = this.host.getBoundingClientRect();
    this.w = width; this.h = height;
    this.canvas.width = Math.max(1, Math.round(width * dpr));
    this.canvas.height = Math.max(1, Math.round(height * dpr));
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this._cache = null;
    this.draw();
  }

  /** Przeskalowanie 200 szczytów do liczby słupków mieszczących się w szerokości (max w oknie). */
  _bars() {
    const n = Math.max(10, Math.floor(this.w / 3));
    if (this._cache && this._cache.n === n) return this._cache.v;
    const p = this.peaks, out = new Array(n);
    for (let i = 0; i < n; i++) {
      const a = Math.floor((i / n) * p.length), b = Math.max(a + 1, Math.floor(((i + 1) / n) * p.length));
      let m = 0;
      for (let j = a; j < b; j++) m = Math.max(m, p[j] || 0);
      out[i] = m;
    }
    this._cache = { n, v: out };
    return out;
  }

  draw() {
    const { ctx, w, h } = this;
    if (!w || !h) return;
    ctx.clearRect(0, 0, w, h);
    this._drawRange();
    const prog = this.duration ? clamp(this.time / this.duration, 0, 1) : 0;
    const px = prog * w;
    const { from, to, rest, hover } = canvasColors();
    const grad = ctx.createLinearGradient(0, 0, w, 0);
    grad.addColorStop(0, from);
    grad.addColorStop(1, to);

    if (!this.peaks) {
      const y = h / 2 - 2;
      ctx.fillStyle = rest;
      roundRect(ctx, 0, y, w, 4, 2); ctx.fill();
      if (this.hoverX != null) { ctx.fillStyle = hover; roundRect(ctx, 0, y, this.hoverX, 4, 2); ctx.fill(); }
      ctx.fillStyle = grad;
      roundRect(ctx, 0, y, px, 4, 2); ctx.fill();
      return;
    }

    const bars = this._bars();
    const step = w / bars.length;
    const bw = Math.max(1, step - 1);
    const mid = h / 2;
    for (let i = 0; i < bars.length; i++) {
      const x = i * step;
      const bh = Math.max(2, bars[i] * (h - 2));
      ctx.fillStyle = x + bw <= px ? grad : this.hoverX != null && x <= this.hoverX ? hover : rest;
      roundRect(ctx, x, mid - bh / 2, bw, bh, Math.min(1, bw / 2));
      ctx.fill();
    }
  }
}

function roundRect(ctx, x, y, w, h, r) {
  ctx.beginPath();
  if (w <= 0) return;
  if (ctx.roundRect) ctx.roundRect(x, y, w, h, r);
  else ctx.rect(x, y, w, h);
}
