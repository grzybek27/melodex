// Odsłuch pojedynczego utworu: jeden wspólny <audio> + Web Audio AnalyserNode (wizualizer) + Media Session.
// Bez kolejki: start innego utworu zastępuje poprzedni. Zdarzenia: track, state, time, volume, error, demo (znany fragment),
// refused (nie ma wersji bez wybranych treści: {message, track, again}).
import { api } from './api.js';
import { cleanKinds, cleanOn, prepareClean, Refused } from './clean.js';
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
    this.levels = { vocals: 1, instrumental: 1 }; // mikser (plik z dwoma torami)
    this.loop = null; // {start, end} w sekundach
    this._rate = 1;
    this._toolsId = null; // utwór, którego dotyczą pętla i tempo
    this._anyway = null; // utwór, który ma grać w oryginale, dopóki nie zacznie się inny
    this._seq = 0; // rośnie przy każdym starcie i anulowaniu

    const a = this.audio;
    const vol = Number(store.get('volume', 0.8));
    a.volume = Number.isFinite(vol) ? clamp(vol, 0, 1) : 0.8;
    a.muted = store.get('muted', false) === true;

    const emit = (n, detail) => this.dispatchEvent(new CustomEvent(n, { detail }));
    this.emit = emit;
    for (const ev of ['play', 'pause', 'waiting', 'playing', 'ended']) a.addEventListener(ev, () => { emit('state'); this._media(); });
    a.addEventListener('timeupdate', () => { emit('time'); this._positionState(); this._checkMix(); });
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
  /** Utwór puszczony w oryginale przyciskiem „Odtwórz mimo to”. */
  get original() { return this._anyway; }
  /** Gra albo zaraz zacznie. */
  get active() { return this.playing || this.preparing; }
  get time() { return this.audio.currentTime || 0; }
  get duration() {
    const d = this.audio.duration;
    return Number.isFinite(d) && d > 0 ? d : this.current?.duration || 0;
  }

  /** Odtwarza utwór od początku albo od sekundy `at`. `anyway`: oryginał, chociaż włączony jest odsłuch bez wybranych treści. */
  async playTrack(t, at = 0, { anyway = false } = {}) {
    const my = ++this._seq;
    this._anyway = anyway || this._anyway === t.id ? t.id : null;
    const clean = !this._anyway && cleanOn(t.id) ? cleanKinds(t.id) : null;
    this.current = t;
    this._startAt = at;
    if (t.id !== this._toolsId) this._resetTools(t.id);
    this.demo = playsDemo(t);
    this.preparing = this.demo || !!clean;
    this.audio.defaultPlaybackRate = this.audio.playbackRate = this.demo ? 1 : this._rate; // demo ma własny czas i tempo
    let src;
    if (this.preparing) {
      this._unload();
      this.emit('track', t);
      this._ensureGraph();
      this.ctx?.resume().catch(() => {}); // jeszcze w trakcie gestu użytkownika
      try {
        const gone = () => my !== this._seq;
        const ready = await (this.demo ? prepareDemo(t, gone, clean) : prepareClean(t, gone, clean));
        if (!ready) return;
        src = ready.src;
        if (this.demo) this.emit('demo', { id: t.id, info: ready.info });
      } catch (e) {
        if (my !== this._seq) return;
        this.stop();
        if (e instanceof Refused) { this.emit('refused', { message: e.message, track: t, again: () => this.playTrack(t, at, { anyway: true }) }); return; }
        this.emit('error', { message: `${t.artist} – ${t.title}: ${e.message}`, track: t });
        return;
      }
      this.preparing = false;
    }
    this._exact = !src && t.format === 'mp3' && this._canExact;
    this.audio.src = src || api.streamSrc(t, this._exact);
    this.emit('track', t);
    api.play(t.id, this.demo); // jeden POST na start utworu
    await this.resume();
  }

  /** Bez tego „odtwórz” w czasie przygotowywania dema puściłoby poprzedni utwór. */
  _unload() {
    this.audio.pause();
    this.audio.removeAttribute('src');
    this.audio.load();
  }

  /** Zmienił się odsłuch bez wybranych treści (przełącznik albo rodzaje): grający utwór przechodzi na właściwą wersję od tej samej chwili. */
  switchClean(id) {
    if (id == null || this._anyway === id) this._anyway = null;
    if (this.current && (id == null || this.current.id === id) && this.active) this.playTrack(this.current, this.time);
    else if (this.current && (id == null || this.current.id === id)) this.stop(); // wstrzymany wznowiłby się w starej wersji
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
    this._wire(!!this.current.mix);
    this._watch();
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

  // ---------- pętla i tempo ----------
  _resetTools(id) {
    this._toolsId = id;
    this._rate = 1;
    this.loop = null;
  }
  rateOf(id) { return id === this._toolsId ? this._rate : 1; }
  /** Tempo bez zmiany tonacji; zostaje przy przełączaniu wersji tego samego utworu. */
  setRate(rate, id) {
    if (id !== this._toolsId) { if (rate === 1) return; this._resetTools(id); }
    this._rate = clamp(rate, 0.5, 1.5);
    const a = this.audio;
    a.preservesPitch = a.webkitPreservesPitch = true;
    if (this.current?.id === id && !this.demo) { a.defaultPlaybackRate = a.playbackRate = this._rate; this._positionState(); }
  }
  setLoop(loop, id) {
    if (id !== this._toolsId) return;
    this.loop = loop && { start: loop.start, end: Math.min(loop.end, this.duration - 0.15) }; // zdarzenie „ended” przerwałoby pętlę
    this._watch();
  }
  /** `timeupdate` przychodzi co ok. 250 ms, za rzadko na równą pętlę. */
  _watch() {
    if (this._timer || !this.loop) return;
    this._timer = setInterval(() => {
      if (!this.loop) { clearInterval(this._timer); this._timer = 0; return; }
      if (this.playing && !this.demo && !this.audio.seeking && this.time >= this.loop.end) this.seek(this.loop.start);
    }, 30);
  }

  // ---------- mikser ----------
  setLevel(part, v) {
    this.levels[part] = clamp(v, 0, 1);
    if (this._parts) this._parts[part].gain.setTargetAtTime(this.levels[part], this.ctx.currentTime, 0.015); // bez trzasku
    this.emit('levels');
  }

  /** Zwykły plik idzie prosto do wyjścia; mikser rozdziela 4 kanały (0-1 wokal, 2-3 podkład) i sumuje je po regulacji. */
  _wire(mix) {
    if (!this.ctx || !this.analyser || this._mixed === mix) return;
    this._mixed = mix;
    this._source.disconnect();
    if (!mix) { this._source.connect(this.analyser); return; }
    if (!this._parts) {
      this._split = this.ctx.createChannelSplitter(4);
      const part = (id, from) => {
        const pair = this.ctx.createChannelMerger(2), gain = this.ctx.createGain();
        this._split.connect(pair, from, 0);
        this._split.connect(pair, from + 1, 1);
        gain.gain.value = this.levels[id];
        pair.connect(gain).connect(this.analyser);
        gain.meter = this.ctx.createAnalyser();
        pair.connect(gain.meter);
        return gain;
      };
      this._parts = { vocals: part('vocals', 0), instrumental: part('instrumental', 2) };
    }
    this._silent = 0;
    this._source.connect(this._split);
  }

  /** Przeglądarka, która zmiesza plik do stereo, oddaje drugi tor jako dokładne zera. */
  _checkMix() {
    if (!this._mixed || !this.playing) return;
    const loud = (id) => { const x = new Float32Array(1024); this._parts[id].meter.getFloatTimeDomainData(x); return x.some((v) => v !== 0); };
    this._silent = loud('vocals') && !loud('instrumental') ? this._silent + 1 : 0;
    if (this._silent < 24) return; // ok. 6 s
    this._silent = 0;
    this.pause();
    this.emit('error', { message: 'Ta przeglądarka nie odtwarza dwóch torów naraz. Posłuchaj osobno wokalu i podkładu.', track: this.current });
  }

  setVolume(v) { this.audio.volume = clamp(v, 0, 1); if (v > 0) this.audio.muted = false; }
  toggleMute() { this.audio.muted = !this.audio.muted; }

  /** AudioContext powstaje przy pierwszym geście użytkownika (polityka autoplay). */
  _ensureGraph() {
    if (this.ctx) return;
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return;
    try {
      this.ctx = new AC();
      this._source = this.ctx.createMediaElementSource(this.audio);
      this._mixed = false;
      this.analyser = this.ctx.createAnalyser();
      this.analyser.fftSize = 2048;
      this.analyser.smoothingTimeConstant = 0.8;
      // Szerszy zakres dB niż domyślne -100..-30: głośny bas nie nasyca się do 255 (płaskie wierzchołki).
      this.analyser.minDecibels = -85;
      this.analyser.maxDecibels = -12;
      this._source.connect(this.analyser);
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
    try { ms.setPositionState({ duration: this.duration, position: Math.min(this.time, this.duration), playbackRate: this.audio.playbackRate || 1 }); } catch { /* */ }
  }
}

export const player = new Player();
