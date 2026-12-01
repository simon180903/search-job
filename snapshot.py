"""Build a public, metadata-only snapshot of the DGAFP job catalogue."""

import argparse
import csv
import gzip
import hashlib
import json
import re
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


DATASET = "les-offres-diffusees-sur-choisir-le-service-public"
DATASET_URL = f"https://www.data.gouv.fr/datasets/{DATASET}"
CATALOGUE = "https://www.data.gouv.fr/api/1/datasets/6322e99e12175f7eb26ff465/"
ASSET = "csp-jobs.json.gz"
TAG = "flux-public"
CSV_MAX = 250 * 1024**2
COMPRESSED_MAX = 5 * 1024**2
JSON_MAX = 24 * 1024**2
ROW_LIMIT = 90_000
USER_AGENT = "flux-public-csp/1.0"
RESOURCE_TITLE = re.compile(r"offres-datagouv-(\d{8})\.csv")
RESOURCE_ID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
REFERENCE = re.compile(r"(?:[A-Z]\d{15}|20[0-9]{2}-[0-9]{6,8})")
DEPARTMENT = re.compile(r"(?:2[AB]|0[1-9]|[1-8]\d|9[0-5]|97[1-8]|98[4-8])")
DEPARTMENT_FROM_LOCATION = re.compile(r"\(([0-9]{2,3}|2[AB])\)\s*$")
HASH = re.compile(r"[0-9a-f]{64}")
FIELDS = {
    "Référence", "Date de première publication", "Date de fin de publication par défaut",
    "Localisation du poste", "Nature de contrat", "Télétravail", "Temps Plein",
}
OFFER_FIELDS = {
    "reference", "published_at", "deadline", "department", "contract", "telework", "worktime"
}


def trusted_url(value, hosts):
    if not isinstance(value, str):
        raise ValueError("URL publique manquante.")
    url = urlsplit(value)
    if url.scheme != "https" or url.hostname not in hosts or url.netloc != url.hostname:
        raise ValueError("Hôte ou schéma HTTPS inattendu.")
    return url


def open_public(url, hosts, timeout=30):
    class PublicRedirects(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, message, headers, new_url):
            trusted_url(new_url, hosts)
            return super().redirect_request(req, fp, code, message, headers, new_url)

    trusted_url(url, hosts)
    return build_opener(PublicRedirects()).open(
        Request(url, headers={"User-Agent": USER_AGENT}), timeout=timeout
    )


def fetch_bytes(url, hosts, limit, timeout=25):
    with open_public(url, hosts, timeout) as response:
        payload = response.read(limit + 1)
    if len(payload) > limit:
        raise ValueError("Réponse publique plus volumineuse que la limite prévue.")
    return payload


def parse_datetime(value):
    try:
        result = datetime.fromisoformat(value)
    except (TypeError, ValueError) as error:
        raise ValueError("Horodatage ISO invalide.") from error
    if not result.tzinfo:
        raise ValueError("Horodatage sans fuseau horaire.")
    return result.astimezone(timezone.utc)


def source_location(url, title):
    parsed = trusted_url(url, {"static.data.gouv.fr"})
    if not isinstance(title, str) or not RESOURCE_TITLE.fullmatch(title):
        raise ValueError("Nom du CSV CSP inattendu.")
    if parsed.query or parsed.fragment or not re.fullmatch(
        rf"/resources/{DATASET}/\d{{8}}-\d{{6}}/{re.escape(title)}", parsed.path
    ):
        raise ValueError("Le CSV ne correspond pas au jeu officiel de la DGAFP.")
    return parsed


def choose_resource(metadata):
    if metadata.get("slug") != DATASET or metadata.get("license") != "lov2":
        raise ValueError("Source ou licence différente de celle validée pour réutilisation.")
    candidates = [
        item for item in metadata.get("resources", [])
        if isinstance(item, dict) and item.get("format") == "csv"
        and isinstance(item.get("title"), str) and RESOURCE_TITLE.fullmatch(item["title"])
    ]
    if not candidates:
        raise ValueError("Aucune diffusion CSV n'est disponible.")
    selected = max(candidates, key=lambda row: row["title"])
    source_location(selected.get("url"), selected.get("title"))
    resource_id = selected.get("id")
    if not isinstance(resource_id, str) or not RESOURCE_ID.fullmatch(resource_id):
        raise ValueError("Identifiant de ressource CSP invalide.")
    size = selected.get("filesize")
    if type(size) is not int or not 1 <= size <= CSV_MAX:
        raise ValueError("Taille de la ressource inconnue ou supérieure à 250 Mio.")
    parse_datetime(selected.get("last_modified"))
    return selected


