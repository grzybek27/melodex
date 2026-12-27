// Odsłuch pojedynczego utworu: jeden wspólny <audio> + Web Audio AnalyserNode (wizualizer) + Media Session.
// Bez kolejki: start innego utworu zastępuje poprzedni. Zdarzenia: track, state, time, volume, error, demo (znany fragment).
import { api } from './api.js';
import { playsDemo, prepareDemo } from './demo.js';
import { store, clamp } from './util.js';

const MP3_IN_MP4 = 'audio/mp4; codecs="mp3"';

class Player extends EventTarget {
  constructor() {
    super();
    this.audio = new Audio();
    this.audio.preload = 'auto';
    this.current = null;
    this.ctx = null;
    this.analyser = null;
    this._startAt = 0;
    this.demo = false; // gra demo, więc `time` liczy się od początku fragmentu
    this.preparing = false; // serwer dopiero przygotowuje demo
    this._canExact = Boolean(this.audio.canPlayType(MP3_IN_MP4));
    this._exact = false; // gra MP3 z dokładnym spisem ramek
    this._seq = 0; // rośnie przy każdym starcie i anulowaniu

    const a = this.audio;
    const vol = Number(store.get('volume', 0.8));
    a.volume = Number.isFinite(vol) ? clamp(vol, 0, 1) : 0.8;
    a.muted = store.get('muted', false) === true;

    const emit = (n, detail) => this.dispatchEvent(new CustomEvent(n, { detail }));
    this.emit = emit;
    for (const ev of ['play', 'pause', 'waiting', 'playing', 'ended']) a.addEventListener(ev, () => { emit('state'); this._media(); });
    a.addEventListener('timeupdate', () => { emit('time'); this._positionState(); });
    a.addEventListener('durationchange', () => emit('time'));
    a.addEventListener('volumechange', () => { store.set('volume', a.volume); store.set('muted', a.muted); emit('volume'); });
    a.addEventListener('loadedmetadata', () => {
      if (this._startAt) { a.currentTime = Math.min(this._startAt, Math.max(0, a.duration - 1)); this._startAt = 0; }
    });
    a.addEventListener('error', () => {
      const t = this.current;
      if (!t || !a.src) return;
      if (this._exact) { // przeglądarka jednak nie radzi sobie ze spisem ramek: ten sam utwór wprost z pliku
        this._exact = this._canExact = false;
        this._startAt = this._startAt || a.currentTime;
        a.src = api.streamSrc(t);
        this.resume();
        return;
      }
      emit('state');
      emit('error', { message: `Nie można odtworzyć: ${t.artist} – ${t.title}`, track: t });
    });
    this._setupMediaSession();
  }

  get playing() { return !this.audio.paused && !this.audio.ended && !this.audio.error; }
  /** Gra albo zaraz zacznie. */
  get active() { return this.playing || this.preparing; }
  get time() { return this.audio.currentTime || 0; }
  get duration() {
    const d = this.audio.duration;
    return Number.isFinite(d) && d > 0 ? d : this.current?.duration || 0;
  }

  /** Odtwarza utwór od początku albo od sekundy `at`. */
  async playTrack(t, at = 0) {
    const my = ++this._seq;
    this.current = t;
    this._startAt = at;
    this.demo = playsDemo(t);
    this.preparing = this.demo;
    let src;
    if (this.demo) {
      this._unload();
      this.emit('track', t);
      this._ensureGraph();
      this.ctx?.resume().catch(() => {}); // jeszcze w trakcie gestu użytkownika
      try {
        const demo = await prepareDemo(t, () => my !== this._seq);
        if (!demo) return;
        src = demo.src;
        this.emit('demo', { id: t.id, info: demo.info });
      } catch (e) {
        if (my !== this._seq) return;
        this.stop();
        this.emit('error', { message: `${t.artist} – ${t.title}: ${e.message}`, track: t });
        return;
      }
      this.preparing = false;
    }
    this._exact = !src && t.format === 'mp3' && this._canExact;
    this.audio.src = src || api.streamSrc(t, this._exact);
    this.emit('track', t);
    api.play(t.id); // jeden POST na start utworu
    await this.resume();
  }

