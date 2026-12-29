"""Zapisuje backend/melodex/genrenet.safetensors z plików LAION. Uruchamiane raz, wymaga torch, huggingface_hub i open_clip_torch.

    python tools/gatunki/wagi.py genrenet.safetensors

W pliku: dostrojenie sieci i głowica z laion/clap2m-497-subgenre-classifier (CC BY 4.0), przypisanie 497 podgatunków do rodzin
oraz opisy słowne rodzin przeliczone na liczby częścią tekstową laion/clap2-medium-audioxl-s1B (Apache 2.0).
"""
import json
import re
import sys

import numpy as np
import open_clip
import torch
from huggingface_hub import hf_hub_download

BASE, TUNED = "laion/clap2-medium-audioxl-s1B", "laion/clap2m-497-subgenre-classifier"
TUNED_REVISION = "1b78641a5c072a601f3dc188e525fea853bd787d"

# Kolejność taka jak w genres.FAMILIES.
PROMPTS = {
    "H": ["A rapper raps over a hip hop beat.", "A Polish hip hop song with rap verses.", "A rap track with heavy bass and spoken rhymes."],
    "P": ["A catchy pop song with a singer and modern production.", "A radio pop song with a memorable chorus."],
    "R": ["A rock band plays with electric guitars and drums.", "A heavy metal song with distorted guitars.", "A punk rock song with fast guitars."],
    "D": ["A Polish disco polo song with cheesy synthesizers and a male singer.", "A simple Eastern European folk dance pop song with keyboard melodies, played at weddings."],
    "T": ["A trance track with arpeggiated synthesizers and a long breakdown.", "An uplifting vocal trance track from the early 2000s."],
    "E": ["A 1990s eurodance song with a female chorus and a rapped verse.", "A hands up dance track with bright synth leads and pitched vocals at 140 BPM."],
    "HS": ["A hardstyle track with distorted kick drums.", "A fast happy hardcore track.", "A frenchcore or gabber track with hard distorted kicks."],
    "HO": ["A house track with a four on the floor beat.", "A deep house song with a groovy bassline and vocals.", "A big room electro house festival track with a drop."],
    "TE": ["A dark repetitive techno track.", "An acid techno track with a driving kick drum."],
    "B": ["A dubstep track with heavy wobble bass.", "A drum and bass track with fast breakbeats.", "An electronic trap track with booming 808 bass."],
    "G": ["A reggae song with offbeat guitar."],
    "F": ["An acoustic folk song with guitar and a singer.", "A singer-songwriter plays acoustic guitar."],
    "L": ["A Latin pop song with reggaeton rhythm."],
    "S": ["A soul or funk song with groovy bass.", "A 1970s disco song."],
    "J": ["A jazz band plays.", "A blues song."],
    "K": ["An orchestra plays classical music.", "A cinematic film score."],
}

# Pierwsza pasująca reguła; None: podgatunek zbyt ogólny, żeby coś mówił.
RULES = [
    (None, r"^(dance|dnace_pop|club|club_dance|edm|electronic|dance_and_electronica|electronica|german|british|comedy|christmas.*|groove|freestyle)$"),
    ("HS", r"hardstyle|frenchcore|gabber|happy_hardcore|hardcore_techno|hypertechno|hard_house"),
    ("E", r"eurodance|italo_dance|euro_house|hi_nrg|europop|hip_house|bubblegum$|schlagerparty|russelater"),
    ("T", r"trance"),
    ("B", r"dubstep|drumstep|drum_and_bass|jungle|liquid_funk|riddim|moombahton|breakbeat|big_beat|bassline|uk_garage|footwork|jersey_club"),
    ("HO", r"house|big_room|indie_dance|nu_disco|amapiano|afropiano|uk_funky|electro$|electroclash"),
    ("TE", r"techno|ebm|new_rave"),
    ("H", r"hip_hop|rap|drill|trap|grime|phonk|crunk|hyphy|boom_bap|g_funk|horrorcore|miami_bass"),
    ("G", r"reggae$|dub$|ska$|dancehall|ragga|rocksteady|lovers_rock|reggae_|soca"),
    ("R", r"rock|metal|punk|grunge|emo|core$|djent|aor|shoegaze|britpop|merseybeat|industrial|visual_kei|new_wave|crossover_prog|madchester"),
    ("L", r"latin|bachata|corrido|banda|sierreno|bossa|reggaeton|forro|musica_mex|calypso|kuduro|zouk|urbano"),
    ("J", r"jazz|blues|bop|swing|big_band|standards|boogie_woogie"),
    ("S", r"soul|funk|disco|motown|r_and_b|boogie|jack_swing|doo_wop|gospel|quiet_storm|urban_cont|worship"),
    ("K", r"classical|orchestra|opera|soundtrack|musicals|show_tunes|new_age"),
    ("A", r"ambient|downtempo|chillwave|trip_hop|lo_fi|idm|vaporwave|drone|lounge|synthwave|darkwave|witch|electro_swing"),
    ("F", r"folk|country|americana|bluegrass|acoustic|songwriter|celtic|polka|newgrass|honky|nashville|chanson|dansktop"),
    ("P", r"pop|ballad|adult_cont|boy_band|girl_group|easy_listening|schlager|indie|alternative|anime|kayokyoku|vocaloid|oldies|christian|afrobeat|nederpop"),
]


def family(slug: str) -> str | None:
    return next((k for k, r in RULES if re.search(r, slug)), None)


def main(target: str) -> None:
    ck = torch.load(hf_hub_download(TUNED, "clap2m_subgenre497_cce_lora64_mlp.pt", revision=TUNED_REVISION), map_location="cpu", weights_only=True)
    out = {}
    scale = float(ck["meta"].get("lora_alpha", 64)) / float(ck["meta"].get("lora_r", 64))
    for name, value in ck["lora_state"].items():
        short = name.removeprefix("encoder.vit.").replace(".lora_A", ".a").replace(".lora_B", ".b")
        out[short] = value.float().numpy() * (scale if short.endswith(".b") else 1)
    for name, value in ck["mlp_state"].items():
        out[name.replace("net.", "head.", 1)] = value.float().numpy()
    slugs = json.load(open(hf_hub_download(TUNED, "label_map_497.json", revision=TUNED_REVISION), encoding="utf-8"))["slugs"]
    out["families"] = np.array([[family(s) == k for k in PROMPTS] for s in slugs], np.float32)
    model, _ = open_clip.create_model_from_pretrained(f"hf-hub:{BASE}")
    words = open_clip.get_tokenizer(f"hf-hub:{BASE}")
    with torch.inference_mode():
        text = np.stack([model.eval().encode_text(words(p), normalize=True).numpy().mean(0) for p in PROMPTS.values()])
    out["text"] = text / np.linalg.norm(text, axis=1, keepdims=True)
    head, body = {"__metadata__": {"source": f"{TUNED} (CC BY 4.0), {BASE} (Apache 2.0)"}}, b""
    for name, value in sorted(out.items()):
        raw = np.ascontiguousarray(value, "<f2").tobytes()
        head[name] = {"dtype": "F16", "shape": list(value.shape), "data_offsets": [len(body), len(body) + len(raw)]}
        body += raw
    text = json.dumps(head).encode()
    text += b" " * (-len(text) % 8)
    with open(target, "wb") as f:
        f.write(len(text).to_bytes(8, "little") + text + body)
    print(len(body), "logit_scale", float(model.logit_scale.exp()))


if __name__ == "__main__":
    main(sys.argv[1])
