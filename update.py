import csv
import io
import json
import math
import os
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

URLS_CSV = [
    "https://football-data.co.uk" + "/fixtures.csv",
    "https://football-data.co.uk" + "/fixtures.csv",
]

LIGUES = {"F1", "F2", "E0", "I1", "D1", "SP1", "UCL", "UEL", "UECL"}
TZ_LONDRES = ZoneInfo("Europe/London")
TZ_PARIS = ZoneInfo("Europe/Paris")

def probas_sans_marge(cotes):
    inv = [1.0 / c for c in cotes]
    total = sum(inv)
    return [x / total for x in inv]

def to_float(val):
    try:
        v = float(str(val).strip().replace(",", "."))
        return v if v > 1.0 else None
    except (TypeError, ValueError):
        return None

def poisson(k, lambd):
    return (lambd ** k) * math.exp(-lambd) / math.factorial(k)

def grille_poisson(lh, la, max_buts=8):
    scores = {}
    for i in range(max_buts + 1):
        pi = poisson(i, lh)
        for j in range(max_buts + 1):
            scores[(i, j)] = pi * poisson(j, la)
    total = sum(scores.values())
    return {k: v / total for k, v in scores.items()}

def calibrer_lambdas(p1_cible, p2_cible, po25_cible=None):
    meilleur = (1.35, 1.15)
    meilleure_err = 1e9
    for ih in range(3, 36):
        lh = ih * 0.1
        for ia in range(3, 36):
            la = ia * 0.1
            scores = grille_poisson(lh, la, max_buts=6)
            p1 = sum(p for (i, j), p in scores.items() if i > j)
            p2 = sum(p for (i, j), p in scores.items() if i < j)
            err = (p1 - p1_cible) ** 2 + (p2 - p2_cible) ** 2
            if po25_cible is not None:
                po25 = sum(p for (i, j), p in scores.items() if i + j >= 3)
                err += (po25 - po25_cible) ** 2
            if err < meilleure_err:
                meilleure_err = err
                meilleur = (lh, la)
    return meilleur

def convertir_heure_paris(date_str, heure_str):
    for fmt in ("%d/%m/%Y %H:%M", "%d/%m/%y %H:%M"):
        try:
            dt_uk = datetime.strptime(f"{date_str} {heure_str}", fmt).replace(tzinfo=TZ_LONDRES)
            return dt_uk.astimezone(TZ_PARIS).strftime("%d/%m/%Y %H:%M")
        except ValueError:
            continue
    return f"{date_str} {heure_str}".strip()

def cote_juste(proba):
    return round(1.0 / max(proba, 0.001), 2)

