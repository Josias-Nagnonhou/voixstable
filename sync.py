"""
Synchronisation des réglages (voix, noms, dictionnaire, clé API, historique…) entre appareils.

Le navigateur envoie tout son état ici ; un autre PC ou téléphone le récupère en ouvrant le site.
Stockage, du plus simple au plus sûr :
  1. un disque permanent Render monté sur SYNC_DIR (par défaut /var/data) ;
  2. sinon le dossier « VoixStable » du Google Drive, s'il est connecté ;
  3. sinon la mémoire du serveur (perdue au redémarrage) : on le signale à l'utilisateur.
"""
import json
import logging
import os
import threading
import time

import requests

import gdrive as G

log = logging.getLogger("voixstable.sync")
SYNC_DIR = os.environ.get("SYNC_DIR", "/var/data")
NAME = "voixstable-reglages.json"
MAX_BYTES = 4 * 1024 * 1024
_lock = threading.Lock()
_mem = {"data": None, "updated": 0}
_drive_id = {"id": None}


def _disk_path():
    if os.path.isdir(SYNC_DIR) and os.access(SYNC_DIR, os.W_OK):
        return os.path.join(SYNC_DIR, NAME)
    return None


def storage():
    if _disk_path():
        return "disque"
    if G.connected():
        return "drive"
    return "memoire"


# ---------------------------------------------------------------- Google Drive
def _drive_find():
    if _drive_id["id"]:
        return _drive_id["id"]
    r = G._check(requests.get(f"{G.API}/files", headers=G._h(), params={
        "q": f"name = '{NAME}' and '{G.folder_id()}' in parents and trashed = false",
        "fields": "files(id)", "spaces": "drive"}, timeout=30))
    files = r.json().get("files", [])
    _drive_id["id"] = files[0]["id"] if files else None
    return _drive_id["id"]


def _drive_read():
    fid = _drive_find()
    if not fid:
        return None
    r = G._check(requests.get(f"{G.API}/files/{fid}", params={"alt": "media"}, headers=G._h(), timeout=60))
    return r.json()


def _drive_write(doc):
    body = json.dumps(doc, ensure_ascii=False).encode()
    fid = _drive_find()
    if fid:
        G._check(requests.patch(f"{G.UPLOAD}/files/{fid}", params={"uploadType": "media"},
                                headers=G._h({"Content-Type": "application/json"}), data=body, timeout=60))
        return
    meta = {"name": NAME, "parents": [G.folder_id()], "mimeType": "application/json"}
    boundary = "vsboundary"
    multipart = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
                 f"{json.dumps(meta)}\r\n--{boundary}\r\nContent-Type: application/json\r\n\r\n").encode() \
        + body + f"\r\n--{boundary}--".encode()
    r = G._check(requests.post(f"{G.UPLOAD}/files", params={"uploadType": "multipart", "fields": "id"},
                               headers=G._h({"Content-Type": f"multipart/related; boundary={boundary}"}),
                               data=multipart, timeout=60))
    _drive_id["id"] = r.json()["id"]


# ---------------------------------------------------------------- Lecture / écriture
def read():
    with _lock:
        p = _disk_path()
        if p:
            if os.path.exists(p):
                try:
                    return json.load(open(p, encoding="utf-8"))
                except Exception as e:
                    log.warning("Réglages illisibles sur le disque : %s", e)
            return None
        if G.connected():
            try:
                doc = _drive_read()
                if doc:
                    _mem.update(doc)
                return doc
            except Exception as e:
                log.warning("Lecture des réglages dans le Drive impossible : %s", e)
        return _mem if _mem["data"] is not None else None


def write(data, updated):
    doc = {"data": data, "updated": int(updated or time.time() * 1000)}
    raw = json.dumps(doc, ensure_ascii=False)
    if len(raw.encode()) > MAX_BYTES:
        raise ValueError("Réglages trop volumineux pour être synchronisés.")
    with _lock:
        _mem.update(doc)
        p = _disk_path()
        if p:
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(raw)
            os.replace(tmp, p)
        elif G.connected():
            _drive_write(doc)
    return doc["updated"]