  /** Bez tego „odtwórz” w czasie przygotowywania dema puściłoby poprzedni utwór. */
  _unload() {
    this.audio.pause();
    this.audio.removeAttribute('src');
    this.audio.load();
  }

  /** Zatrzymuje i zapomina utwór. */
  stop() {
    this._seq++;
    this.preparing = false;
    this.current = null;
    this._unload();
    this.emit('track', null);
  }

  async toggle() {
    if (!this.current) return;
    if (this.preparing) { this.stop(); return; }
    // Po błędzie (np. chwilowy brak sieci) element audio trzeba załadować od nowa.
    if (this.audio.error) { await this.playTrack(this.current); return; }
    if (this.audio.paused) await this.resume(); else this.audio.pause();
  }

  async resume() {
    if (!this.current) return;
    this._ensureGraph();
    try { await this.ctx?.resume(); } catch { /* */ }
    try { await this.audio.play(); } catch (e) {
      if (e.name === 'NotAllowedError') this.emit('error', { message: 'Przeglądarka zablokowała odtwarzanie — kliknij ▶ jeszcze raz.' });
    }
  }

  pause() { if (this.preparing) this.stop(); else this.audio.pause(); }

  seek(sec) {
    if (!this.current) return;
    const d = this.duration;
    this.audio.currentTime = clamp(sec, 0, d ? d - 0.05 : Math.max(0, sec));
    this.emit('time');
  }
  seekBy(delta) { this.seek(this.time + delta); }

  setVolume(v) { this.audio.volume = clamp(v, 0, 1); if (v > 0) this.audio.muted = false; }
  toggleMute() { this.audio.muted = !this.audio.muted; }

  /** AudioContext powstaje przy pierwszym geście użytkownika (polityka autoplay). */
  _ensureGraph() {
    if (this.ctx) return;
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return;
    try {
      this.ctx = new AC();
      const src = this.ctx.createMediaElementSource(this.audio);
      this.analyser = this.ctx.createAnalyser();
      this.analyser.fftSize = 2048;
      this.analyser.smoothingTimeConstant = 0.8;
      // Szerszy zakres dB niż domyślne -100..-30: głośny bas nie nasyca się do 255 (płaskie wierzchołki).
      this.analyser.minDecibels = -85;
      this.analyser.maxDecibels = -12;
      src.connect(this.analyser);
      this.analyser.connect(this.ctx.destination);
    } catch (e) {
      console.warn('Web Audio niedostępne:', e);
      this.analyser = null;
    }
  }

  _setupMediaSession() {
    const ms = navigator.mediaSession;
    if (!ms) return;
    const set = (a, fn) => { try { ms.setActionHandler(a, fn); } catch { /* nieobsługiwane */ } };
    set('play', () => this.resume());
    set('pause', () => this.pause());
    set('seekbackward', (d) => this.seekBy(-(d.seekOffset || 10)));
    set('seekforward', (d) => this.seekBy(d.seekOffset || 10));
    set('seekto', (d) => this.seek(d.seekTime));
  }

  _media() {
    const ms = navigator.mediaSession;
    const t = this.current;
    if (!ms || !t || typeof MediaMetadata === 'undefined') return;
    const art = api.coverSrc(t.cover_url, 512);
    ms.metadata = new MediaMetadata({
      title: t.title, artist: t.artist, album: t.album || '',
      artwork: art ? [{ src: new URL(art, location.href).href, sizes: '512x512', type: 'image/jpeg' }] : [],
    });
    ms.playbackState = this.playing ? 'playing' : 'paused';
  }

  _positionState() {
    const ms = navigator.mediaSession;
    if (!ms?.setPositionState || !this.duration) return;
    try { ms.setPositionState({ duration: this.duration, position: Math.min(this.time, this.duration), playbackRate: 1 }); } catch { /* */ }
  }
}

export const player = new Player();
