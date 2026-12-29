"""Kontrowersyjne treści w tekście piosenki: słownik wyrażeń polskich i angielskich, z odmianą i maskowaniem („k***a”).

Własny słownik Melodexa, bez sieci i bez zależności. Porównanie z modelami: tools/content/WYNIKI.md.
Zapis: wyrażenia oddziela przecinek, litery są po fold(). `*` to dowolna końcówka, `(a|b)` warianty, `_` najwyżej trzy dowolne słowa, `! x` nie może iść dalej x.
Wystarcza jedno mocne wyrażenie. Słabe (np. „krew”) znaczą coś dopiero razem: potrzeba WEAK_NEEDED różnych w całym tekście.
"""
from __future__ import annotations

import json
import re
import zlib
from collections import Counter
from typing import NamedTuple

from .text import fold

RULES_VERSION = 2        # podbij przy zmianie słownika albo zasad: wszystkie teksty sprawdzą się jeszcze raz
WEAK_NEEDED = 3
MIN_WORDS = 20           # w krótszym tekście język to zgadywanie

# Kolejność ustala bity w tracks.content, więc nowe rodzaje tylko na końcu.
KINDS = ("vulgar", "sex", "violence", "drugs", "alcohol", "hate", "selfharm")

BITS = {kind: 1 << i for i, kind in enumerate(KINDS)}
ALL = sum(BITS.values())
MANUAL = 1 << 20         # wynik ustalił administrator


class Hit(NamedTuple):
    kind: str
    line: int            # od zera
    start: int           # miejsce w linijce
    end: int
    strong: bool


_P = "(|s|z|w|roz|na|za|po|prze|przy|wy|u|od|do|o|pod|obs|ob)"
_NAKED = "(nagi|nagie|naga|nago|nagich|nadzy|gola|gole)"
_YOU = "(you|him|her|them|em|me)"
_WEED = "(ziolo|ziele|trawe|trawke|blant*|jointa|jointy|skreta|skrety|bata|baty|hasz*|gandzi*|grass|weed|dope|kush|joint*|blunt*|spliff*|reefer|pot|herb|bong*|crack|meth)"

