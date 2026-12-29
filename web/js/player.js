// Odsłuch pojedynczego utworu: jeden wspólny <audio> + Web Audio AnalyserNode (wizualizer) + Media Session.
// Bez kolejki: start innego utworu zastępuje poprzedni. Zdarzenia: track, state, time, volume, error, demo (znany fragment),
// refused (nie ma wersji bez niepożądanych treści: {message, track, again}).
import { api } from './api.js';
import { consentOf, mutedIn, prepareClean, Refused } from './clean.js';
import { playsDemo, prepareDemo } from './demo.js';
import { store, clamp } from './util.js';

/** Własny układ utworu ma inny czas niż oryginał, więc nie dotyczą go pętla, metronom, tekst ani wykres na stronie. */
export const isArranged = (t) => /#arr/.test(t?._key || '');
/** Gotowy plik w innym tempie: suwak tempa już go nie przyspiesza. */
const isRetimed = (t) => /#arr-t/.test(t?._key || '');
/** Gra (albo czeka) utwór `t` w swoim zwykłym czasie. */
export const holds = (t) => player.current?.id === t.id && !isArranged(player.current);
const toolsKey = (t) => (isArranged(t) ? t._key : t.id);

const START_MS = 30; // tyle zwykle mija od play() do pierwszego dźwięku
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
    this._muted = []; // rodzaje treści wyciszone w załadowanej wersji; null = przy wznowieniu trzeba ją wczytać od nowa
    this._anyway = null; // zgoda „Odtwórz mimo to”: utwór albo jedna jego wersja (consentOf), dopóki nie zacznie się inny
    this._seq = 0; // rośnie przy każdym starcie i anulowaniu
    this._counted = false; // ten odsłuch jest już w statystykach
    this.countIn = null; // (utwór, sekunda) -> plan odliczania z metronome.js albo null
    this.counting = null; // trwa odliczanie: {at, zero} (utwór jeszcze nie gra albo gra niesłyszalnie)
    this._whole = false; // cały utwór także na stronie przełączonej na „Demo”

    const a = this.audio;
    const vol = Number(store.get('volume', 0.8));
    a.volume = Number.isFinite(vol) ? clamp(vol, 0, 1) : 0.8;
    a.muted = store.get('muted', false) === true;

    const emit = (n, detail) => this.dispatchEvent(new CustomEvent(n, { detail }));
    this.emit = emit;
    a.addEventListener('pause', () => this._uncount());
    for (const ev of ['play', 'pause', 'waiting', 'playing', 'ended']) a.addEventListener(ev, () => { emit('state'); this._media(); });
    a.addEventListener('playing', () => this._listen());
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
        this._start();
        return;
      }
      emit('state');
      emit('error', { message: `Nie można odtworzyć: ${t.artist} – ${t.title}`, track: t });
    });
    this._setupMediaSession();
  }

  get playing() { return !this.audio.paused && !this.audio.ended && !this.audio.error; }
  /** Gra albo zaraz zacznie. */
  get active() { return this.playing || this.preparing || !!this.counting; }
  /** Chwila w utworze; zanim plik się wczyta, ta, od której zacznie. */
  get time() { return this._startAt || this.audio.currentTime || 0; }
  /** Zegar metronomu: przed początkiem utworu, w czasie odliczania, idzie od wartości ujemnych. */
  get clock() { return this.counting?.zero != null ? (this.ctx.currentTime - this.counting.zero) * (this.audio.playbackRate || 1) : this.audio.currentTime; }
  /** Skąd grać dalej: po końcu utworu od początku. */
  get position() { return this.audio.ended ? 0 : this.time; }
  /** Rodzaje treści, których nie słychać w załadowanej wersji; [] = oryginał. */
  get without() { return this._muted || []; }
  /** Załadowana wersja nie wycisza wszystkiego, co powinna, albo ktoś zmienił wybór. Wycisza więcej: zostaje, bo pauza nie może odsłonić słów. */
  get outdated() { return !!this.current && (!this._muted || this._wanted(this.current).some((kind) => !this._muted.includes(kind))); }
  get duration() {
    const d = this.audio.duration;
    return Number.isFinite(d) && d > 0 ? d : this.current?.duration || 0;
  }

  _agreed(t) { return this._anyway != null && (this._anyway === t.id || this._anyway === consentOf(t)); }
  /** Co powinno być wyciszone w tym utworze. */
  _wanted(t) { return this._agreed(t) ? [] : mutedIn(t); }

  /** Odtwarza utwór od początku albo od sekundy `at`. `anyway`: true = oryginał, chociaż włączony jest odsłuch bez niepożądanych treści, false = cofa tę zgodę.
      `same`: ciąg dalszy tego samego odsłuchu w innej wersji, więc statystyki liczą go raz. `whole`: `at` to chwila w całym utworze, więc demo się nie nadaje.
      `preview`: administrator sprawdza fragment, więc to nie jest odsłuch do statystyk. */
  async playTrack(t, at = 0, { anyway = this._agreed(t), same = false, whole = same && this._whole, preview = false } = {}) {
    const my = ++this._seq;
    this._uncount();
    if (!same) this._counted = preview;
    this._anyway = !anyway ? null : this._agreed(t) ? this._anyway : consentOf(t);
    this._muted = this._wanted(t);
    const clean = this._muted.length ? this._muted : null;
    this.current = t;
    this._startAt = at;
    if (toolsKey(t) !== this._toolsId) this._resetTools(toolsKey(t));
    this._whole = whole;
    this.demo = !whole && playsDemo(t);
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
        if (gone()) return; // panel dowiedział się o nowym rodzaju i zaczął już inną wersję
      } catch (e) {
        if (my !== this._seq) return;
        const from = this._startAt; // w czasie czekania ktoś mógł przewinąć
        this.stop();
        if (e instanceof Refused) { this.emit('refused', { message: e.message, track: t, again: () => this.playTrack(t, from, { anyway: true, same, whole }) }); return; }
        this.emit('error', { message: `${t.artist} – ${t.title}: ${e.message}`, track: t });
        return;
      }
      this.preparing = false;
    }
    this._exact = !src && t.format === 'mp3' && this._canExact;
    this.audio.src = src || api.streamSrc(t, this._exact);
    this.emit('track', t);
    if (!this._counted) api.play(t.id, this.demo); // jeden POST na start utworu
    this._counted = true;
    await this._start();
  }

  /** Bez tego „odtwórz” w czasie przygotowywania dema puściłoby poprzedni utwór. */
  _unload() {
    this.audio.pause();
    this.audio.removeAttribute('src');
    this.audio.load();
  }

  /** Zmienił się odsłuch bez niepożądanych treści (przełącznik albo rodzaje) w tym utworze, a bez `id` we wszystkich. */
  switchClean(id) {
    const t = this.current;
    if (id != null && t && t.id !== id) return;
    this._anyway = null;
    if (t && String(this._wanted(t)) !== String(this._muted)) this._replace();
  }
  /** Administrator poprawił wyciszane miejsca: serwer nie oddaje już poprzedniego pliku. */
  expire(id) { if (this.current?.id === id && this.without.length) this._replace(); }
  /** Właściwa wersja od tej samej chwili: grający utwór przechodzi na nią od razu, wstrzymany przy wznowieniu. */
  _replace() {
    this._muted = null;
    if (this.active) this._reload();
  }
  _reload() { return this.playTrack(this.current, this.position, { same: true }); }

  /** Zatrzymuje i zapomina utwór. */
  stop() {
    this._seq++;
    this._uncount();
    this.preparing = false;
    this.current = null;
    this._startAt = 0;
    this._unload();
    this.emit('track', null);
  }

  async toggle() {
    if (!this.current) return;
    if (this.preparing) { this.pause(); return; }
    // Po błędzie (np. chwilowy brak sieci) element audio trzeba załadować od nowa.
    if (this.audio.error) { await this._reload(); return; }
    if (this.audio.paused && !this.counting) await this.resume(); else this.pause();
  }

  async resume() {
    if (!this.current) return;
    if (this.outdated) await this._reload(); else await this._start();
  }

  async _start() {
    const my = this._seq;
    this._ensureGraph();
    this._wire(!!this.current.mix);
    this._watch();
    try { await this.ctx?.resume(); } catch { /* */ }
    if (my !== this._seq) return; // w tej chwili ktoś wstrzymał przygotowywanie albo włączył co innego
    if (!await this._count(my)) return;
    try { await this.audio.play(); } catch (e) {
      this._uncount(); // inaczej utwór zostałby wyciszony
      if (e.name === 'NotAllowedError') this.emit('error', { message: 'Przeglądarka zablokowała odtwarzanie — kliknij ▶ jeszcze raz.' });
    }
  }

  pause() {
    if (!this.preparing) { if (this.counting?.zero != null) this._seq++; this._uncount(); this.audio.pause(); return; } // utwór w czasie odliczania jeszcze nie ruszył
    if (!this._startAt) { this.stop(); return; }
    // Wersja przygotowywana w środku utworu: ▶ zacznie ją od tej samej chwili.
    this.audio.pause(); // resume() w czasie przygotowywania ustawia pusty element jako grający
    this._seq++;
    this.preparing = false;
    this._muted = null;
    this.emit('track', this.current);
  }

  seek(sec) {
    if (!this.current) return;
    this._release();
    const d = this.duration, at = clamp(sec, 0, d ? d - 0.05 : Math.max(0, sec));
    if (this.preparing || this._startAt) this._startAt = at; else this.audio.currentTime = at; // plik mógł się jeszcze nie wczytać
    this.emit('time');
  }
  // ---------- odliczanie ----------
  /** Takt stuknięć przed startem. Gdy przed miejscem startu jest dość utworu, gra on niesłyszalnie, więc stuknięcia trafiają co do milisekundy; na samym początku czekamy w ciszy.
      false = w tym czasie ktoś wstrzymał albo zmienił utwór. */
  async _count(my) {
    const at = this.audio.ended ? 0 : this.time, plan = this.ctx && !this.demo && this.audio.paused ? this.countIn?.(this.current, at) : null;
    if (!plan) return true;
    const start = at - plan.lead, rate = this.audio.playbackRate || 1;
    this.counting = { at, zero: null };
    if (plan.lead) this._gate.gain.setValueAtTime(0, this.ctx.currentTime);
    if (start >= 0) {
      this._goTo(start);
      this.emit('counting', plan);
      return true;
    }
    this._goTo(at);
    this.counting.zero = this.ctx.currentTime + 0.1 - start / rate;
    this.emit('counting', plan);
    this.emit('state');
    await new Promise((r) => setTimeout(r, Math.max(0, (this.counting.zero + at / rate - this.ctx.currentTime) * 1000 - START_MS)));
    if (my !== this._seq) return false;
    this._release();
    return true;
  }
  _goTo(sec) { if (this.audio.readyState < 1) this._startAt = sec; else this.audio.currentTime = sec; }
  /** Utwór znowu słychać. */
  _release() {
    if (!this.counting) return;
    this.counting = null;
    this._gate.gain.cancelScheduledValues(0);
    this._gate.gain.setTargetAtTime(1, this.ctx.currentTime, 0.002);
  }
  /** Przerwane odliczanie: następny start liczy od tego samego miejsca. */
  _uncount() {
    if (!this.counting) return;
    const { at } = this.counting;
    this._release();
    this._goTo(at);
    this.emit('state');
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
    if (this.current?.id === id && !this.demo && !isRetimed(this.current)) { a.defaultPlaybackRate = a.playbackRate = this._rate; this._positionState(); }
  }
  setLoop(loop, id) {
    if (id !== this._toolsId) return;
    const end = loop && Math.min(loop.end, (this.duration || Infinity) - 0.15); // zdarzenie „ended” przerwałoby pętlę
    this.loop = loop && end > loop.start ? { start: loop.start, end } : null;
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

  /** Odsłania utwór w chwili, od której miał zagrać po odliczaniu. */
  _listen() {
    if (!this.counting || this._opening) return;
    this._opening = setInterval(() => {
      const left = this.counting && !this.audio.paused ? (this.counting.at - this.audio.currentTime) / (this.audio.playbackRate || 1) : null;
      if (left != null && left > 0.02) return;
      clearInterval(this._opening); this._opening = 0;
      if (left != null) this._release();
    }, 8);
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
    this._source.connect(this._gate);
    this._gate.disconnect();
    if (!mix) { this._gate.connect(this.analyser); return; }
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
    this._gate.connect(this._split);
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
      this._gate = this.ctx.createGain(); // cisza w czasie odliczania
      this._source.connect(this._gate).connect(this.analyser);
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
