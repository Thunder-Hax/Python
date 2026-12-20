#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Magnet.py - Gestionnaire de magnets torrent avec interface (tkinter)

Dépendance : libtorrent 2.x (installée automatiquement si possible).

Utilisation :
    Magnet.py -magnet "magnet:?xt=urn:btih:..."

Chaque lancement avec -magnet ajoute UN seul lien, le démarre immédiatement
et l'enregistre dans magnets.json. Relancer Magnet.py avec un autre lien
ajoute un autre torrent sans remplacer les précédents.

Options : -auto, -invisible, -show, -quit.

Les torrents existants, téléchargements et données de reprise sont conservés.
"""

import argparse
import base64
import json
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

SCRIPT_DIR = Path(__file__).resolve().parent     # jamais System32
LOG_FILE = SCRIPT_DIR / "Magnet.log"

# pythonw n'a pas de console : évite les plantages sur print()
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")


def log(msg):
    """Affiche et écrit dans Magnet.log."""
    line = time.strftime("%Y-%m-%d %H:%M:%S  ") + str(msg)
    print(line)
    try:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > 500_000:
            LOG_FILE.unlink()
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def show_fatal(title, text):
    """Erreur visible même en double-clic (fenêtre + Magnet_error.log)."""
    try:
        (SCRIPT_DIR / "Magnet_error.log").write_text(text, encoding="utf-8")
    except Exception:
        pass
    print(text)
    try:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(title, text)
        root.destroy()
    except Exception:
        pass


# ----------------------------------------------------------------------------
# Mode invisible : relance sans console (pythonw) puis ferme la console
# ----------------------------------------------------------------------------
def read_invisible_setting():
    try:
        data = json.loads((SCRIPT_DIR / "magnets.json").read_text(encoding="utf-8"))
        return bool(data.get("settings", {}).get("invisible", False))
    except Exception:
        return False


def has_console():
    if os.name != "nt":
        return False
    try:
        import ctypes
        return bool(ctypes.windll.kernel32.GetConsoleWindow())
    except Exception:
        return False


def detach_if_invisible():
    """Mode invisible demandé et une console est ouverte -> on se relance avec
    pythonw.exe (aucune fenêtre) et on ferme cette console."""
    if os.name != "nt" or "-show" in sys.argv or "-quit" in sys.argv:
        return
    if not ("-invisible" in sys.argv or read_invisible_setting()):
        return
    if not has_console():
        return                                  # déjà sans console
    pyw = Path(sys.executable).with_name("pythonw.exe")
    if not pyw.exists():
        return
    try:
        subprocess.Popen(
            [str(pyw), str(Path(__file__).resolve())] + sys.argv[1:],
            creationflags=0x00000008 | 0x00000200,   # DETACHED | NEW_GROUP
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, close_fds=True)
    except Exception:
        return
    sys.exit(0)


log("Lancement brut, sys.argv = " + repr([a[:60] for a in sys.argv]))
if os.name == "nt":
    try:
        import ctypes
        ctypes.windll.kernel32.GetCommandLineW.restype = ctypes.c_wchar_p
        log("Ligne de commande Windows = " + ctypes.windll.kernel32.GetCommandLineW()[:300])
    except Exception:
        pass
detach_if_invisible()


# ----------------------------------------------------------------------------
# libtorrent : import, sinon autre version de Python, sinon pip
# ----------------------------------------------------------------------------
def _run(cmd):
    try:
        # CREATE_NO_WINDOW : sans ça, depuis pythonw (aucune console), chaque
        # py.exe / python.exe lancé ouvre une fenêtre cmd visible.
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        return subprocess.run(cmd, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL,
                              creationflags=flags).returncode
    except Exception:
        return 1


def ensure_libtorrent():
    import importlib
    try:
        import libtorrent
        return libtorrent
    except ImportError:
        pass

    ver = f"{sys.version_info.major}.{sys.version_info.minor}"
    others = []
    if os.name == "nt" and shutil.which("py"):
        others = [v for v in ("3.13", "3.12", "3.11", "3.10")
                  if v != ver and _run(["py", f"-{v}", "-c", "import sys"]) == 0]

    def relaunch(v):
        flags = 0
        kw = {}
        if os.name == "nt" and ("-invisible" in sys.argv or not has_console()
                                or read_invisible_setting()):
            flags = subprocess.CREATE_NO_WINDOW
            kw = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                      stderr=subprocess.DEVNULL)
        log(f"Relance avec Python {v} | arguments : "
            + repr([a[:60] for a in sys.argv[1:]]))
        subprocess.Popen(["py", f"-{v}"] + sys.argv, creationflags=flags, **kw)
        sys.exit(0)

    for v in others:                       # une autre version l'a déjà
        if _run(["py", f"-{v}", "-c", "import libtorrent"]) == 0:
            relaunch(v)

    print(f"libtorrent absent pour Python {ver}, installation (pip)...")
    _run([sys.executable, "-m", "pip", "install", "--only-binary=:all:",
          "libtorrent"])
    importlib.invalidate_caches()
    try:
        import libtorrent
        return libtorrent
    except ImportError:
        print(f"Pas de libtorrent disponible pour Python {ver}.")

    for v in others:                       # installation ailleurs + relance
        print(f"Installation de libtorrent pour Python {v}...")
        if _run(["py", f"-{v}", "-m", "pip", "install",
                 "--only-binary=:all:", "libtorrent"]) == 0:
            relaunch(v)
    return None


lt = ensure_libtorrent()
if lt is None:
    show_fatal(
        "libtorrent introuvable",
        "Impossible d'installer libtorrent.\n\n"
        "Installe Python 3.13 (python.org/downloads) puis relance Magnet.py :\n"
        "le script s'installera et se relancera tout seul avec cette version.")
    sys.exit(1)

DOWNLOAD_DIR = SCRIPT_DIR / "download"
RESUME_DIR = DOWNLOAD_DIR / ".resume"
STATE_FILE = SCRIPT_DIR / "magnets.json"
AUTOSAVE_SECONDS = 30

STATES = {0: "File d'attente", 1: "Vérification", 2: "Métadonnées…",
          3: "Téléchargement", 4: "Terminé", 5: "Partage", 6: "Allocation",
          7: "Vérification reprise"}


# ----------------------------------------------------------------------------
# Utilitaires
# ----------------------------------------------------------------------------
def human_size(n):
    n = float(n)
    for unit in ("o", "Ko", "Mo", "Go", "To"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "o" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} Po"


def hash_from_magnet(uri):
    m = re.search(r"xt=urn:btih:([0-9a-zA-Z]+)", uri)
    if not m:
        return None
    h = m.group(1)
    if len(h) == 32:
        try:
            return base64.b32decode(h.upper()).hex()
        except Exception:
            pass
    return h.lower()


def _clean_hash(value):
    v = str(value).lower()
    return v if v and set(v) != {"0"} else None


def hash_of_params(params, magnet=""):
    for getter in (lambda: params.info_hashes.get_best(),
                   lambda: params.info_hashes.v1,
                   lambda: params.info_hash):
        try:
            v = _clean_hash(getter())
            if v:
                return v
        except Exception:
            pass
    return hash_from_magnet(magnet) or ""


def hash_of_handle(handle):
    for getter in (lambda: handle.info_hashes().get_best(),
                   lambda: handle.info_hashes().v1,
                   lambda: handle.info_hash()):
        try:
            v = _clean_hash(getter())
            if v:
                return v
        except Exception:
            pass
    return ""


def is_paused(handle):
    try:
        return bool(handle.flags() & lt.torrent_flags.paused)
    except Exception:
        try:
            return bool(handle.status().paused)
        except Exception:
            return False


def resume_flags(only_if_modified):
    flags = None
    names = ["save_info_dict"] + (["only_if_modified"] if only_if_modified else [])
    for n in names:
        v = getattr(lt.torrent_handle, n, None)
        if v is not None:
            flags = v if flags is None else (flags | v)
    return flags


# ----------------------------------------------------------------------------
# Instance unique : un nouveau lancement transmet ses ordres au premier
# ----------------------------------------------------------------------------
IPC_HOST, IPC_PORT = "127.0.0.1", 47811


def ipc_send(msg):
    try:
        with socket.create_connection((IPC_HOST, IPC_PORT), timeout=3) as s:
            s.sendall((json.dumps(msg) + "\n").encode("utf-8"))
        return True
    except OSError:
        return False


class IpcServer:
    def __init__(self):
        self.q = queue.Queue()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind((IPC_HOST, IPC_PORT))        # OSError si déjà lancé
        self.sock.listen(5)
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            try:
                conn.settimeout(3)
                data = b""
                while not data.endswith(b"\n") and len(data) < 1_000_000:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    data += chunk
                self.q.put(json.loads(data.decode("utf-8")))
            except Exception:
                pass
            finally:
                conn.close()


# ----------------------------------------------------------------------------
# Gestionnaire torrent (sans GUI)
# ----------------------------------------------------------------------------
class TorrentManager:
    def __init__(self):
        DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
        RESUME_DIR.mkdir(parents=True, exist_ok=True)
        log(f"Dossier de téléchargement : {DOWNLOAD_DIR}")

        self.ses = lt.session({
            "listen_interfaces": "0.0.0.0:6881,[::]:6881",
            "enable_dht": True,
            "enable_lsd": True,
            "dht_bootstrap_nodes": "router.bittorrent.com:6881,"
                                   "router.utorrent.com:6881,"
                                   "dht.transmissionbt.com:6881",
        })
        self.handles = {}       # hash -> torrent_handle
        self.entries = {}       # hash -> {"magnet","name","paused"}
        self.pending_resume = 0
        self.settings = {"invisible": False}
        self._disk_invisible = False          # dernière valeur connue dans le JSON

    # ---------- JSON ----------
    def load_json(self):
        if not STATE_FILE.exists():
            log(f"{STATE_FILE.name} n'existe pas encore.")
            return
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception as e:
            log(f"Lecture de {STATE_FILE.name} impossible : {e}")
            return
        self.settings.update(data.get("settings", {}))
        self._disk_invisible = bool(self.settings.get("invisible", False))
        items = data.get("torrents", [])
        log(f"{STATE_FILE.name} chargé : {len(items)} torrent(s)")
        for item in items:
            magnet = item.get("magnet")
            if magnet:
                try:
                    self.add(magnet, paused=item.get("paused", False),
                             name=item.get("name", ""))
                except Exception:
                    log("Chargement d'un torrent impossible :\n"
                        + traceback.format_exc())

    def save_json(self):
        # Si tu as modifié "invisible" à la main dans magnets.json pendant que
        # le script tourne, on garde ta valeur au lieu de l'écraser.
        try:
            on_disk = bool(json.loads(STATE_FILE.read_text(encoding="utf-8"))
                           .get("settings", {}).get("invisible", False))
            if on_disk != self._disk_invisible:
                self.settings["invisible"] = on_disk
        except Exception:
            pass
        self._disk_invisible = bool(self.settings.get("invisible", False))
        data = {"settings": self.settings,
                "torrents": [{"hash": h, **e} for h, e in self.entries.items()]}
        try:
            tmp = STATE_FILE.parent / (STATE_FILE.name + ".tmp")
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False),
                           encoding="utf-8")
            os.replace(tmp, STATE_FILE)
        except Exception:
            log("Écriture de magnets.json impossible :\n" + traceback.format_exc())

    # ---------- Ajout / suppression ----------
    def add(self, magnet, paused=False, name=""):
        magnet = magnet.strip()
        try:
            params = lt.parse_magnet_uri(magnet)
        except Exception as e:
            raise ValueError(f"Magnet invalide : {e}")

        key = hash_of_params(params, magnet)
        if not key:
            raise ValueError("Magnet invalide : hash introuvable")
        # Sécurité : si libtorrent donne la même clé à deux magnets dont le
        # hash écrit dans le lien est différent, on utilise le hash du lien.
        txt = hash_from_magnet(magnet)
        if key in self.entries:
            old_txt = hash_from_magnet(self.entries[key].get("magnet", ""))
            if txt and old_txt and txt != old_txt:
                log(f"ATTENTION : même clé {key} pour deux liens différents "
                    f"({old_txt} / {txt}) -> clé = {txt}")
                key = txt
        log(f"Magnet reçu : hash du lien = {txt} | clé = {key}")
        dn = params.name or name

        if key in self.handles:
            h = self.handles[key]
            entry = self.entries[key]
            if len(magnet) > len(entry["magnet"]):      # magnet plus complet
                entry["magnet"] = magnet
                if params.name:
                    entry["name"] = params.name
                for t in params.trackers:
                    try:
                        h.add_tracker({"url": t})
                    except Exception:
                        pass
                self.save_json()
                log(f"Torrent déjà présent, magnet complété : {key}")
            return key

        resume_file = RESUME_DIR / f"{key}.fastresume"
        if resume_file.exists():                        # reprise des fragments
            try:
                params = lt.read_resume_data(resume_file.read_bytes())
                log(f"Reprise avec les fragments existants : {key}")
            except Exception:
                params = lt.parse_magnet_uri(magnet)

        params.save_path = str(DOWNLOAD_DIR)
        handle = self.ses.add_torrent(params)
        try:
            handle.unset_flags(lt.torrent_flags.auto_managed)
        except Exception:
            pass
        if paused:
            handle.pause()
        else:
            handle.resume()

        self.handles[key] = handle
        self.entries[key] = {"magnet": magnet, "name": dn, "paused": paused}
        self.save_json()
        log(f"Torrent ajouté : {dn or key} ({key})")
        return key

    def remove(self, key, delete_files=False):
        handle = self.handles.pop(key, None)
        self.entries.pop(key, None)
        if handle is not None:
            if delete_files:
                self.ses.remove_torrent(handle, lt.session.delete_files)
            else:
                self.ses.remove_torrent(handle)
        rf = RESUME_DIR / f"{key}.fastresume"
        if rf.exists():
            rf.unlink()
        self.save_json()
        log(f"Torrent supprimé : {key} (fichiers : {delete_files})")

    def start(self, key):
        h = self.handles.get(key)
        if h:
            h.resume()
            self.entries[key]["paused"] = False
            self.save_json()

    def pause(self, key):
        h = self.handles.get(key)
        if h:
            h.pause()
            self.entries[key]["paused"] = True
            self.request_resume(key)
            self.save_json()

    # ---------- Données de reprise ----------
    def key_of_handle(self, handle):
        for k, h in self.handles.items():
            try:
                if h == handle:
                    return k
            except Exception:
                pass
        return hash_of_handle(handle)

    def request_resume(self, key, only_if_modified=False):
        h = self.handles.get(key)
        if h is None or not h.is_valid():
            return
        if only_if_modified and not h.need_save_resume_data():
            return
        flags = resume_flags(only_if_modified)
        if flags is None:
            h.save_resume_data()
        else:
            h.save_resume_data(flags)
        self.pending_resume += 1

    def request_resume_all(self, only_if_modified=False):
        for key in list(self.handles):
            self.request_resume(key, only_if_modified)

    def process_alerts(self):
        for a in self.ses.pop_alerts():
            if isinstance(a, lt.save_resume_data_alert):
                self.pending_resume = max(0, self.pending_resume - 1)
                key = self.key_of_handle(a.handle)
                try:
                    buf = lt.write_resume_data_buf(a.params)
                    rf = RESUME_DIR / f"{key}.fastresume"
                    tmp = RESUME_DIR / f"{key}.tmp"
                    tmp.write_bytes(buf)
                    os.replace(tmp, rf)
                except Exception as e:
                    log(f"Erreur écriture reprise : {e}")

            elif isinstance(a, lt.save_resume_data_failed_alert):
                self.pending_resume = max(0, self.pending_resume - 1)

            elif isinstance(a, lt.metadata_received_alert):
                key = self.key_of_handle(a.handle)
                st = a.handle.status()
                if key in self.entries:
                    self.entries[key]["name"] = st.name
                    self.save_json()
                    log(f"[nom trouvé] {st.name}")
                self.request_resume(key)

            elif isinstance(a, lt.torrent_finished_alert):
                self.request_resume(self.key_of_handle(a.handle))

    def shutdown(self, timeout=10):
        """Sauvegarde noms + fragments, puis laisse quitter."""
        for key, h in self.handles.items():
            try:
                if h.is_valid():
                    self.entries[key]["name"] = (h.status().name
                                                 or self.entries[key]["name"])
            except Exception:
                pass
        self.save_json()
        self.request_resume_all()
        deadline = time.time() + timeout
        while self.pending_resume > 0 and time.time() < deadline:
            self.ses.wait_for_alert(500)
            self.process_alerts()
        log("Arrêt : fragments sauvegardés.")

    # ---------- Statut ----------
    def info(self, key):
        h = self.handles.get(key)
        if h is None or not h.is_valid():
            return None
        st = h.status()
        entry = self.entries[key]
        if st.has_metadata:
            name = st.name
            entry["name"] = name
        else:
            name = entry.get("name") or "(récupération du nom…)"
        state = "En pause" if is_paused(h) else STATES.get(int(st.state),
                                                           str(st.state))
        return {
            "name": name,
            "size": human_size(st.total_wanted) if st.has_metadata else "?",
            "progress": f"{st.progress * 100:.1f} %",
            "state": state,
            "down": human_size(st.download_rate) + "/s",
            "up": human_size(st.upload_rate) + "/s",
            "peers": st.num_peers,
        }


# ----------------------------------------------------------------------------
# Interface
# ----------------------------------------------------------------------------
class App(tk.Tk):
    COLUMNS = (("name", "Nom", 360), ("size", "Taille", 80),
               ("progress", "Progression", 90), ("state", "État", 130),
               ("down", "↓", 90), ("up", "↑", 90), ("peers", "Pairs", 50))

    def __init__(self, manager, args, ipc):
        super().__init__()
        hidden = (args.invisible or read_invisible_setting()) and not args.show
        if hidden:
            self.withdraw()                   # avant tout : pas de flash
        self.title("Magnet.py - Gestionnaire de torrents")
        self.geometry("1000x480")
        self.mgr = manager
        self.ipc = ipc
        self.invisible = hidden
        self.var_hidden = tk.BooleanVar(value=read_invisible_setting())
        self.closing = False
        self._last_save = time.time()
        self._errors_logged = set()

        top = ttk.Frame(self, padding=6)
        top.pack(fill="x")
        ttk.Label(top, text="Magnet :").pack(side="left")
        self.entry = ttk.Entry(top)
        self.entry.pack(side="left", fill="x", expand=True, padx=6)
        self.entry.bind("<Return>", lambda e: self.on_add())
        ttk.Button(top, text="Ajouter", command=self.on_add).pack(side="left")
        ttk.Button(top, text="📋 Coller + ajouter",
                   command=self.on_paste).pack(side="left", padx=(4, 0))

        bar = ttk.Frame(self, padding=(6, 0))
        bar.pack(fill="x")
        ttk.Button(bar, text="▶ Démarrer", command=self.on_start).pack(side="left")
        ttk.Button(bar, text="⏸ Pause", command=self.on_pause).pack(side="left", padx=4)
        ttk.Button(bar, text="🗑 Supprimer", command=self.on_remove).pack(side="left")
        ttk.Checkbutton(bar, text="Démarrer masqué (relancer le script pour "
                        "réafficher)", variable=self.var_hidden,
                        command=self.on_toggle_hidden).pack(side="left", padx=14)
        ttk.Button(bar, text="⏻ Quitter", command=self.do_quit).pack(side="right")
        ttk.Button(bar, text="🙈 Masquer",
                   command=self.hide_window).pack(side="right", padx=4)
        ttk.Button(bar, text="📂 Ouvrir dossier",
                   command=self.on_open).pack(side="right", padx=4)

        self.tree = ttk.Treeview(self, columns=[c[0] for c in self.COLUMNS],
                                 show="headings", selectmode="extended")
        for cid, title, width in self.COLUMNS:
            self.tree.heading(cid, text=title)
            self.tree.column(cid, width=width,
                             anchor="w" if cid == "name" else "center")
        self.tree.pack(fill="both", expand=True, padx=6, pady=6)

        self.status = ttk.Label(self, anchor="w", padding=4,
                                text=f"Dossier : {DOWNLOAD_DIR}")
        self.status.pack(fill="x")
        self.protocol("WM_DELETE_WINDOW", self.on_close)

        # Charge les torrents existants, puis ajoute le seul magnet reçu.
        self.mgr.load_json()
        if args.invisible and not args.show:
            self.mgr.settings["invisible"] = True
            self.var_hidden.set(True)
            self.mgr.save_json()
        else:
            self.var_hidden.set(bool(self.mgr.settings.get("invisible")))
        last = self.add_magnet(args.magnet, start=True) if args.magnet else None
        if args.auto and not args.magnet:
            for k in list(self.mgr.handles):
                self.mgr.start(k)
        self.refresh()
        if last and self.tree.exists(last):
            self.tree.selection_set(last)

        self.after(1000, self.tick)

    # ---------- Ajout commun ----------
    def add_magnet(self, magnet, start=True):
        """start=False : ajouté en pause (cas de -magnet sans -auto)."""
        try:
            key = self.mgr.add(magnet, paused=not start)
        except Exception as e:
            log("Échec de l'ajout :\n" + traceback.format_exc())
            self.report_error(f"Ajout impossible : {e}")
            return None
        if start and self.mgr.entries[key].get("paused"):
            self.mgr.start(key)
        name = self.mgr.entries[key].get("name") or key
        etat = "démarré" if not self.mgr.entries[key].get("paused") else "en pause"
        log(f"Magnet pris en compte ({etat}) : {name}")
        self.status.config(text=f"Ajouté ({etat}) : {name}")
        return key

    def report_error(self, text):
        log("Erreur : " + text)
        if self.state() != "withdrawn":
            messagebox.showerror("Magnet", text)

    # ---------- Actions ----------
    def selected(self):
        return list(self.tree.selection())

    def on_add(self):
        magnet = self.entry.get().strip()
        if not magnet.startswith("magnet:"):
            messagebox.showwarning("Magnet", "Entre un lien magnet valide.")
            return
        key = self.add_magnet(magnet)
        if key:
            self.entry.delete(0, "end")
            self.refresh()
            self.tree.selection_set(key)

    def on_paste(self):
        try:
            text = self.clipboard_get().strip()
        except tk.TclError:
            text = ""
        if not text.startswith("magnet:"):
            messagebox.showwarning("Magnet",
                                   "Le presse-papiers ne contient pas de lien magnet.")
            return
        self.entry.delete(0, "end")
        self.entry.insert(0, text)
        self.on_add()

    def on_toggle_hidden(self):
        self.mgr.settings["invisible"] = bool(self.var_hidden.get())
        self.mgr.save_json()
        log(f"Démarrer masqué : {self.mgr.settings['invisible']}")

    def hide_window(self):
        self.invisible = True                 # la croix masque aussi, ne quitte pas
        self.withdraw()

    def on_start(self):
        for k in self.selected():
            self.mgr.start(k)

    def on_pause(self):
        for k in self.selected():
            self.mgr.pause(k)

    def on_remove(self):
        sel = self.selected()
        if not sel:
            return
        ans = messagebox.askyesnocancel(
            "Supprimer",
            "Supprimer aussi les fichiers téléchargés ?\n\n"
            "Oui = torrent + fichiers\nNon = torrent seulement")
        if ans is None:
            return
        for k in sel:
            self.mgr.remove(k, delete_files=ans)
            if self.tree.exists(k):
                self.tree.delete(k)

    def on_open(self):
        path = str(DOWNLOAD_DIR)
        if sys.platform.startswith("win"):
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])

    # ---------- Boucle ----------
    def refresh(self):
        for key in list(self.mgr.handles):
            try:
                info = self.mgr.info(key)
            except Exception as e:
                if key not in self._errors_logged:
                    self._errors_logged.add(key)
                    log("Lecture du statut impossible :\n" + traceback.format_exc())
                info = {"name": self.mgr.entries.get(key, {}).get("name") or key,
                        "size": "?", "progress": "?", "state": f"Erreur : {e}",
                        "down": "", "up": "", "peers": ""}
            if info is None:
                continue
            values = [info[c[0]] for c in self.COLUMNS]
            if self.tree.exists(key):
                self.tree.item(key, values=values)
            else:
                self.tree.insert("", "end", iid=key, values=values)
        for iid in self.tree.get_children():
            if iid not in self.mgr.handles:
                self.tree.delete(iid)

    def handle_ipc(self):
        if not self.ipc:
            return
        while True:
            try:
                msg = self.ipc.q.get_nowait()
            except queue.Empty:
                return
            if msg.get("quit"):
                self.do_quit()
                return
            auto = bool(msg.get("auto"))
            # Compatibilité avec les anciennes instances qui attendent
            # "magnets" (liste), ainsi qu'avec les nouvelles ("magnet").
            incoming = msg.get("magnets", [])
            magnet = msg.get("magnet")
            if magnet:
                incoming = list(incoming) + [magnet]
            for item in incoming:
                if isinstance(item, str) and item.startswith("magnet:"):
                    self.add_magnet(item, start=True)
            if auto and not incoming:
                for k in list(self.mgr.handles):
                    self.mgr.start(k)
            if msg.get("show"):
                self.deiconify()
                self.lift()
                self.focus_force()
            elif msg.get("hide"):
                self.hide_window()                # -invisible sur instance ouverte

    def tick(self):
        try:
            self.mgr.process_alerts()
            self.handle_ipc()
            self.refresh()
            if time.time() - self._last_save > AUTOSAVE_SECONDS:
                self.mgr.request_resume_all(only_if_modified=True)
                self.mgr.save_json()
                self.var_hidden.set(bool(self.mgr.settings.get("invisible")))
                self._last_save = time.time()
        except Exception:
            log("Erreur dans la boucle :\n" + traceback.format_exc())
        finally:
            if not self.closing:
                self.after(1000, self.tick)

    # ---------- Fermeture ----------
    def on_close(self):
        if self.invisible:
            self.withdraw()                    # reste actif en arrière-plan
        else:
            self.do_quit()

    def do_quit(self):
        self.closing = True
        self.status.config(text="Sauvegarde des fragments…")
        self.update_idletasks()
        self.mgr.shutdown()
        self.destroy()


# ----------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(prog="Magnet.py", allow_abbrev=False)
    parser.add_argument("-magnet", metavar="MAGNET",
                        help="un seul lien magnet à ajouter et démarrer")
    parser.add_argument("-auto", action="store_true",
                        help="démarre tous les torrents déjà enregistrés")
    parser.add_argument("-invisible", action="store_true", help="sans fenêtre")
    parser.add_argument("-show", action="store_true", help="affiche la fenêtre")
    parser.add_argument("-quit", action="store_true", help="ferme l'instance")
    args = parser.parse_args()
    if args.magnet and not args.magnet.startswith("magnet:"):
        parser.error("-magnet doit être suivi d'un lien magnet valide")

    log(f"Démarrage Python {sys.version_info.major}.{sys.version_info.minor} | "
        f"magnet fourni : {bool(args.magnet)} | auto={args.auto} | "
        f"invisible={args.invisible}")
    log("Arguments reçus : " + " ".join(a[:40] for a in sys.argv[1:]))

    if args.quit:
        if not ipc_send({"quit": True}):
            log("Aucune instance en cours.")
        return

    try:
        ipc = IpcServer()
    except OSError:
        # Envoyer les deux formats pour rester compatible avec une
        # instance déjà ouverte d'une ancienne version du script.
        msg = {"magnet": args.magnet,
               "magnets": [args.magnet] if args.magnet else [],
               "auto": args.auto,
               "show": args.show or not args.invisible,
               "hide": args.invisible and not args.show}
        if ipc_send(msg):
            log("Instance déjà en cours : ordres transmis, cette fenêtre se ferme.")
            return
        ipc = None

    manager = TorrentManager()
    app = App(manager, args, ipc)
    app.mainloop()


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        show_fatal("Magnet.py - Erreur", traceback.format_exc())
