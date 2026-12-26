// Przypisanie dowolnie nazwanych gatunków (tagi plików, Navidrome) do głównych kategorii.
import { fold } from './util.js';

const OTHER = 'Inne';
// Kolejność rozstrzyga nazwy złożone: „Progressive Rock” to rock, choć „progressive” kojarzy się z klubem, a „Dance Pop” to muzyka klubowa.
const GROUPS = [
  ['Disco polo i biesiadna', /disco ?polo|biesiad|weseln/],
  ['Święta i kolędy', /christmas|swiat|swiet|koled|holiday/],
  ['Dla dzieci', /child|kids|dzieci/],
  ['Hip-hop i rap', /hip.?hop|\brap\b|\btrap\b|drill|grime/],
  ['Metal', /metal|deathcore|grindcore/],
  ['Rock i alternatywa', /rock|punk|grunge|alternat|indie|\bemo\b|shoegaze/],
  ['Reggae i dub', /reggae(?!ton)|\bska\b|dancehall|\bdub\b/],
  ['Latynoska', /latin|reggaeton|salsa|samba|bachata|bossa|tango|merengue|cumbia/],
  ['Elektroniczna i klubowa', /electr|elektr|house|techno|trance|dance|\bclub|klub|\bedm\b|dubstep|drum ?(n|and|&|'n'?) ?bass|\bdnb\b|jungle|hardstyle|hardcore|hands ?up|euro|ambient|minimal|progressive|breakbeat|garage|big ?room|manieczki|rave|synth|chill|lounge|disco|remix|bass/],
  ['R&B, soul i funk', /r ?(&|n|and) ?b\b|soul|funk|motown|gospel/],
  ['Jazz i blues', /jazz|blues|swing/],
  ['Klasyczna', /classical|klasyczn|symfon|symphon|opera|barok|baroque|chopin/],
  ['Filmowa i z gier', /soundtrack|film|score|\bgame|musical|\bost\b/],
  ['Folk, country i świat', /folk|country|world|ludow|celtic|ethnic|etniczn|szant/],
  ['Poezja i piosenka autorska', /poezj|singer|songwriter|autorsk|acoustic|akustycz/],
  ['Pop', /pop|schlager|szlagier|ballad|vocal|top ?40/],
];

export function genreGroup(name) {
  const n = fold(name);
  return GROUPS.find(([, re]) => re.test(n))?.[0] || OTHER;
}

/** [{name, track_count, …}] → [{name, items, track_count}]; najliczniejsze kategorie pierwsze, „Inne” na końcu. */
export function groupGenres(genres) {
  const groups = new Map();
  for (const g of genres) {
    const key = genreGroup(g.name);
    if (!groups.has(key)) groups.set(key, { name: key, items: [], track_count: 0 });
    const group = groups.get(key);
    group.items.push(g);
    group.track_count += g.track_count;
  }
  return [...groups.values()].sort((a, b) => (a.name === OTHER) - (b.name === OTHER) || b.track_count - a.track_count);
}
