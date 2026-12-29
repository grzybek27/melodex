// Granie listy bez przerw: dwa elementy audio na zmianę, z płynnym przejściem między utworami. Żyje tylko tak długo, jak okno z listy, które je otworzyło.
// Zasady odsłuchu są te same co wszędzie: demo bez pełnego dostępu i wersje bez niepożądanych treści. Zdarzenie: change.
import { api } from './api.js';
import { mutedIn, prepareClean, Refused } from './clean.js';
import { playsDemo, prepareDemo } from './demo.js';
import { player } from './player.js';

const AHEAD = 20;        // s przed końcem przygotowujemy następny utwór
const TICK_MS = 100;
const JOIN = 0.12;       // s; „bez przejścia” zaczyna następny utwór tuż przed końcem, bo start też chwilę trwa
const SKIP_FADE = 0.4;   // s; przejście po kliknięciu „Następny”
const SILENCE = 'data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAIA+AAACABAAZGF0YQAAAAA=';

const curve = (up) => Float32Array.from({ length: 33 }, (_, i) => (up ? Math.sin : Math.cos)((i / 32) * Math.PI / 2)); // równa głośność w środku przejścia
const UP = curve(true), DOWN = curve(false);

export class Gapless extends EventTarget {
  constructor(tracks, { fade = 6, repeat = false } = {}) {
    super();
    Object.assign(this, { tracks, fade, repeat, at: -1, playing: false, waiting: false, message: '', skipped: new Set(), _seq: 0, _next: null });
    const AC = window.AudioContext || window.webkitAudioContext;
    this.ctx = AC ? new AC() : null;
    this.out = this.ctx?.createGain();
    this.out?.connect(this.ctx.destination);
    this.decks = [this._deck(), this._deck()];
    this.on = 0; // który element gra
    this._volume();
    this._onVolume = () => this._volume();
    this._onPlayer = () => { if (player.active) this.pause(); };
    player.addEventListener('volume', this._onVolume);
    player.addEventListener('state', this._onPlayer);
    this._timer = setInterval(() => this._tick(), TICK_MS);
  }

  _deck() {
    const audio = new Audio(), gain = this.ctx?.createGain();
    audio.preload = 'auto';
    if (gain) this.ctx.createMediaElementSource(audio).connect(gain).connect(this.out);
    const deck = { audio, gain, index: -1 };
    audio.addEventListener('ended', () => { if (deck === this.deck && this.playing) this._advance(true); });
    audio.addEventListener('error', () => { if (audio.src && deck.index >= 0) this._broken(deck); });
    for (const e of ['playing', 'waiting', 'loadedmetadata']) audio.addEventListener(e, () => { if (deck === this.deck) this._changed(); });
    return deck;
  }

  get deck() { return this.decks[this.on]; }
  get spare() { return this.decks[1 - this.on]; }
  get current() { return this.tracks[this.at] || null; }
  get time() { return this.deck.audio.currentTime || 0; }
  get duration() { const d = this.deck.audio.duration; return Number.isFinite(d) ? d : 0; }
  /** Numer następnego utworu, który da się zagrać; -1 = koniec. */
  following(from = this.at) {
    for (let n = 1; n <= this.tracks.length; n++) {
      const i = from + n;
      if (i >= this.tracks.length && !this.repeat) return -1;
      if (!this.skipped.has(this.tracks[i % this.tracks.length].id)) return i % this.tracks.length;
    }
    return -1;
  }
  previous() {
    for (let i = this.at - 1; i >= 0; i--) if (!this.skipped.has(this.tracks[i].id)) return i;
    return this.at;
  }

  _changed() { this.dispatchEvent(new Event('change')); }
  _volume() { if (this.out) this.out.gain.value = player.audio.muted ? 0 : player.audio.volume; else for (const d of this.decks) d.audio.volume = player.audio.muted ? 0 : player.audio.volume; }

  /** Wywołaj z kliknięcia: przeglądarka telefonu pozwala potem grać z kodu tylko elementom uruchomionym w trakcie gestu. */
  async start(index = 0) {
    player.pause();
    this.ctx?.resume().catch(() => {});
    if (!this._unlocked) {
      this._unlocked = true;
      for (const d of this.decks) { d.audio.src = SILENCE; d.audio.play().catch(() => {}); }
    }
    await this.go(index);
  }

  async _source(t) {
    const gone = () => this._closed, kinds = mutedIn(t), clean = kinds.length ? kinds : null, demo = playsDemo(t);
    const ready = demo ? await prepareDemo(t, gone, clean) : clean ? await prepareClean(t, gone, clean) : {};
    return ready && { src: ready.src || api.streamSrc(t), demo };
  }

  /** Wczytuje utwór do wolnego elementu. Obietnica jest wspólna, więc przygotowany z wyprzedzeniem nie wczytuje się drugi raz. */
  _prepare(index) {
    if (this._next?.index === index) return this._next.ready;
    const deck = this.spare, mine = { index };
    this._next = mine;
    deck.index = -1;
    deck.audio.pause();
    mine.ready = this._source(this.tracks[index]).then((s) => {
      if (!s || this._next !== mine) return false;
      deck.audio.src = s.src;
      deck.index = index;
      mine.demo = s.demo;
      return true;
    }).catch((e) => {
      if (this._next !== mine) return false;
      this._next = null;
      this._skip(index, e instanceof Refused ? 'nie ma jeszcze wersji bez niepożądanych treści' : 'nie dało się go wczytać');
      return null;
    });
    return mine.ready;
  }
  _skip(index, why) {
    const t = this.tracks[index];
    this.skipped.add(t.id);
    this.message = `Pominięto „${t.title}”: ${why}.`;
    this._changed();
  }
  _broken(deck) {
    const { index } = deck;
    deck.index = -1;
    this._skip(index, 'nie dało się go wczytać');
    if (deck === this.deck) this._advance(true); else this._next = null;
  }