# Łagodne słowa („cholera”, „damn”, „idiota”) są pominięte celowo. Wieloznaczne stoją z pełną odmianą zamiast gwiazdki.
STRONG = {
    "vulgar": f"""
        {_P}kurw*, {_P}kurew*, skurczybyk*, {_P}(chuj*|huj*), {_P}pierdol*, {_P}pierdal*, {_P}jeb*, (w|po|za|na)pierdziel*,
        {_P}pizd*, dup(a|e|y|o|ie|ach|ami|om|sk*|ek|ku|ki|cz*), zadupi*, gown(o|a|em|ie|u), gownian*, {_P}sra(c|l|la|li|m|sz|ny|na|ne|j|jcie), sracz*,
        kutas*, fiut(|a|y|em|ow|ki), cip(a|e|y|o|ie|ka|ke|ki|ko|sk*), cwel*, suk(a|i|e|o|in*), {_P}rucha(c|l|la|li|m|sz|my|ja|j|jac|nie|nia|na), dziwk*, dziwek,
        *fuck*, *fuk(in|ing|er|a), fck*, fkn, wtf, stfu, mofo*, shit*, *shit, *shits, *bitch*, cunt*, *asshole*, arsehole*,
        ass, asses, (dumb|jack|bad|bitch|broke|punk|lame|fat)ass, arse, cocksuck*, (my|his|your|big|hard) cock, cocks, dickhead*, (a|your|my|his|big|this|that) dick, dicks,
        pussy ! (willow*|cat|cats), pussies, twat*, wank(|er|ers|ing), prick, pricks, nigga*, whore*, slut*, hoe, hoes, piss off, pissed, pissing
    """,
    "sex": f"""
        seks*, sexu*, sexem, orgazm*, orgasm*, erotyczn*, porno*, porn, pornstar*, onlyfans, masturb*, onani*, cyck*, cycus*, cycat*, sut(ek|ki|kow|kami), wagin*, vagina*, penis*,
        minet*, lodzik*, wytrysk*, sperm(a|y|e|ie), (rob*|zrob*|robi*|zrobi*) _ (loda|lodzika|laske), obciag*, (pieprz*|przepieprz*|wypieprz*) sie _ (w|na|do|cala|cale),
        (chce|bede|zaraz) _ pieprzyc, (wejde|wchodze|wszedlem) w (ciebie|nia), jecz(ec|ysz|ala|alas) _ (rozkosz*|imie|z), (zdejm*|sciag*|zrzuc*|zdziera*) _ (majtki|stanik|stringi|majteczki|bielizne),
        {_NAKED} _ (piers*|cial*|cyck*|posladk*|tylek|biodra), (piersi|cialo|ciala) _ {_NAKED}, rozbiera* _ do naga, kocha(lismy|lysmy|j|jmy|my) sie _ (nago|nadzy|w lozku|na podlodze),
        (wy|prze|po)rucha*, ruchac, ruchal*, burdel(|u|e|i), striptiz*, kamasutr*, bzyka*, bzykn*, dyma(c|m|l|nie),
        horny, blowjob*, handjob*, (give|gave|giving|gimme) (me|him|you|good) head, dildo*, cum, cumming, nipple*, titt(y|ies), tits, boob*,
        (had|have|having|want|wanna have|make|making|need|hot|rough|good|for|like|more) sex, sexual*, threesome*, milf*, gangbang*, *fuck (you|me|her|him) _ (night|bed|hard|slow|tonight|right|raw|harder|good),
        wanna *fuck _ (you|her|me|him), (panties|thong|bra|underwear|clothes) off, (off|down) (your|my|her) (panties|thong|bra|underwear|clothes), strip (for|down|naked), take it all off, striptease*, stripper*, strip club*,
        you naked, (got|get|getting|both|lay|laying|lying) naked, naked _ (bed|body|skin|bodies|on top), (moan*|scream*) my name, get laid,
        (suck*|lick*|rid*|eat*) _ (dick|cock|pussy|clit), (your|my|her) (pussy|clit), clit, whorehouse*, brothel*, bend _ over, inside (me|you|her) ! (out|there), went down on (him|her|me), rid(e|es|ing) me, just sex, deep inside (you|her|me), doggy*style, doggy style
    """,
    "violence": f"""
        (wbi*|wsadz*) _ (noz|kose|ostrze|kulke), (noz|kosa|kose|kosy) _ (plecy|zebra|brzuch|gardlo), nozown*, (strzel*|kula|kulke|kulka) _ (leb|glowe|skron|plecy|kolano|ludzi),
        (po|z|polamie|)lam(ac|ie|iemy|ali|al) _ (nogi|kosci|szczeke|zebra|kark|rece), skrec* _ kark, pod(er|)zn* _ gardl*, poderzn*, (|za|po|wy)mordowa*, (|za|po)morduj*, morderc*, morderstw*, zabojc(a|y|e|ow|ami|om|zyni*), zabojstw*, zarzn*,
        (zabije|zabijemy|zabilem|zabil|zabili|zajebie|zatluke|zakatuje) _ (kazdego|ich|go|was|ludzi|wroga|czlowieka|ojca|zone|brata|wszystkich), zastrzel*, *katowa(l|li|c|ny|na),
        (skopa*|pobi*|zatluk*|bili|bil) _ (na smierc|do krwi|do nieprzytomnosci), (bil|bije|bijal) _ (ja|zone|matke|mame|dziec*|pasem|piescia|po twarzy|po pysku), (w|po) (morde|ryj|ryja|pysk), wpierdol, wpierdolu,
        (wyciag*|laduj*|przeladow*|trzymam|mam) _ (gnat*|klamke|spluwe|pistolet|giwere|bron|karabin), kalasznikow*, kalach*, gnat(|a|em|y), giwer*, spluw(a|e|y), maczet*, kastet*,
        (martwy|martwa|martwe|zwloki|trup*|ciala|cialo) _ (lezy|leza|chodniku|ulicy|rowie|ziemie), (lezy|leza) _ (martwy|martwa|martwi|trup*|zwloki|we krwi), zakop* _ (cial*|zwloki|trupa), (obi*|wali*|walne*|rozwal*) _ (morde|ryj|leb), (zabije|zajebie) cie ! (ta|to|moja|twoja|milosc*|wzrok*),
        krew _ (chodnik*|asfal*|scian*|rekach|tryska), kaluz* krwi, rozlew* krwi, pocwiart*, tortur*, masakr*, zgwalc*, gwalt(|u|y|em), gwalci*, rzez, rzezi, (spal*|podpal*) _ (dom|domy|zywcem|miasto), egzekucj*, terroryst*,
        bullet* _ (head|chest|brain|back|skull), stab {_YOU}, stabbed, stabbing*, beat* {_YOU} _ (till|until|to death|black|blue|bloody), (shoot|shooting) {_YOU}, shot (you|him|her|them|em), (shoot|shot|shooting) _ (cop*|dead|in the (head|chest|back|face)),
        shoot to kill, ready to shoot, shots fired, drive by, glock*, ak 47, ak47, uzi*, shotgun*, (my|a|got|pull*|loaded|his) (gun|guns|pistol|rifle|machete), loaded gun, machete*,
        *murder* ! on, homicid*, killed {_YOU}, kill (him|her|them|em|people|a man|you if|you all), (gonna|will|ll|to|wanna) kill you, (slit|cut|slash) _ (throat*|neck), blood on (the|my|his|your),
        dead bod(y|ies), body bag*, bodies on the, bloodshed, bloodbath, corpse*, (break|broke|snap) (your|his|her) (leg|legs|neck|bones|face|jaw), pull* the trigger, rape, raped, rapist*, tortur*, massacre*, decapitat*, strangl*
    """,
    "drugs": f"""
        narkotyki, narkotykow, narkotykami, narkoty, narkoman*, narkot(a|ach|ow), cpun*, *cpa(c|l|m|ny|na|nie|j), *cpan(y|a|i), kokain*, koksu, koks (w nos*|sypi*), grzej* koks, (wciag*|wale|walimy) _ (kresk*|krech*|koks*|bial*|nos*),
        heroin*, amfetamin*, amf(a|e|y), fet(e|y), metamfet*, mefedron*, mef(|a|e|u), mdma, ecstasy, ekstazy, extasy, pigul(y|e|ami|ach), lsd, kwas* pod jezyk*, halucyn*, dopalacz*, narkotyczn*,
        marihuan*, marijuan*, *jara(m|c|l|my|sz|ja|jac|nie|li|lem) _ {_WEED}, zjaran*, najaran*, (pal*|spal*|skrec*|zapal*) _ {_WEED}, blant*, joint(|a|y|ow|em|s), gandzi*, ganja, haszysz*, hasz, haszu, fifk(a|e|i), konopi*, bongo z,
        (sprzeda*|handl*|kupuj*|gram|gramy|mam|worek|torb*) _ (trawk*|trawe|ziola|ziolo|towar|towarem|prochy|dragi|koks*), drag(i|ow|ami), prochy, diler*, dealer*, (igla|igle|igly) _ (zyle|zylach|zyly|heroin*), (w|do) (zyle|zyly) _ igl*, na haju,
        crystal meth, meth, methamphet*, kodein*, codeine, morfin*, morphine, oxycont*, percocet*, percs, xanax, xans, fentanyl*, adderall, ketamin*, purple drank, sippin* lean, lean in my cup,
        cocaine, coca*na, (snort*|sniff*) _ (coke|line|lines|blow|powder|glue), (lines|kilo|kilos|gram|grams|ounce|bump) of (coke|blow|snow|weed|dope), heroin, crackhead*, (sell*|sold|smok*|deal*) _ (drug*|crack|dope|weed|coke),
        weed, reefer, kush, spliff*, doobie*, blunt, blunts, cannabis, (smok*|roll*|light*|pass|puff*|hit) _ {_WEED}, drug (deal*|addict*|lord*|money), (on|do|doing|take|taking|took|need|with) drugs, junkie*,
        pop* _ (pill*|molly|xan*|perc*), (on|some|and) molly, molly (in|and), trip* on (acid|shrooms|lsd), needle* _ (arm|vein*), (get|getting|got|gettin|so|too|stay) high (on|off|with|tonight|every|all), overdos*
    """,
    "alcohol": """
        wod(ka|ki|ke|ko|ce), wodk*, wodecz*, piw(o|a|em|ko|ka|ku|ek|ami), win(em|ko|ka|kiem), (czerwone|biale|tanie|butelk*|kieliszek|lampk*|pic|pije|szklank*) win(o|a), whisky, whiskey, bimber*, bimbr*, spirytus*, gorzal*, gorzol*, nalewk*, koniak*, tequil*, tekil*,
        drin(ka|ku|ki|kow|kami|y|a|eczk*), alkohol*, browar(|a|y|ow|ek|ki|ka|kow), flaszk*, flaszecz*, flach(a|e|y), pol litra, *chla(c|l|la|li|m|my|j|lem|lam|nie|ny|na), chlej*, *chlan(y|a|i),
        pijany _ (wracam|wraca|ide|jestem|na umor|w sztok|leze), pijana _ (wracam|wraca|ide|jestem|leze), (jestem|bylem|bylam|znowu|znow|chodze|wracam|ciagle|wiecznie|kompletnie|ojciec) (pijany|pijana|napity|nawalony|nawalona) ! (toba|miloscia|twoi*|twoja|szczesciem|od|ze|z), po pijak*, po pijanemu, pijak(|a|i|ow|iem), pijac(y|two), najeban(y|a|i),
        upi(jmy|jemy|je|c|l|la|lem|lam) sie, (pij*|wypij*|napij*) _ (umor|do dna|do rana|do upadlego|zdrowie|kielisz*|smutk*), (mam|na|leczyc|leczyl|leczymy) kaca, kac, kacem, na kacu, szampan*, champagne, *lej* _ (kielisz*|setk*|do pelna), barman*, kielisz*, promil*, libacj*,
        vodka, beer, beers, whisk(y|ey)*, tequila*, bourbon, liquor, booz*, brandy, cognac, hennessy, henny, jack daniel*, moonshine, martini*, margarita*, (red|white|cheap|bottle of|glass of) wine, gin and juice, (shot|shots|bottle|sip|pint) of _ (rum|gin|jack|whisk*|vodka|tequila|wine|patron),
        (so|too|m|get*|got|gettin|was|still|be|blind|half|am|are|re|always) _ (drunk|wasted|hammered|tipsy|shitfaced) (at|again|tonight|as|i|and|every), (so|too|m|get|getting|got|was|still|blind) (drunk|tipsy|shitfaced|hammered), get hammered, (drunk|wasted) again, drunken*, drunkard*, hungover, hangover*, alcohol*, (another|one more|two|few) shots, bartender*, drinkin* _ (all night|pain|away|till|until)
    """,
    "hate": """
        pedal(y|ow|om|ami|ach) _ (do|won|precz|jeban*|na|pierdol*), (ty|jestes|jeban*|pierdol*|zwykly|glupi|i|te|tych) pedal*, spedal*, pederast*, ciot(a|y|e|o), ciotow*, lesb(a|y|o), zboczenc*, czarnuch*, ciapat*, ciapak*, brudas(y|ow|ami|om), kacap*, chachol*, chachl*, parch(y|ow), podludzi*, zydk(i|ow), (ukraincy|cyganie|arabowie|muzulmanie|murzyni|zydzi) _ (won|precz|wynocha),
        (zydzi|zydow|zyda|zydom|arabow|murzynow|gejow|cyganow|ukraincow) _ (gaz|gazu|pieca|won|precz), (jebac|nienawidze|smierc|bic|precz z|gazowac) (zyd*|arab*|ukrain*|murzyn*|cygan*|muzulman*|gej*|lesbij*|czarnych|uchodzc*|imigrant*), do gazu, biala sila, bialej sily, wielka polska dla, polska (dla|tylko dla) (bialych|polakow), sieg heil, heil hitler*, swastyk*, bialej rasy, wyzsz* ras*,
        (kobiety|baby|laski|dziewczyny|one|wszystkie) _ to _ (suk*|dziwk*|szmat*|kurw*), (ty|jestes|glupia|zwykla|glupiej|tania|pieprzon*|stara|brudna|wredna|jeban*|pierdol*) _ (szmat(o|a)|suk(o|a)|dziwk(o|a)|pizd(o|a)|kurwo|zdzir*|cip(o|a)), zdzir*, kurwiszon*,
        faggot*, fag, fags, dyke, dykes, tranny, trannies, nigger*, gook, gooks, chink, chinks, spic, spics, kike, kikes, wetback*, raghead*, towelhead*, pakis, (dirty|filthy|fucking) (jew*|muslim*|black*|gay*|immigrant*|mexican*|arab*|queer*|foreigner*|refugee*|gyps*), hates (queers|gays|jews), white power, white pride, white suprem*, master race, heil,
        (hate|kill|gas|burn|shoot|deport) _ (jews|muslims|blacks|gays|immigrants|mexicans|arabs|queers|asians|women|foreigners|homos|refugees), (women|girls|females|she|she s|you|you re|they|all) _ (whore*|slut*|hoes), (worthless|dirty|stupid|filthy|cheap|fucking|nasty|lying) (whore*|slut*|bitch*|cunt*), thot, thots, retard, retards
    """,
    "selfharm": """
        samoboj*, (chce|chcialem|chcialam|chcialbym|chcialabym|musze|pojde|ide|probowal*|zamierza*) sie _ zabic, zabic siebie, zabije sie, zabil(|a) sie, targn* sie na zycie, (odebral*|odebrac|odbior*|odbier*) sobie zycie,
        (tn(e|iesz|ie|a)|cial*|cie(la|lam)|potne|pocia*|kalecz*|okalecz*) sie _ (zylet*|noz*|gleb*|ostrz*|nadgarst*), okalecz* sie, tne sie, samookalecz*, (chce|chcialbym|chcialabym|wole) umrzec ! (z|w|za|przy|dla|niz|ze|jak), (podcia*|podcie*|podcin*|podetn*|otworz*|ciac|tne) _ (zyly|nadgarst*), zylet* _ (nadgarst*|rek*|zyl*), blizny na nadgarst*,
        (skocz*|skoczyc|skacze|rzuc* sie|rzucic sie) _ (z mostu|z okna|z dachu|pod pociag|z wiezowca|pod metro|z balkonu), (sznur*|petl*|stryczek) _ (szyj*|strych*|galez*|sufit*), (szyj*|gardl*) _ (petl*|sznur*), powies(ic|il|ila|ze) sie, powiesze sie, wiesza* sie,
        (nie chce|nie chcialem|nie chcialam|nie chce mi sie) (|juz |wiecej |dluzej )zyc ! (bez|w|z|jak|na), nie mam (sily|po co) zyc ! bez, (nie|sie) _ nie obudzic, (garsc|polkn*|lykn*|nalyk*|opakowanie) _ (tablet*|prosz*|lekow|pigul*), list* pozegnaln*, skoncz(yc|e) ze (soba|zyciem), (mysl*|marze|snie) o _ (smierci|samoboj*), (kulke|kula|pistolet|lufe) _ sobie _ (leb|glowe|skron|ust*),
        suicid*, cut myself ! (some|a|off|loose|free|in), standing on the ledge, (kill|killing|killed|hang|hanging|hung|hanged|shoot|shot|drown|drowned|cutting|harm|harming|starve|starving) (myself|yourself|himself|herself|themselves) ! (some|loose|free|off|a), (cut*|slit*|slic*|slash*|razor*|blade*|scars) _ (my|her|his|your) (wrist*|veins),
        (end|ending|ended) it all, (end|ending|ended) (my life|her life|his life), (end|ending|ended|take|took|taking) (my|her|his|your) own life, took (her|his) life, (jump*|leap*) off (the|a|this|that) (bridge|roof|building|ledge|balcony), (noose|rope) _ (neck|ceiling|rafters),
        (don t|dont|do not|didn t|no longer|never) (want to|wanna|wanted to|want) (live|be alive|wake up|be here) (anymore|any more|no more), (don t|dont) (want to|wanna) (live|be alive) ! (without|in|with|like|here|a|this|alone|my|your|that|for|on|by|there|forever|another|one), no reason to live, i (wish i was|want to be|d rather be) dead, better off dead,
        (gun|pistol|barrel) _ my own (mouth|head), (gun|pistol|barrel) (in|to) my (mouth|head|temple), swallow* _ pills, never wake up, self harm, tired of (living|being alive)
    """,
}
WEAK = {
    "vulgar": "",
    "sex": "lozk(o|u|a|iem), sperm, piersi, piersiach, nago, nagi, naga, rozbieraj*, rozbierz, majtki, stanik, posladk*, tylek, tylka, namietn*, rozkosz*, sexy, kochank*, podniec*, naked, booty, kinky, lingerie, moan*, strip, topless, lust, panties, erotic*",
    "violence": "krew, krwi, krwaw*, noz, noza, nozem, pistolet*, karabin*, bron, broni, bronia, kule, kulka, naboj*, zabij*, zabic, zabil*, trup*, zwlok*, bomb(a|y|e), strzelanin*, zemst*, piesci, piescia, morde, gun, guns, pistol, rifle, knife, knives, bloody, bleed*, kill, killed, killer*, bullet*, shooting, bomb, bombs, enemies, revenge, weapon*, violence, violent, trigger",
    "drugs": "molly, feta, ziolo, ziele, gibon*, skret*, towar*, faza, fazie, haj, haju, odlot*, stoned, pot, dope, pills, acid, smoke, smoking, syringe, addict*, rehab, stash, dealer, uzaleznion*, odwyk*, detoks*",
    "alcohol": "drink, pije, pijemy, pijany, pijana, pijani, wypije, wypijemy, polej, nalej, wino, wina, rum, wasted, toast*, barze, drunk, drinks, drinking, bottles, bar, sober, sip, sipping, shots",
    "hate": "szmat(a|y|o), murzyn*, cygan*, zyd, zydzi, zydow, lewak*, rasist*, faszy*, nazi*, racist*, racism",
    "selfharm": "zyletk*, blizny, smierci, umrzec, die, umieram, depresj*, pustka, sznur, razor*, scars, numb, worthless, depress*",
}

