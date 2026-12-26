import csv
import io
import json
import os
import urllib.request
from datetime import datetime, timezone

URLS_CSV = [
    "https://football-data.co.uk/fixtures.csv",
    "https://www.football-data.co.uk/fixtures.csv",
]
LIGUES = {"F1", "F2", "E0", "I1", "D1", "SP1", "UCL", "UEL", "UECL"}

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
        candidats = [
            ("1 (Domicile)", p1, c1),
            ("X (Nul)", px, cx),
            ("2 (Extérieur)", p2, c2),
        ]

        o25 = to_float(row.get("Avg>2.5") or row.get("B365>2.5") or row.get("P>2.5"))
        u25 = to_float(row.get("Avg<2.5") or row.get("B365<2.5") or row.get("P<2.5"))
        if o25 and u25:
            po, pu = probas_sans_marge([o25, u25])
            candidats.extend([
                ("Plus de 2,5 buts", po, o25),
                ("Moins de 2,5 buts", pu, u25),
            ])

        date_str = (row.get("Date") or "").strip()
        heure_str = (row.get("Time") or "").strip()
        for marche, proba, cote in candidats:
            sortie.append({
                "ligue": div,
                "date": f"{date_str} {heure_str}".strip(),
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
        "maj": datetime.now(timezone.utc).strftime("%d/%m/%Y %H:%M UTC"),
        "paris": paris,
    }
    with open("matchs.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

if __name__ == "__main__":
    main()
