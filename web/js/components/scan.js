// Wspólny monitor skanowania: odpytuje GET /api/scan co 1 s, gdy skan trwa; powiadamia subskrybentów.
import { api } from '../api.js';

const subs = new Set();
let state = null;
let timer = 0;
let wasRunning = false;
const doneHandlers = new Set();

export const scanState = () => state;

export function onScan(fn) {
  subs.add(fn);
  if (state) fn(state);
  return () => subs.delete(fn);
}

/** Wywoływane po zakończeniu skanu (np. odświeżenie cache, toast). */
export function onScanDone(fn) { doneHandlers.add(fn); return () => doneHandlers.delete(fn); }

export async function refreshScan() {
  clearTimeout(timer);
  try {
    state = await api.scanStatus();
  } catch (e) {
    state = state ? { ...state, error: e.message } : { running: false, error: e.message };
  }
  subs.forEach((fn) => fn(state));
  if (wasRunning && !state.running && !state.error) {
    api.invalidate();
    doneHandlers.forEach((fn) => fn(state));
  }
  wasRunning = !!state.running;
  if (state.running) timer = setTimeout(refreshScan, 1000);
  return state;
}

/** Po POST /api/scan lub zapisie ustawień: zaczynamy odpytywać od razu. */
export function expectScan() {
  wasRunning = true;
  refreshScan();
}
