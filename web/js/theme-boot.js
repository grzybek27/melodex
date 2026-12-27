// Wygląd strony: motyw i duży kontrast. Zwykły skrypt w <head>, przed arkuszami stylów: moduły ruszają dopiero po wczytaniu strony
// i jasny motyw mignąłby na ciemno. Osobny plik zamiast skryptu w HTML, żeby działał też za serwerem pośredniczącym z Content-Security-Policy.
(() => {
  const PRE = 'melodex.', root = document.documentElement; // te same klucze i zapis co store w util.js
  const light = matchMedia('(prefers-color-scheme: light)'), more = matchMedia('(prefers-contrast: more)');
  /** null: nic nie zapisano; undefined: zapis nieczytelny. */
  const saved = (key) => {
    let v = null;
    try { v = localStorage.getItem(PRE + key); } catch { /* pamięć zablokowana */ }
    if (v === null) return null;
    try { return JSON.parse(v) ?? undefined; } catch { return undefined; }
  };
  const read = () => ({ theme: saved('theme'), contrast: saved('contrast') });
  let pick = read();

  /** change: { theme: 'system' | 'dark' | 'light', contrast: true | false }. Wszystko inne znaczy ciemny i zwykły kontrast. */
  const apply = (change) => {
    pick = { ...pick, ...change };
    const mode = pick.theme === 'system' || pick.theme === 'light' ? pick.theme : 'dark';
    const theme = mode === 'system' ? (light.matches ? 'light' : 'dark') : mode;
    // Ustawienie systemu liczy się tylko w trybie „Systemowy” i dopóki ktoś sam nie wybrał kontrastu.
    const high = pick.contrast === null ? mode === 'system' && more.matches : pick.contrast === true;
    root.dataset.themeMode = mode;
    root.dataset.theme = theme;
    if (high) root.dataset.contrast = 'high'; else delete root.dataset.contrast;
    document.querySelector('meta[name=theme-color]').content = theme === 'light' ? (high ? '#ffffff' : '#eceaf3') : high ? '#000000' : '#0c0b12'; // --bg
    document.querySelector('meta[name=color-scheme]').content = theme;
    document.dispatchEvent(new Event('melodex:theme'));
  };
  light.addEventListener('change', () => apply());
  more.addEventListener('change', () => apply());
  window.addEventListener('storage', (e) => { if (e.key === null || e.key === PRE + 'theme' || e.key === PRE + 'contrast') apply(read()); }); // zmiana w innej karcie
  window.melodexTheme = apply;
  apply();
})();