# Najczęstsze słowa, po których widać język. Inne języki słownik zna tylko z zapożyczeń, więc „nic nie znaleziono” nic by tam nie znaczyło.
_COMMON = {
    "pl": "i a o u z w na nie to sie ze jest do co jak ja mnie ty mi tak ale tylko juz ci moj moja cie gdy bo jestem dla nas po mam za czy bez od tu ten ta kiedy znow by moze przez wiem chce tym wszystko dzis nic nad pod sa byl byla bylo jego jej ich nam was sam gdzie jeszcze nigdy znowu wszystkie nasz przed potem teraz jesli albo",
    "en": "the and you i to a my in it is of that on your we be for all so but with this no don t are when just what like can know if love now have up will was m s not she he they at from out there here where every down his her had were has do an as or by one if then",
}
COMMON_SHARE = 0.27      # taka część słów musi wyglądać na polskie albo angielskie (kalibracja: tools/content/WYNIKI.md)

_WORD = r"[a-z0-9]"


def _regex(expression: str) -> str:
    def piece(word: str) -> str:
        return word.replace("(", "(?:").replace("*", _WORD + "*").replace(" ", r"[^a-z0-9]+")

    expression, _, stop = expression.partition(" ! ")
    parts = [p.strip() for p in expression.split(" _ ")]
    return r"(?:[^a-z0-9]+[a-z0-9]+){0,3}[^a-z0-9]+".join(map(piece, parts)) + (rf"(?!{_WORD}|[^a-z0-9]+{piece(stop)}(?!{_WORD}))" if stop else "")