def csv_date(value):
    if not value:
        return None
    try:
        return datetime.strptime(value.strip(), "%d/%m/%Y").date()
    except ValueError:
        return None


def read_offers(stream, today):
    oldest = today - timedelta(days=30)
    reader = csv.DictReader(stream, delimiter=";")
    if not FIELDS.issubset(reader.fieldnames or []):
        raise ValueError("Les colonnes obligatoires du CSV CSP ont changé.")
    offers = {}
    scanned = 0
    for row in reader:
        scanned += 1
        reference = (row["Référence"] or "").strip().upper()
        if not REFERENCE.fullmatch(reference):
            continue
        published = csv_date(row["Date de première publication"])
        deadline = csv_date(row["Date de fin de publication par défaut"])
        if not published or not oldest <= published <= today or (deadline and deadline < today):
            continue
        location = DEPARTMENT_FROM_LOCATION.search(row["Localisation du poste"] or "")
        department = location[1] if location and DEPARTMENT.fullmatch(location[1]) else ""
        contract = (row["Nature de contrat"] or "").strip().lower()
        telework = (row["Télétravail"] or "").strip().lower()
        worktime = (row["Temps Plein"] or "").strip().lower()
        item = {
            "reference": reference,
            "published_at": published.isoformat(),
            "deadline": deadline.isoformat() if deadline else "",
            "department": department,
            "contract": "cdi" if contract == "cdi" else "cdd" if contract.startswith("cdd ") else "unknown",
            "telework": {"oui": "possible", "non": "no"}.get(telework, "unknown"),
            "worktime": {"oui": "full", "non": "not_full"}.get(worktime, "unknown"),
        }
        existing = offers.get(reference)
        if not existing or item["published_at"] < existing["published_at"]:
            offers[reference] = item
        if len(offers) > ROW_LIMIT:
            raise ValueError("Le flux dépasse le nombre maximal de références autorisé.")
    return scanned, sorted(offers.values(), key=lambda row: (row["published_at"], row["reference"]), reverse=True)


def validate_snapshot(snapshot, today):
    if not isinstance(snapshot, dict) or set(snapshot) != {
        "schema", "dataset", "publisher", "license", "resource", "generated_at", "scanned_rows", "offers"
    }:
        raise ValueError("Structure générale du flux inconnue.")
    if type(snapshot["schema"]) is not int or snapshot["schema"] != 1 or (
        snapshot["dataset"], snapshot["publisher"], snapshot["license"]
    ) != (DATASET, "DGAFP", "lov2"):
        raise ValueError("Provenance ou version du flux inconnue.")
    generated = parse_datetime(snapshot["generated_at"]).date()
    if not today - timedelta(days=14) <= generated <= today:
        raise ValueError("Le flux n'est pas daté des quatorze derniers jours.")
    resource = snapshot["resource"]
    if not isinstance(resource, dict) or set(resource) != {"id", "url", "title", "modified_at", "sha256"}:
        raise ValueError("Métadonnées de ressource non reconnues.")
    source_location(resource["url"], resource["title"])
    modified = parse_datetime(resource["modified_at"]).date()
    if not generated - timedelta(days=21) <= modified <= generated:
        raise ValueError("Le CSV de provenance est ancien ou daté dans le futur.")
    if not isinstance(resource["id"], str) or not RESOURCE_ID.fullmatch(resource["id"]):
        raise ValueError("Référence de ressource invalide.")
    if not isinstance(resource["sha256"], str) or not HASH.fullmatch(resource["sha256"]):
        raise ValueError("Empreinte de la source invalide.")
    offers = snapshot["offers"]
    scanned = snapshot["scanned_rows"]
    if not isinstance(offers, list) or type(scanned) is not int or not 0 <= len(offers) <= min(ROW_LIMIT, scanned):
        raise ValueError("Taille du tableau d'offres invalide.")
    refs = set()
    for offer in offers:
        validate_offer(offer, generated)
        reference = offer["reference"]
        if reference in refs:
            raise ValueError("Référence répétée dans le flux.")
        refs.add(reference)
    return snapshot


