// Motyw strony. Zwykły skrypt w <head>, przed arkuszami stylów: moduły ruszają dopiero po wczytaniu strony i jasny motyw mignąłby na ciemno.
// Osobny plik zamiast skryptu w HTML, żeby działał też za serwerem pośredniczącym z Content-Security-Policy.
(() => {
  const KEY = 'melodex.theme', root = document.documentElement; // ten sam klucz i zapis co store w util.js
  const system = matchMedia('(prefers-color-scheme: light)');
  const saved = () => { try { return JSON.parse(localStorage.getItem(KEY)); } catch { return null; } };
  /** mode: 'system' | 'dark' | 'light'; wszystko inne znaczy ciemny, jak przed wprowadzeniem motywów. */
  const apply = (mode) => {
    if (mode !== 'system' && mode !== 'light') mode = 'dark';
    const theme = mode === 'system' ? (system.matches ? 'light' : 'dark') : mode;
    root.dataset.themeMode = mode;
    root.dataset.theme = theme;
    document.querySelector('meta[name=theme-color]').content = theme === 'light' ? '#eceaf3' : '#0c0b12'; // --bg
    document.querySelector('meta[name=color-scheme]').content = theme;
    document.dispatchEvent(new Event('melodex:theme'));
  };
  system.addEventListener('change', () => apply(root.dataset.themeMode));
  window.addEventListener('storage', (e) => { if (e.key === KEY || e.key === null) apply(saved()); }); // zmiana w innej karcie
  window.melodexTheme = apply;
  apply(saved());
})();