def _split(source: str) -> list[str]:
    return [" ".join(x.split()) for x in source.split(",") if x.strip()]


def _compile(source: str) -> re.Pattern | None:
    items = _split(source)
    return re.compile(rf"(?<!{_WORD})(?:{'|'.join(map(_regex, items))})(?!{_WORD})") if items else None


_PATTERNS = {kind: (_compile(STRONG[kind]), _compile(WEAK[kind])) for kind in KINDS}

# Słowa zakryte gwiazdkami: tyle znaków, ile gwiazdek, albo dowolnie, gdy zostało widać co najmniej dwie litery.
_MASKED = re.compile(r"[a-z0-9]*(?:[*#]+[a-z0-9]*)+")
_HIDDEN = _split("""kurwa, kurwy, kurwe, kurwo, kurwie, kurew, kurwami, wkurwia, wkurwiony, wkurwiona, skurwysyn, skurwysyny, chuj, chuja, chuje, chujem, chujowo, chujowy, huj, pierdol, pierdole, pierdoli, pierdolic, pierdolony, pierdolona, pierdolone, spierdalaj,
    wypierdalaj, zapierdalaj, wpierdol, jebac, jebie, jebany, jebana, jebane, jebal, zajebisty, zajebista, zajebiste, zajebiscie, pojebany, pojebana, wyjebane, dupa, dupe, dupy, dupie, gowno, gowna, cipa, cipe, cipka, cipke, cipki, pizda, pizdo, pizdy, kutas, kutasa, suka, suki, suko, dziwka, dziwki, dziwko, ruchac, srac,
    fuck, fucks, fucked, fucker, fuckers, fuckin, fucking, motherfucker, motherfuckers, motherfucking, shit, shits, shitty, bullshit, bitch, bitches, ass, asshole, assholes, cunt, cock, dick, dicks, pussy, whore, whores, slut, sluts, nigga, niggas, nigger, niggers, faggot""")
