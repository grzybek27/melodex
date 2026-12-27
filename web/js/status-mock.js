// Atrapa „Stanu serwera” (?mock=1). Domyślnie wszystko działa; &server=problems → kilka problemów naraz,
// &server=empty → serwer bez cgroup i /proc, czyli „brak danych”.
const MODE = new URLSearchParams(location.search).get('server') || 'ok';
const GB = 1024 ** 3, MB = 1024 ** 2;
const START = Date.now() - 3 * 86400e3;
const iso = (hours) => new Date(Date.now() - hours * 3600e3).toISOString().replace(/\.\d{3}Z$/, 'Z');

/** Poważny problem: znacznik przy „Ustawieniach” (pole server_alert w /api/auth/me). */
export const serverAlert = MODE === 'problems';

const PROBLEMS = [
  { id: 'folder', level: 'error', title: 'Folder z muzyką /mnt/bardzo-dluga-nazwa-udzialu-sieciowego/muzyka nie odpowiada', hint: 'Sprawdź, czy dysk z muzyką działa i jest zamontowany w kontenerze, a potem uruchom skanowanie.', target: 'add-folder' },
  { id: 'disk', level: 'error', title: 'Kończy się miejsce na dysku: wolne 310 MB z 8,0 GB', hint: 'Zmniejsz limit miejsca na dema (zajmują 3,1 GB) albo powiększ dysk kontenera na hoście Proxmox.', target: 'demo-limit' },
  { id: 'memory', level: 'warn', title: 'Mało wolnej pamięci: wolne 80 MB z 1,0 GB', hint: 'Jeśli to się powtarza, zwiększ pamięć RAM kontenera na hoście Proxmox.', target: null },
  { id: 'stems', level: 'warn', title: 'Kontener separacji nie odpowiada', hint: 'Uruchom go na hoście Proxmox. Jeśli go nie używasz, wyłącz separację i rozpoznawanie tekstu.', target: 'stems-enabled' },
  { id: 'update', level: 'warn', title: 'Ostatnia aktualizacja Melodexa się nie udała', hint: 'Aktualizacja nie powiodła się, działa poprzednia wersja. Zobacz przebieg aktualizacji i spróbuj ponownie.', target: 'update-log-toggle' },
  { id: 'errors', level: 'warn', title: 'Błędy usługi z ostatniej doby: 2', hint: 'Szczegóły są na dole tej karty. Pełny dziennik pokaże w konsoli kontenera „journalctl -u melodex”.', target: null },
];

export function serverStatus() {
  const ok = {
    ok: true, problems: [], version: '1.3.0', commit: 'a1b2c3d', started_at: new Date(START).toISOString(), uptime: Math.round((Date.now() - START) / 1000),
    cpu: { cpus: 2, percent: 12 }, memory: { total: GB, available: 640 * MB, source: 'meminfo' }, disk: { total: 8 * GB, used: 2.6 * GB, free: 5.4 * GB },
    sizes: { demo: 412 * MB, pitch: 152 * MB, covers: 96 * MB, backups: 210 * MB }, pitch_own_disk: false,
    database: { bytes: 24 * MB, backups: 10, last_backup: iso(50) }, folders: [{ path: '/music', state: 'ok' }],
    stems: { enabled: true, state: 'online', version: '1.2.2', active: true, queued: 3 },
    scan: { running: false, processed: 60, total: 60, last_scan: iso(0.4), last_error: null }, update: { state: 'ok', at: iso(8), message: 'Melodex 1.3.0 (a1b2c3d): brak nowych zmian' },
    queues: { pitch: 0, demo: 0, lyrics: 12 }, processing: { run: { source: 'schedule', started: iso(1), done: 48, failed: 1 }, next: null },
    log: { errors: 0, warnings: 1, last: [{ at: iso(5), level: 'warning', count: 1, message: 'Uszkodzona okładka w /music/utwor.mp3: cannot identify image file' }] },
  };
  if (MODE === 'empty') {
    return { ...ok, commit: null, cpu: null, memory: null, disk: null, sizes: { demo: null, pitch: null, covers: null, backups: null }, database: { bytes: null, backups: null, last_backup: null },
      folders: [{ path: '/music', state: null }], stems: { enabled: true, state: null, version: null, active: null, queued: null }, scan: { ...ok.scan, last_scan: null }, update: null,
      queues: { pitch: 0, demo: 0, lyrics: 0 }, processing: { run: null, next: null }, log: { errors: 0, warnings: 0, last: [] } };
  }
  if (MODE !== 'problems') return ok;
  return { ...ok, ok: false, problems: PROBLEMS, memory: { ...ok.memory, available: 80 * MB }, disk: { total: 8 * GB, used: 7.7 * GB, free: 310 * MB }, sizes: { ...ok.sizes, demo: 3.1 * GB },
    folders: [{ path: '/music', state: 'ok' }, { path: '/mnt/bardzo-dluga-nazwa-udzialu-sieciowego/muzyka', state: 'timeout' }],
    stems: { enabled: true, state: 'offline', version: null, active: null, queued: null }, update: { state: 'error', at: iso(8), message: 'Aktualizacja nie powiodła się, działa poprzednia wersja' },
    log: { errors: 2, warnings: 41, last: [
      { at: iso(1), level: 'error', count: 2, message: 'Exception in ASGI application: OperationalError: database is locked' },
      { at: iso(2), level: 'warning', count: 40, message: 'Demo utworu 7 nieudane: ffmpeg: /mnt/bardzo-dluga-nazwa-udzialu-sieciowego/muzyka/plik_z_bardzo_dluga_nazwa_bez_spacji.mp3: No such file or directory' },
      { at: iso(5), level: 'warning', count: 1, message: 'Nie wysłano linku do nowego hasła: 535 [e-mail] rejected' }] } };
}