  /** Przechodzi do utworu `index`; `fade` w sekundach. */
  async go(index, fade = SKIP_FADE) {
    const my = ++this._seq;
    this.waiting = true;
    this._changed();
    let ready;
    while ((ready = await this._prepare(index)) === null) { // null: tego nie da się zagrać, więc próbujemy następnego
      if (my !== this._seq) return;
      index = this.following(index);
      if (index < 0) { this._finish(); return; }
    }
    if (!ready || my !== this._seq) return;
    const old = this.deck, deck = this.spare, { demo } = this._next, wasPlaying = !old.audio.paused && old.index >= 0;
    this._next = null;
    this.on = 1 - this.on;
    this.at = index;
    this.playing = true;
    this.waiting = false;
    const seconds = wasPlaying ? fade : 0;
    this._ramp(deck, seconds, true);
    this._ramp(old, seconds, false);
    clearTimeout(old.stop);
    clearTimeout(deck.stop);
    if (wasPlaying) old.stop = setTimeout(() => { if (old !== this.deck) old.audio.pause(); }, seconds * 1000 + 50);
    this._media();
    this._changed();
    try { await deck.audio.play(); } catch (e) {
      if (my !== this._seq || e.name === 'AbortError') return;
      this.playing = false;
      this.message = 'Przeglądarka zatrzymała odtwarzanie. Naciśnij „Odtwórz”.';
      this._changed();
      return;
    }
    api.play(this.tracks[index].id, demo);
  }

  _ramp(deck, seconds, up) {
    if (!deck.gain) return;
    const g = deck.gain.gain, now = this.ctx.currentTime, from = g.value; // utwór mógł nie dojść jeszcze do pełnej głośności
    g.cancelScheduledValues(0);
    if (seconds > 0) g.setValueCurveAtTime(up ? UP : DOWN.map((v) => v * from), now, seconds); else g.setValueAtTime(up ? 1 : 0, now);
  }

  _advance(ended = false) {
    const next = this.following();
    if (next < 0) { if (ended) this._finish(); return; }
    // Krótki utwór albo demo: przejście nie może zająć więcej niż połowy.
    this.go(next, ended ? 0 : Math.min(this.fade, this.duration / 2));
  }
  _finish() {
    this.playing = this.waiting = false;
    if (this.at >= 0) this.message ||= 'To był ostatni utwór.';
    this._changed();
  }

  _tick() {
    if (!this.playing || this.waiting || !this.duration || this.deck.audio.paused) return;
    const left = this.duration - this.time, next = this.following();
    this.dispatchEvent(new Event('time'));
    if (next < 0) return;
    if (left < AHEAD + this.fade && this.spare.audio.paused) this._prepare(next); // drugi element może jeszcze ściszać poprzedni utwór
    if (left <= Math.max(JOIN, Math.min(this.fade, this.duration / 2)) && this._next?.demo !== undefined) this._advance();
  }

  pause() {
    if (!this.playing && !this.waiting) return;
    this._seq++;
    this.playing = this.waiting = false;
    for (const d of this.decks) d.audio.pause();
    this._media();
    this._changed();
  }
  async resume() {
    if (this.playing) return;
    this.message = '';
    if (this.at < 0 || this.deck.index < 0 || this.deck.audio.ended) { await this.start(Math.max(0, this.deck.audio.ended ? this.following() : this.at)); return; }
    player.pause();
    this.ctx?.resume().catch(() => {});
    this.playing = true;
    this._ramp(this.deck, 0, true); // przerwane w środku przejścia
    this._changed();
    await this.deck.audio.play().catch(() => { this.playing = false; this._changed(); });
    this._media();
  }
  toggle() { if (this.playing || this.waiting) this.pause(); else this.resume(); }
  seek(sec) { if (this.duration) { this.deck.audio.currentTime = Math.max(0, Math.min(sec, this.duration - 0.2)); this._changed(); } }

  /** Nowa kolejność; grający utwór gra dalej. */
  reorder(tracks) {
    const now = this.current;
    this.tracks = tracks;
    this.at = now ? tracks.indexOf(now) : -1;
    this._next = null;
    this._changed();
  }
  setRepeat(on) { this.repeat = on; this._changed(); }

  _media() {
    const ms = navigator.mediaSession, t = this.current;
    if (!ms || !t || typeof MediaMetadata === 'undefined') return;
    const set = (a, fn) => { try { ms.setActionHandler(a, fn); } catch { /* nieobsługiwane */ } };
    ms.metadata = new MediaMetadata({ title: t.title, artist: t.artist, album: t.album || '' });
    ms.playbackState = this.playing ? 'playing' : 'paused';
    set('play', () => this.resume());
    set('pause', () => this.pause());
    set('nexttrack', () => { const n = this.following(); if (n >= 0) this.go(n); });
    set('previoustrack', () => this.go(this.previous()));
    set('seekto', (d) => this.seek(d.seekTime));
  }

  destroy() {
    this._closed = true;
    this.pause();
    this._seq++;
    clearInterval(this._timer);
    player.removeEventListener('volume', this._onVolume);
    player.removeEventListener('state', this._onPlayer);
    for (const d of this.decks) { clearTimeout(d.stop); d.index = -1; d.audio.removeAttribute('src'); d.audio.load(); }
    this.ctx?.close().catch(() => {});
    for (const a of ['nexttrack', 'previoustrack']) { try { navigator.mediaSession?.setActionHandler(a, null); } catch { /* */ } }
    player._setupMediaSession();
  }
}