_LEET = re.compile(r"(?<=[a-z])[013457@$!](?=[a-z])|(?<=[a-z]{2})[04@](?![a-z0-9])|(?<![a-z0-9])[@$](?=[a-z]{2})")
_LETTERS = {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s", "!": "i"}
_REPEATED = re.compile(r"([a-z])\1{2,}")


# --- słownik administratora ----------------------------------------------------------------------

ENTRY = re.compile(r"[a-z0-9]+\*?(?: [a-z0-9]+\*?)*")


class Own(NamedTuple):
    """Słowa dopisane przez administratora: `mute` zawsze się liczą, a trafienie słownika, które zahacza o `skip`, przepada."""
    mute: dict[str, re.Pattern]
    skip: re.Pattern | None
    revision: int            # 0 = pusty słownik; po ponownym uruchomieniu ten sam słownik ma ten sam numer


_own = Own({}, None, 0)


def entry(text: str) -> str:
    """Wpis tak, jak szuka go słownik: małe litery bez polskich znaków, słowa po jednej spacji, `*` na końcu słowa. ValueError z powodem dla ludzi."""
    words = []
    for word in re.sub(r"[-'’.,!?]+", " ", text).split():
        plain, star = _plain(word.rstrip("*"))[0], "*" if word.endswith("*") else ""
        if star and len(plain) < 3:
            raise ValueError("Przed gwiazdką muszą być co najmniej 3 litery")
        words.append(plain + star)
    out = " ".join(words)
    if len(out) < 2 or not ENTRY.fullmatch(out):
        raise ValueError("Wpisz słowo albo wyrażenie z liter i cyfr; gwiazdka tylko na końcu słowa")
    return out


def use(mute: list[tuple[str, str]], skip: list[str]) -> None:
    """Od teraz obowiązuje ten słownik: `mute` to pary (wpis, rodzaj), wpisy po entry()."""
    global _own
    kinds_of = {k: ",".join(sorted(word for word, kind in mute if kind == k)) for k in KINDS}
    skipped = ",".join(sorted(skip))
    revision = zlib.crc32(json.dumps([kinds_of, skipped]).encode()) or 1 if mute or skip else 0
    _own = Own({k: _compile(words) for k, words in kinds_of.items() if words}, _compile(skipped), revision)


def revision() -> int:
    return _own.revision


def pattern(word: str) -> re.Pattern:
    """Do szukania jednego wpisu w tekście po fold()."""
    return _compile(word)


def _masked(line: str) -> list[tuple[int, int]]:
    out = []
    for m in _MASKED.finditer(line):
        word = m[0].strip("#")
        letters = sum(c.isalnum() for c in word)
        if not letters or not word[0].isalnum() or "*" not in word and "#" not in word:
            continue
        exact = re.compile("".join("[a-z]" if c in "*#" else re.escape(c) for c in word))
        loose = re.compile("[a-z]+".join(map(re.escape, re.split(r"[*#]+", word)))) if letters > 1 and not word.endswith(("*", "#")) else None
        if any(exact.fullmatch(w) or (loose and loose.fullmatch(w)) for w in _HIDDEN):
            out.append(m.span())
    return out


def _plain(line: str) -> tuple[str, list[int]]:
    """Linijka po fold(), z cyframi zamiast liter („k0kaina”) i przeciągnięciami („kuuurwa”) sprowadzonymi do zwykłych; miejsca w oryginale."""
    chars, origin = [], []
    for i, c in enumerate(line):
        for x in fold(c):
            chars.append(x)
            origin.append(i)
    text = _LEET.sub(lambda m: _LETTERS[m[0]], "".join(chars))
    keep = [True] * len(text)
    for m in _REPEATED.finditer(text):
        keep[m.start() + 1:m.end()] = [False] * (m.end() - m.start() - 1)
    return "".join(c for c, k in zip(text, keep) if k), [i for i, k in zip(origin, keep) if k] + [len(line)]


def find(text: str) -> list[Hit]:
    """Wszystkie trafienia w tekście, także słabe; o wyniku rozstrzyga kinds()."""
    hits, seen, own = [], {}, _own
    for n, line in enumerate(text.split("\n")):
        if line in seen:      # refren: te same trafienia, bez szukania
            hits += [h._replace(line=n) for h in seen[line]]
            continue
        plain, origin = _plain(line)
        spared = [m.span() for m in own.skip.finditer(plain)] if own.skip else []
        free = lambda a, b: not any(x < b and a < y for x, y in spared)  # noqa: B023, E731
        found = [Hit("vulgar", n, origin[a], origin[b - 1] + 1, True) for a, b in _masked(plain) if free(a, b)] if "*" in plain or "#" in plain else []
        for kind, patterns in _PATTERNS.items():
            taken: list[tuple[int, int]] = []
            for expression, strong, mine in ((patterns[0], True, False), (own.mute.get(kind), True, True), (patterns[1], False, False)):
                for m in expression.finditer(plain) if expression else ():
                    # Własne słowo ma zniknąć całe, także wtedy, gdy wyrażenie ze słownika obejmuje tylko jego kawałek.
                    if not (any(a <= m.start() and m.end() <= b for a, b in taken) if mine else any(a < m.end() and m.start() < b for a, b in taken) or not free(*m.span())):
                        taken.append(m.span())
                        found.append(Hit(kind, n, origin[m.start()], origin[m.end() - 1] + 1, strong))
        seen[line] = found
        hits += found
    # „Śmierć” i „pustka” to dopiero poszlaki. Gdy jest wyraźne wyrażenie, nie wskazują już osobnych wersów.
    clear = any(h.strong and h.kind == "selfharm" for h in hits)
    return [h for h in hits if h.strong or h.kind != "selfharm"] if clear else hits


def kinds(text: str, hits: list[Hit]) -> list[str]:
    """Rodzaje treści: mocne trafienie albo co najmniej WEAK_NEEDED różnych słabych."""
    lines = text.split("\n")
    strong = {h.kind for h in hits if h.strong}
    weak = Counter(kind for kind, _ in {(h.kind, fold(lines[h.line][h.start:h.end])[:5]) for h in hits if not h.strong})
    return [k for k in KINDS if k in strong or weak[k] >= WEAK_NEEDED]


_POLISH = re.compile("[ąęłńśźż]|[cr]z")


def known_language(text: str, hint: str | None = None) -> bool:
    """Czy tekst jest po polsku lub angielsku (albo miesza oba). O krótkim rozstrzyga `hint` z rozpoznawania mowy."""
    words = re.findall(r"[^\W\d_]+", text.lower())
    if len(words) < MIN_WORDS:
        return hint in (None, "pl", "en")
    return _share(words) >= COMMON_SHARE


def _share(words: list[str]) -> float:
    """Jaka część słów wygląda na polskie albo angielskie, zależnie od tego, których jest więcej."""
    polish, english = ({*words.split()} for words in _COMMON.values())
    plain = [fold(w) for w in words]
    return max(sum(p in polish or bool(_POLISH.search(w)) for w, p in zip(words, plain)), sum(p in english for p in plain)) / max(1, len(words))


def check(text: str, hint: str | None = None) -> int:
    """Bity znalezionych rodzajów; 0 = nic, -1 = nic, ale słownik nie zna tego języka."""
    found = sum(BITS[k] for k in kinds(text, find(text)))
    return found or (0 if known_language(text, hint) else -1)