def validate_offer(row, generated):
    if not isinstance(row, dict) or set(row) != OFFER_FIELDS or not all(isinstance(value, str) for value in row.values()):
        raise ValueError("Champs d'offre inconnus.")
    if not REFERENCE.fullmatch(row["reference"]):
        raise ValueError("Référence d'offre invalide.")
    if row["department"] and not DEPARTMENT.fullmatch(row["department"]):
        raise ValueError("Code départemental invalide.")
    if row["contract"] not in {"cdi", "cdd", "unknown"} or row["telework"] not in {"possible", "no", "unknown"}:
        raise ValueError("Valeur de contrat ou télétravail invalide.")
    if row["worktime"] not in {"full", "not_full", "unknown"}:
        raise ValueError("Valeur de temps de travail invalide.")
    for field in ("published_at", "deadline"):
        if (field == "published_at" or row[field]) and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", row[field]):
            raise ValueError("Date d'offre hors du format ISO.")
    published = date.fromisoformat(row["published_at"])
    deadline = date.fromisoformat(row["deadline"]) if row["deadline"] else None
    if not generated - timedelta(days=30) <= published <= generated or (deadline and deadline < generated):
        raise ValueError("Date de publication ou échéance incompatible avec l'instantané.")


def store_csv(resource, path):
    with open_public(resource["url"], {"static.data.gouv.fr"}, 35) as response, path.open("wb") as target:
        remaining = resource["filesize"]
        while chunk := response.read(256 * 1024):
            remaining -= len(chunk)
            if remaining < 0:
                raise ValueError("Taille de CSV plus grande que la valeur officielle.")
            target.write(chunk)
    if remaining:
        raise ValueError("Téléchargement CSV incomplet.")


def csv_hash(path, resource):
    if path.stat().st_size != resource["filesize"]:
        raise ValueError("Taille du CSV différente de la valeur officielle.")
    checksum = resource.get("checksum") or {}
    hash_type = checksum.get("type")
    expected = checksum.get("value")
    if hash_type not in {"sha1", "sha256"} or not isinstance(expected, str):
        raise ValueError("Empreinte officielle du CSV manquante.")
    strong = hashlib.sha256()
    official = hashlib.new(hash_type, usedforsecurity=False)
    with path.open("rb") as source:
        while chunk := source.read(256 * 1024):
            strong.update(chunk)
            official.update(chunk)
    if official.hexdigest() != expected.lower():
        raise ValueError("Le CSV ne correspond pas à l'empreinte publiée par data.gouv.fr.")
    return strong.hexdigest()


def build(path, resource, now):
    stamp = csv_hash(path, resource)
    with path.open(encoding="utf-8-sig", newline="") as source:
        scanned, offers = read_offers(source, now.date())
    return validate_snapshot({
        "schema": 1,
        "dataset": DATASET,
        "publisher": "DGAFP",
        "license": "lov2",
        "resource": {
            "id": resource["id"], "url": resource["url"], "title": resource["title"],
            "modified_at": resource["last_modified"], "sha256": stamp,
        },
        "generated_at": now.isoformat(),
        "scanned_rows": scanned,
        "offers": offers,
    }, now.date())


def collect(output, provided_csv=None):
    catalogue = json.loads(fetch_bytes(CATALOGUE, {"www.data.gouv.fr"}, 4 * 1024**2))
    resource = choose_resource(catalogue)
    now = datetime.now(timezone.utc)
    if now.date() - parse_datetime(resource["last_modified"]).date() > timedelta(days=21):
        raise ValueError("L'export public de la DGAFP est indisponible depuis plus de trois semaines.")
    with tempfile.TemporaryDirectory(prefix="csp-public-") as directory:
        path = provided_csv or Path(directory) / "offers.csv"
        if not provided_csv:
            store_csv(resource, path)
        snapshot = build(path, resource, now)
    payload = json.dumps(snapshot, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode()
    compressed = gzip.compress(payload, mtime=0)
    if len(payload) > JSON_MAX or len(compressed) > COMPRESSED_MAX:
        raise ValueError("Instantané supérieur à la limite locale ou GitHub.")
    output.write_bytes(compressed)
    print(f"{snapshot['scanned_rows']} lignes examinées, {len(snapshot['offers'])} références publiables, {len(compressed)} octets.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(ASSET))
    parser.add_argument("--csv", type=Path, help="Réutiliser le CSV officiel déjà téléchargé et vérifier son empreinte.")
    args = parser.parse_args()
    collect(args.output, args.csv)