def extraire_lignes(texte):
    lecteur = csv.DictReader(io.StringIO(texte.lstrip("\ufeff")))
    sortie = []
    for raw in lecteur:
        row = {(k or "").lstrip("\ufeff").strip(): v for k, v in raw.items()}
        div = (row.get("Div") or "").strip().upper()
        if div not in LIGUES:
            continue

        dom = (row.get("HomeTeam") or "").strip()
        ext = (row.get("AwayTeam") or "").strip()
        if not dom or not ext:
            continue

        c1 = to_float(row.get("AvgH") or row.get("B365H") or row.get("PSH"))
        cx = to_float(row.get("AvgD") or row.get("B365D") or row.get("PSD"))
        c2 = to_float(row.get("AvgA") or row.get("B365A") or row.get("PSA"))
        if not (c1 and cx and c2):
            continue

        p1, px, p2 = probas_sans_marge([c1, cx, c2])
        o25 = to_float(row.get("Avg>2.5") or row.get("B365>2.5") or row.get("P>2.5"))
        u25 = to_float(row.get("Avg<2.5") or row.get("B365<2.5") or row.get("P<2.5"))
        po25_cible = probas_sans_marge([o25, u25])[0] if (o25 and u25) else None

        lh, la = calibrer_lambdas(p1, p2, po25_cible)
        scores = grille_poisson(lh, la, max_buts=8)

        def prob(cond):
            return sum(p for (i, j), p in scores.items() if cond(i, j))

        candidats = [
            ("1 (Domicile)", p1, c1),
            ("X (Nul)", px, cx),
            ("2 (Extérieur)", p2, c2),
            ("Double chance 1N", p1 + px, cote_juste(p1 + px)),
            ("Double chance N2", px + p2, cote_juste(px + p2)),
            ("Double chance 12", p1 + p2, cote_juste(p1 + p2)),
        ]

        if (p1 + p2) > 0:
            dnb1 = p1 / (p1 + p2)
            dnb2 = p2 / (p1 + p2)
            candidats.extend([
                ("Remboursé si nul - Domicile", dnb1, cote_juste(dnb1)),
                ("Remboursé si nul - Extérieur", dnb2, cote_juste(dnb2)),
            ])

        for seuil in (0.5, 1.5, 2.5, 3.5, 4.5, 5.5):
            k = int(seuil) + 1
            lib = str(seuil).replace(".", ",")
            p_over = prob(lambda i, j, k=k: i + j >= k)
            p_under = 1.0 - p_over
            c_over = o25 if (seuil == 2.5 and o25) else cote_juste(p_over)
            c_under = u25 if (seuil == 2.5 and u25) else cote_juste(p_under)
            if seuil == 2.5 and o25 and u25:
                p_over, p_under = probas_sans_marge([o25, u25])
            candidats.extend([
                (f"Plus de {lib} buts", p_over, c_over),
                (f"Moins de {lib} buts", p_under, c_under),
            ])

        for seuil in (0.5, 1.5, 2.5):
            k = int(seuil) + 1
            lib = str(seuil).replace(".", ",")
            ph_o = prob(lambda i, j, k=k: i >= k)
            pa_o = prob(lambda i, j, k=k: j >= k)
            candidats.extend([
                (f"Domicile plus de {lib} buts", ph_o, cote_juste(ph_o)),
                (f"Domicile moins de {lib} buts", 1.0 - ph_o, cote_juste(1.0 - ph_o)),
                (f"Extérieur plus de {lib} buts", pa_o, cote_juste(pa_o)),
                (f"Extérieur moins de {lib} buts", 1.0 - pa_o, cote_juste(1.0 - pa_o)),
            ])

        p_btts = prob(lambda i, j: i > 0 and j > 0)
        p_cs_dom = prob(lambda i, j: j == 0)
        p_cs_ext = prob(lambda i, j: i == 0)
        p_wtn_dom = prob(lambda i, j: i > j and j == 0)
        p_wtn_ext = prob(lambda i, j: j > i and i == 0)
        candidats.extend([
            ("BTTS Oui (2 marquent)", p_btts, cote_juste(p_btts)),
            ("BTTS Non (au moins 1 muet)", 1.0 - p_btts, cote_juste(1.0 - p_btts)),
            ("Clean sheet Domicile (Oui)", p_cs_dom, cote_juste(p_cs_dom)),
            ("Clean sheet Domicile (Non)", 1.0 - p_cs_dom, cote_juste(1.0 - p_cs_dom)),
            ("Clean sheet Extérieur (Oui)", p_cs_ext, cote_juste(p_cs_ext)),
            ("Clean sheet Extérieur (Non)", 1.0 - p_cs_ext, cote_juste(1.0 - p_cs_ext)),
            ("Victoire sans encaisser - Domicile", p_wtn_dom, cote_juste(p_wtn_dom)),
            ("Victoire sans encaisser - Extérieur", p_wtn_ext, cote_juste(p_wtn_ext)),
        ])

        for lib, cond in (
            ("Handicap euro Domicile -1", lambda i, j: (i - j) >= 2),
            ("Handicap euro Domicile -2", lambda i, j: (i - j) >= 3),
            ("Handicap euro Domicile +1", lambda i, j: (i - j) >= 0),
            ("Handicap euro Domicile +2", lambda i, j: (i - j) >= -1),
            ("Handicap euro Extérieur -1", lambda i, j: (j - i) >= 2),
            ("Handicap euro Extérieur -2", lambda i, j: (j - i) >= 3),
            ("Handicap euro Extérieur +1", lambda i, j: (j - i) >= 0),
            ("Handicap euro Extérieur +2", lambda i, j: (j - i) >= -1),
        ):
            ph = prob(cond)
            candidats.append((lib, ph, cote_juste(ph)))

        for n in (0, 1, 2, 3):
            pn = prob(lambda i, j, n=n: (i + j) == n)
            candidats.append((f"Total exact : {n} but(s)", pn, cote_juste(pn)))
        p4p = prob(lambda i, j: (i + j) >= 4)
        p01 = prob(lambda i, j: 0 <= (i + j) <= 1)
        p23 = prob(lambda i, j: 2 <= (i + j) <= 3)
        p46 = prob(lambda i, j: 4 <= (i + j) <= 6)
        p_pair = prob(lambda i, j: (i + j) % 2 == 0)
        candidats.extend([
            ("Total exact : 4+ buts", p4p, cote_juste(p4p)),
            ("Fourchette 0-1 but", p01, cote_juste(p01)),
            ("Fourchette 2-3 buts", p23, cote_juste(p23)),
            ("Fourchette 4-6 buts", p46, cote_juste(p46)),
            ("Total buts Pair", p_pair, cote_juste(p_pair)),
            ("Total buts Impair", 1.0 - p_pair, cote_juste(1.0 - p_pair)),
        ])

        for nom_res, cond_res in (
            ("1", lambda i, j: i > j),
            ("X", lambda i, j: i == j),
            ("2", lambda i, j: i < j),
            ("1N", lambda i, j: i >= j),
            ("N2", lambda i, j: i <= j),
        ):
            for nom_opt, cond_opt in (
                ("+1,5 buts", lambda i, j: i + j >= 2),
                ("+2,5 buts", lambda i, j: i + j >= 3),
                ("-3,5 buts", lambda i, j: i + j <= 3),
                ("BTTS Oui", lambda i, j: i > 0 and j > 0),
                ("BTTS Non", lambda i, j: i == 0 or j == 0),
            ):
                pc = prob(lambda i, j, cr=cond_res, co=cond_opt: cr(i, j) and co(i, j))
                candidats.append((f"{nom_res} et {nom_opt}", pc, cote_juste(pc)))

        ms_dom = sum(scores.get((k, 0), 0.0) for k in (1, 2, 3))
        ms_ext = sum(scores.get((0, k), 0.0) for k in (1, 2, 3))
        candidats.extend([
            ("Multi-score 1-0 / 2-0 / 3-0", ms_dom, cote_juste(ms_dom)),
            ("Multi-score 0-1 / 0-2 / 0-3", ms_ext, cote_juste(ms_ext)),
        ])

        top_scores = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)[:6]
        for (i, j), ps in top_scores:
            candidats.append((f"Score exact {i}-{j}", ps, cote_juste(ps)))

        date_paris = convertir_heure_paris(
            (row.get("Date") or "").strip(),
            (row.get("Time") or "").strip(),
        )
        for marche, proba, cote in candidats:
            sortie.append({
                "ligue": div,
                "date": date_paris,
                "match": f"{dom} - {ext}",
                "marche": marche,
                "proba": round(proba * 100, 1),
                "cote_ref": round(cote, 2),
            })
    return sortie

def main():
    paris = []
    for url in URLS_CSV:
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "Mozilla/5.0", "Accept": "text/csv,*/*"},
            )
            texte = urllib.request.urlopen(req, timeout=25).read().decode("utf-8-sig", errors="replace")
            paris = extraire_lignes(texte)
            print(f"{url} -> {len(paris)} paris")
            if paris:
                break
        except Exception as err:
            print(f"Erreur {url} : {err}")

    if os.path.exists("coupes.csv"):
        with open("coupes.csv", "r", encoding="utf-8-sig") as f:
            paris.extend(extraire_lignes(f.read()))

    payload = {
        "maj": datetime.now(TZ_PARIS).strftime("%d/%m/%Y %H:%M"),
        "paris": paris,
    }
    with open("matchs.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

if __name__ == "__main__":
    main()
