import os
import sys
import json
import time
import zipfile
import subprocess
import tempfile
import shutil
import threading
import importlib
import urllib.request
import urllib.parse
import urllib.error

import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

try:
    import numpy as np
except ImportError:
    np = None

try:
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None
except ImportError:
    Image = None


# ----------------------------------------------------------------------------
# Dossiers / fichiers par defaut, a cote du script
# ----------------------------------------------------------------------------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
IMAGES_DIR = os.path.join(BASE_DIR, "images")       # images telechargees (persistantes)
ARCHIVES_DIR = os.path.join(BASE_DIR, "archives")   # dossier propose par defaut dans "Enregistrer sous"
CONFIG_FILE_DEFAUT = os.path.join(BASE_DIR, "config.json")
URLS_FILE_DEFAUT = os.path.join(BASE_DIR, "urls.json")

DEFAULT_GEOMETRY = "940x840"
DEFAULT_MINSIZE = (900, 740)


# ----------------------------------------------------------------------------
# Fonctions utilitaires (logique "metier", independantes de l'UI)
# ----------------------------------------------------------------------------
def decoder_archive_stream(src, dst_archive, strip_rows=256, progress=None):
    """Reconstruit le fichier binaire original cache dans l'image (1 bit/pixel,
    somme RGB < 384 -> bit 1, sinon 0) et l'ecrit directement dans le fichier
    de destination (.7z, .zip, ou tout autre format).
    Ecriture bande par bande (memoire identique). Identique au script d'origine."""
    if Image is None:
        raise ImportError("Pillow est requis : pip install pillow")
    if np is None:
        raise ImportError("numpy est requis : pip install numpy")

    img = Image.open(src)
    largeur, hauteur = img.size
    total_pixels = largeur * hauteur

    fd, tmp_out = tempfile.mkstemp(suffix=".out")
    os.close(fd)

    try:
        with open(tmp_out, "wb") as out:
            acc = 0
            nb_bits = 0
            pixels_vus = 0

            for y in range(0, hauteur, strip_rows):
                h = min(strip_rows, hauteur - y)
                bande = img.crop((0, y, largeur, y + h)).convert("RGB")
                arr = np.asarray(bande, dtype=np.uint8)
                somme = (arr[:, :, 0].astype(np.uint32)
                         + arr[:, :, 1].astype(np.uint32)
                         + arr[:, :, 2].astype(np.uint32))
                bits = (somme < 384).flatten()
                for b in bits:
                    acc = (acc << 1) | int(b)
                    nb_bits += 1
                    if nb_bits == 8:
                        out.write(bytes((acc,)))
                        acc = 0
                        nb_bits = 0
                pixels_vus += largeur * h
                if progress:
                    progress(min(100, int(pixels_vus / total_pixels * 100)))

            if nb_bits > 0:
                acc <<= (8 - nb_bits)
                out.write(bytes((acc,)))

            out.flush()
            os.fsync(out.fileno())

        shutil.copyfile(tmp_out, dst_archive)

        if progress:
            progress(100)
        return largeur, hauteur
    finally:
        if os.path.exists(tmp_out):
            os.remove(tmp_out)


def chemin_disponible(dossier, nom_fichier):
    """Retourne un chemin libre dans `dossier` pour `nom_fichier`, en ajoutant
    _1, _2... en cas de collision, pour ne jamais ecraser un fichier existant."""
    os.makedirs(dossier, exist_ok=True)
    base, ext = os.path.splitext(nom_fichier)
    candidat = os.path.join(dossier, nom_fichier)
    i = 1
    while os.path.exists(candidat):
        candidat = os.path.join(dossier, f"{base}_{i}{ext}")
        i += 1
    return candidat


def nom_depuis_url(url):
    """Derive un nom de fichier propre a partir d'une URL."""
    chemin = urllib.parse.urlparse(url).path.rstrip("/")
    nom = os.path.splitext(os.path.basename(chemin))[0] or "image"
    nom = "".join(c if (c.isalnum() or c in "-_.") else "_" for c in nom)
    return nom or "image"


def attendre_fichier_stable(chemin, intervalle=0.3, max_attentes=15):
    """Attend que la taille du fichier ne bouge plus (telechargement/ecriture
    bien termines, meme si un antivirus ou le systeme verrouille le fichier
    quelques instants juste apres sa creation)."""
    taille_prec = -1
    stable_count = 0
    for _ in range(max_attentes):
        if not os.path.exists(chemin):
            time.sleep(intervalle)
            continue
        try:
            taille = os.path.getsize(chemin)
        except OSError:
            time.sleep(intervalle)
            continue
        if taille == taille_prec and taille > 0:
            stable_count += 1
            if stable_count >= 2:
                return True
        else:
            stable_count = 0
        taille_prec = taille
        time.sleep(intervalle)
    return os.path.exists(chemin) and os.path.getsize(chemin) > 0


def detect_format(chemin):
    """Devine le format reel du fichier decode d'apres ses premiers octets
    (plus fiable qu'une extension choisie a l'avance)."""
    try:
        with open(chemin, "rb") as f:
            entete = f.read(8)
    except OSError:
        return None
    if entete[:4] in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"):
        return "zip"
    if entete[:6] == b"7z\xbc\xaf\x27\x1c":
        return "7z"
    return None


# ----------------------------------------------------------------------------
# 7-Zip : localisation automatique, telechargement et installation si besoin
# ----------------------------------------------------------------------------

SEVEN_ZIP_REPO = "ip7z/7zip"
SEVEN_ZIP_API_LATEST = f"https://api.github.com/repos/{SEVEN_ZIP_REPO}/releases/latest"

SEVEN_ZIP_PATHS = [
    r"C:\Program Files\7-Zip\7z.exe",
    r"C:\Program Files (x86)\7-Zip\7z.exe",
]


def resoudre_url_7z_x64(log=None, timeout=30):
    """Recupere l'URL de telechargement de l'installeur 7-Zip x64 (dernier
    release) depuis l'API GitHub. Aucune URL n'est code en dur."""
    try:
        req = urllib.request.Request(
            SEVEN_ZIP_API_LATEST,
            headers={"User-Agent": "Decode-Image-App"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        assets = data.get("assets", [])
        for a in assets:
            name = a.get("name", "")
            if name.lower().endswith(".exe") and "x64" in name.lower():
                url = a.get("browser_download_url")
                if url:
                    if log:
                        log(f"URL 7-Zip x64 resolue : {name} ({url})")
                    return url
        if log:
            log("Aucun installeur 7z-x64.exe trouve dans les releases GitHub.")
        return None
    except Exception as e:
        if log:
            log(f"Echec de resolution de l'URL 7-Zip x64 : {e}")
        return None


def telecharger_et_installer_7z(log=None):
    """Telecharge l'installeur 7-Zip (x64, dernier release) depuis GitHub
    releases et l'installe silencieusement. Retourne True si 7z.exe est
    disponible apres installation."""
    if not sys.platform.startswith("win"):
        if log:
            log("Installation automatique de 7-Zip supportee uniquement sous Windows.")
        return False

    try:
        import tempfile
        url = resoudre_url_7z_x64(log=log)
        if not url:
            return False
        nom_fichier = url.split("/")[-1] or "7z-x64.exe"
        installeur = os.path.join(tempfile.gettempdir(), nom_fichier)
        if log:
            log(f"Telechargement de 7-Zip depuis {url} ...")
        with urllib.request.urlopen(url, timeout=60) as resp, \
                open(installeur, "wb") as out:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                out.write(chunk)
        if log:
            log("Telechargement termine. Installation silencieuse de 7-Zip ...")
        # /S = mode silencieux (NSIS), /D= repertoire de destination
        subprocess.run(
            [installeur, "/S", "/D=C:\\Program Files\\7-Zip"],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=120,
        )
        if log:
            log("Installation de 7-Zip terminee.")
        return os.path.isfile(r"C:\Program Files\7-Zip\7z.exe")
    except Exception as e:
        if log:
            log(f"Echec de l'installation automatique de 7-Zip : {e}")
        return False


def trouver_7z(auto_install=True, log=None):
    """Localise l'executable 7z.exe de 7-Zip (PATH ou emplacements
    d'installation classiques sous Windows). Si auto_install et qu'aucun
    exe n'est trouve, tente de le telecharger et l'installer automatiquement.
    Retourne le chemin ou None."""
    for nom in ("7z", "7za", "7zr"):
        try:
            p = shutil.which(nom)
            if p and os.path.isfile(p):
                return p
        except Exception:
            pass
    for c in SEVEN_ZIP_PATHS:
        if c and os.path.isfile(c):
            return c
    if auto_install and sys.platform.startswith("win"):
        if log:
            log("7z.exe introuvable : tentative d'installation automatique de 7-Zip...")
        if telecharger_et_installer_7z(log=log):
            for c in SEVEN_ZIP_PATHS:
                if os.path.isfile(c):
                    return c
            for nom in ("7z", "7za", "7zr"):
                try:
                    p = shutil.which(nom)
                    if p and os.path.isfile(p):
                        return p
                except Exception:
                    pass
    return None


def extraire_7z_avec_exe(archive_path, dossier, log=None):
    """Extraction d'un .7z avec l'executable 7z de 7-Zip (supporte BCJ2,
    contrairement a py7zr). Retourne True en cas de succes."""
    exe = trouver_7z(auto_install=True, log=log)
    if not exe:
        if log:
            log("7z.exe introuvable et l'installation automatique a echoue. "
                "Installez 7-Zip manuellement depuis https://7-zip.org/download.html")
        return False
    try:
        subprocess.run(
            [exe, "x", archive_path, f"-o{dossier}", "-y"],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        return True
    except (subprocess.CalledProcessError, OSError) as e:
        if log:
            log(f"Echec de l'extraction 7z.exe : {e}")
        return False


def assurer_py7zr(log=None):
    """Verifie que le module py7zr (fallback pour extraire les .7z) est
    present ; sinon tente de l'installer automatiquement via pip."""
    try:
        import py7zr  # noqa: F401
        return True
    except ImportError:
        pass

    if log:
        log("py7zr n'est pas installe : tentative d'installation automatique (pip install py7zr)...")
    try:
        subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet", "py7zr"])
        importlib.invalidate_caches()
        import py7zr  # noqa: F401
        if log:
            log("py7zr installe avec succes.")
        return True
    except Exception as e:
        if log:
            log(f"Echec de l'installation automatique de py7zr : {e}")
        return False


def telecharger_image(url, progress=None):
    """Telecharge une image depuis une URL vers le dossier `images/` (a cote
    du script) et retourne son chemin definitif (le fichier n'est pas
    supprime). `progress(valeur, texte)` est appele regulierement."""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        total = resp.getheader("Content-Length")
        total = int(total) if total else None

        chemin_url = urllib.parse.urlparse(url).path
        suffixe = os.path.splitext(chemin_url)[1]
        if not suffixe or len(suffixe) > 5:
            suffixe = ".img"

        nom_fichier = nom_depuis_url(url) + suffixe
        chemin_base = os.path.join(IMAGES_DIR, nom_fichier)

        # Si le fichier existe deja avec la meme taille, pas de retelechargement.
        if total is not None and os.path.exists(chemin_base) and os.path.getsize(chemin_base) == total:
            if progress:
                progress(100, f"Deja present : {formater_taille(total)}")
            attendre_fichier_stable(chemin_base)
            return chemin_base

        chemin_dst = chemin_disponible(IMAGES_DIR, nom_fichier)

        lu = 0
        with open(chemin_dst, "wb") as f:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                f.write(chunk)
                lu += len(chunk)
                if progress:
                    if total:
                        pct = min(100, int(lu / total * 100))
                        progress(pct, f"Telechargement... {formater_taille(lu)}/{formater_taille(total)}")
                    else:
                        progress(0, f"Telechargement... {formater_taille(lu)}")
            f.flush()
            os.fsync(f.fileno())

    # On attend explicitement que le fichier soit completement stable sur le
    # disque (taille qui ne bouge plus) avant de considerer le telechargement
    # termine, pour eviter de decoder un fichier encore en cours d'ecriture.
    attendre_fichier_stable(chemin_dst)
    return chemin_dst


def unzip_and_open(archive_path, fmt=None, log=None):
    """Decompresse l'archive (zip ou 7z, detecte automatiquement si `fmt`
    n'est pas fourni) dans un dossier portant son nom (sans extension), et
    retourne le chemin du dossier."""
    dossier = os.path.splitext(archive_path)[0]
    os.makedirs(dossier, exist_ok=True)

    if fmt is None:
        fmt = detect_format(archive_path)
        if fmt is None:
            ext = os.path.splitext(archive_path)[1].lower()
            fmt = "zip" if ext == ".zip" else ("7z" if ext == ".7z" else None)

    if fmt == "zip":
        if not zipfile.is_zipfile(archive_path):
            raise zipfile.BadZipFile("Le fichier ne semble pas etre une archive ZIP valide.")
        with zipfile.ZipFile(archive_path) as zf:
            zf.extractall(dossier)
    elif fmt == "7z":
        if extraire_7z_avec_exe(archive_path, dossier, log=log):
            pass
        elif not assurer_py7zr(log=log):
            raise ImportError(
                "7z.exe introuvable et py7zr indisponible. "
                "Installez 7-Zip depuis https://7-zip.org/download.html "
                "ou py7zr (pip install py7zr)."
            )
        else:
            import py7zr
            with py7zr.SevenZipFile(archive_path, mode="r") as z:
                z.extractall(path=dossier)
    else:
        raise ValueError("Format d'archive non reconnu (ni ZIP, ni 7z).")

    return dossier


def unzip_and_open_avec_retry(archive_path, fmt, log=None, tentatives=6, delai=0.5):
    """Reessaie l'extraction plusieurs fois : utile si le fichier est encore
    brievement verrouille (antivirus, indexation...) juste apres sa creation."""
    derniere_erreur = None
    for _ in range(tentatives):
        try:
            return unzip_and_open(archive_path, fmt, log=log)
        except (zipfile.BadZipFile, PermissionError, OSError, ImportError) as e:
            derniere_erreur = e
            time.sleep(delai)
    raise derniere_erreur


def ouvrir_dossier(chemin):
    """Ouvre un dossier dans l'explorateur de fichiers du systeme."""
    if sys.platform.startswith("win"):
        os.startfile(chemin)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", chemin])
    else:
        subprocess.Popen(["xdg-open", chemin])


def chercher_exe_dans_dossier(dossier, recursive=False):
    """Liste les fichiers .exe presents dans `dossier` (optionnellement
    en recursif). Retourne une liste triee (peut etre vide)."""
    exes = []
    for root, dirs, files in os.walk(dossier):
        for f in files:
            if f.lower().endswith(".exe"):
                exes.append(os.path.join(root, f))
        if not recursive:
            break
    return sorted(exes)


def formater_taille(octets):
    for unite in ("o", "Ko", "Mo", "Go"):
        if octets < 1024:
            return f"{octets:.0f} {unite}" if unite == "o" else f"{octets:.1f} {unite}"
        octets /= 1024
    return f"{octets:.1f} To"


# ----------------------------------------------------------------------------
# Application
# ----------------------------------------------------------------------------
class DecodeApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Decode Image Playlist")
        self.geometry(DEFAULT_GEOMETRY)
        self.minsize(*DEFAULT_MINSIZE)

        os.makedirs(IMAGES_DIR, exist_ok=True)
        os.makedirs(ARCHIVES_DIR, exist_ok=True)

        self.chemin_source = None
        self.source_url_courante = None
        self._url_entry_ref_courante = None

        self.exe_path_var = tk.StringVar(value="")
        self.extraction_auto_var = tk.BooleanVar(value=True)
        self.playlist = []   # liste de dicts {nom, url, archive, dossier}
        self.urls_data = []  # liste de dicts {url, last_path}

        self._construire_ui()
        self._auto_charger()

        self.protocol("WM_DELETE_WINDOW", self._fermer)

    # ------------------------------------------------------------------
    # Construction de l'interface
    # ------------------------------------------------------------------
    def _construire_ui(self):
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True, padx=8, pady=8)

        self.tab_decode = ttk.Frame(self.notebook)
        self.tab_urls = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_decode, text="Decodage")
        self.notebook.add(self.tab_urls, text="URLs enregistrees")

        self._construire_tab_decode(self.tab_decode)
        self._construire_tab_urls(self.tab_urls)

    def _construire_tab_decode(self, parent):
        ttk.Label(
            parent,
            text="DecodeBmp : choisir ou telecharger une image, puis enregistrer l'archive decodee",
            font=("Segoe UI", 12, "bold"),
        ).pack(pady=(10, 10))

        # --- Source de l'image : URL ou fichier local (comme "Ouvrir une image" a l'origine) ---
        frame_url = ttk.LabelFrame(parent, text="1. Choisir la source de l'image")
        frame_url.pack(fill="x", padx=15, pady=5)

        ttk.Label(frame_url, text="URL :").grid(row=0, column=0, padx=6, pady=8, sticky="w")
        self.entry_url = ttk.Entry(frame_url, width=60)
        self.entry_url.grid(row=0, column=1, padx=6, pady=8, sticky="ew")
        ttk.Button(
            frame_url, text="Telecharger l'image", command=self.on_telecharger
        ).grid(row=0, column=2, padx=6, pady=8)

        ttk.Label(frame_url, text="— ou —").grid(row=1, column=0, columnspan=3, pady=(0, 4))

        ttk.Button(
            frame_url, text="Choisir un fichier local...", command=self.on_choisir_fichier_local
        ).grid(row=2, column=0, padx=6, pady=(0, 4), sticky="w")
        ttk.Button(
            frame_url, text="Enregistrer l'archive...", command=self.on_enregistrer_archive
        ).grid(row=2, column=1, padx=6, pady=(0, 4), sticky="w")

        self.lbl_source = ttk.Label(frame_url, text="Aucune image selectionnee", foreground="#555555")
        self.lbl_source.grid(row=3, column=0, columnspan=3, padx=6, pady=(0, 8), sticky="w")

        ttk.Checkbutton(
            frame_url,
            text="Extraire automatiquement le ZIP / 7z apres l'enregistrement",
            variable=self.extraction_auto_var,
            command=self.sauvegarder_config_auto,
        ).grid(row=4, column=0, columnspan=3, padx=6, pady=(0, 8), sticky="w")

        frame_url.columnconfigure(1, weight=1)

        # --- Dossiers (informatif) ---
        frame_dossiers = ttk.Frame(parent)
        frame_dossiers.pack(fill="x", padx=15, pady=(0, 5))
        ttk.Label(
            frame_dossiers,
            text=f"Images telechargees : {IMAGES_DIR}",
            foreground="#555555", font=("Segoe UI", 8),
        ).pack(side="left")
        ttk.Button(frame_dossiers, text="Ouvrir dossier images", command=lambda: ouvrir_dossier(IMAGES_DIR)).pack(side="right", padx=4)
        ttk.Button(frame_dossiers, text="Ouvrir dossier archives", command=lambda: ouvrir_dossier(ARCHIVES_DIR)).pack(side="right", padx=4)

        # --- Console / progression ---
        ttk.Label(parent, text="Console / progression :").pack(anchor="w", padx=15, pady=(10, 0))
        self.console = tk.Text(
            parent, height=9, bg="#1a1a1a", fg="#00ff00",
            insertbackground="white", font=("Consolas", 9)
        )
        self.console.pack(pady=4, padx=15, fill="x")

        self.prog = ttk.Progressbar(parent, mode="determinate", maximum=100)
        self.prog.pack(pady=2, padx=15, fill="x")
        self.lbl_prog = ttk.Label(parent, text="0%", font=("Segoe UI", 10, "bold"))
        self.lbl_prog.pack()
        self.status = ttk.Label(parent, text="", font=("Segoe UI", 10, "bold"))
        self.status.pack(pady=4)

        # --- Playlist ---
        frame_playlist = ttk.LabelFrame(parent, text="Playlist (images ajoutees)")
        frame_playlist.pack(fill="both", expand=True, padx=15, pady=(0, 10))

        liste_frame = ttk.Frame(frame_playlist)
        liste_frame.pack(fill="both", expand=True, padx=6, pady=6)

        self.listbox_playlist = tk.Listbox(liste_frame, height=6, exportselection=False)
        self.listbox_playlist.pack(side="left", fill="both", expand=True)
        scrollbar = ttk.Scrollbar(liste_frame, orient="vertical", command=self.listbox_playlist.yview)
        scrollbar.pack(side="right", fill="y")
        self.listbox_playlist.config(yscrollcommand=scrollbar.set)
        self.listbox_playlist.bind("<Double-Button-1>", lambda e: self.on_ouvrir_dossier_playlist())

        btns_playlist = ttk.Frame(frame_playlist)
        btns_playlist.pack(fill="x", padx=6, pady=(0, 6))

        ttk.Button(btns_playlist, text="Ajouter (dossier existant)", command=self.on_ajouter_playlist_manuel).pack(side="left", padx=4)
        ttk.Button(btns_playlist, text="Supprimer", command=self.on_supprimer_playlist).pack(side="left", padx=4)
        ttk.Button(btns_playlist, text="Ouvrir dossier", command=self.on_ouvrir_dossier_playlist).pack(side="left", padx=4)
        ttk.Button(btns_playlist, text="Lancer exe", command=self.on_lancer_playlist).pack(side="left", padx=4)

    def _construire_tab_urls(self, parent):
        ttk.Label(
            parent,
            text="Liste d'URLs enregistrees : relancer facilement un telechargement + enregistrement",
            font=("Segoe UI", 12, "bold"),
        ).pack(pady=(10, 10))

        frame_ajout = ttk.Frame(parent)
        frame_ajout.pack(fill="x", padx=15, pady=5)
        self.entry_nouvelle_url = ttk.Entry(frame_ajout)
        self.entry_nouvelle_url.pack(side="left", fill="x", expand=True, padx=(0, 6))
        ttk.Button(frame_ajout, text="Ajouter URL", command=self.on_ajouter_url).pack(side="left")

        liste_frame = ttk.Frame(parent)
        liste_frame.pack(fill="both", expand=True, padx=15, pady=5)
        self.listbox_urls = tk.Listbox(liste_frame, height=14, exportselection=False)
        self.listbox_urls.pack(side="left", fill="both", expand=True)
        scrollbar = ttk.Scrollbar(liste_frame, orient="vertical", command=self.listbox_urls.yview)
        scrollbar.pack(side="right", fill="y")
        self.listbox_urls.config(yscrollcommand=scrollbar.set)
        self.listbox_urls.bind("<ButtonRelease-1>", lambda e: self.on_url_clic())

        btns = ttk.Frame(parent)
        btns.pack(fill="x", padx=15, pady=(0, 10))
        ttk.Button(btns, text="Supprimer", command=self.on_supprimer_url).pack(side="left", padx=4)
        ttk.Button(btns, text="Charger urls.json", command=self.on_charger_urls).pack(side="left", padx=4)
        ttk.Button(btns, text="Enregistrer urls.json", command=self.on_enregistrer_urls).pack(side="left", padx=4)

    # ------------------------------------------------------------------
    # Aides UI (log / progression)
    # ------------------------------------------------------------------
    def log(self, texte):
        self.console.insert("end", texte + "\n")
        self.console.see("end")
        self.update_idletasks()

    def set_prog(self, valeur, texte=""):
        self.prog["value"] = valeur
        self.lbl_prog.config(text=f"{int(valeur)}%")
        if texte:
            self.status.config(text=texte)
        self.update_idletasks()

    # ------------------------------------------------------------------
    # Etape 1 : definir la source (fichier local ou image telechargee)
    # ------------------------------------------------------------------
    def _definir_source(self, chemin, url_origine=None):
        self.chemin_source = chemin
        self.source_url_courante = url_origine
        self.lbl_source.config(text=chemin, foreground="#000000")
        self.log(f"Image chargee : {chemin}")
        try:
            img = Image.open(chemin)
            self.log(f"Taille : {img.size[0]}x{img.size[1]}")
            del img
        except Exception as e:
            self.log(f"Erreur lecture taille : {e}")

    def on_choisir_fichier_local(self):
        f = filedialog.askopenfilename(
            title="Choisir une image",
            filetypes=[("Images", "*.png *.jpg *.jpeg *.webp *.bmp *.gif *.tiff *.tif *.avif"), ("Tous les fichiers", "*.*")]
        )
        if not f:
            return
        self._url_entry_ref_courante = None
        self._definir_source(f, url_origine=None)

    def _get_or_create_url_entry(self, url):
        """Retourne (et cree si besoin) l'entree urls_data associee a `url`,
        puis la reflechit dans la liste de l'onglet URLs."""
        for entree in self.urls_data:
            if entree.get("url") == url:
                return entree
        entree = {"url": url, "last_path": None}
        self.urls_data.append(entree)
        self.listbox_urls.insert("end", url)
        self.sauvegarder_urls_auto()
        return entree

    def on_telecharger(self):
        url = self.entry_url.get().strip()
        if not url:
            messagebox.showwarning("URL manquante", "Veuillez saisir une URL d'image.")
            return

        self.set_prog(0, "Telechargement de l'image...")

        def dl():
            try:
                def prog(v, texte=""):
                    self.after(0, lambda: self.set_prog(v, texte))

                chemin = telecharger_image(url, progress=prog)

                def apres():
                    entree = self._get_or_create_url_entry(url)
                    self._url_entry_ref_courante = entree
                    self._definir_source(chemin, url_origine=url)
                    self.set_prog(100, "Image telechargee.")
                    # Lancer l'enregistrement/decodage des que l'image est telechargee
                    self.on_enregistrer_archive()

                self.after(0, apres)
            except Exception as e:
                msg = str(e)
                self.after(0, lambda: self.set_prog(0, "Erreur."))
                self.after(0, lambda: self.log(f"Erreur de telechargement : {msg}"))
                self.after(0, lambda: messagebox.showerror("Erreur", msg))

        threading.Thread(target=dl, daemon=True).start()

    # ------------------------------------------------------------------
    # Etape 2 : "Enregistrer l'archive..." - dialogue direct (thread principal),
    # exactement comme dans le script d'origine, puis decodage en arriere-plan.
    # ------------------------------------------------------------------
    def on_enregistrer_archive(self):
        if not self.chemin_source:
            messagebox.showwarning("Aucune image", "Choisissez ou telechargez d'abord une image.")
            return

        dst = filedialog.asksaveasfilename(
            defaultextension=".7z",
            initialfile=os.path.basename(self.chemin_source) + ".7z",
            initialdir=ARCHIVES_DIR,
            title="Enregistrer l'archive decodee",
            filetypes=[("Archive 7z", "*.7z"), ("Archive ZIP", "*.zip"), ("Tous les fichiers", "*.*")],
        )
        if not dst:
            return

        chemin_source_courant = self.chemin_source
        url_pour_playlist = self.source_url_courante
        url_entry_ref = self._url_entry_ref_courante
        self._url_entry_ref_courante = None
        extraction_auto = self.extraction_auto_var.get()

        self.console.delete("1.0", "end")
        self.set_prog(0)
        self.log(f"Decodage de : {chemin_source_courant}")
        self.log(f"Sortie : {dst}")

        # S'assurer que le fichier source est entierement stable sur le disque
        # avant de le decoder (evite de lire un fichier encore verrouille/ecrit).
        attendre_fichier_stable(chemin_source_courant)

        def travailler():
            try:
                def prog(v):
                    self.after(0, lambda: self.set_prog(v, "Extraction bits en bandes..."))

                decoder_archive_stream(chemin_source_courant, dst, strip_rows=256, progress=prog)
                self.after(0, lambda: self.log(f"Archive enregistree : {dst}"))

                # On s'assure que le fichier est bien stable sur le disque avant
                # de determiner son format et de tenter l'extraction.
                attendre_fichier_stable(dst)
                fmt = detect_format(dst)
                if fmt is None:
                    ext = os.path.splitext(dst)[1].lower()
                    fmt = "zip" if ext == ".zip" else ("7z" if ext == ".7z" else None)
                self.after(0, lambda: self.log(f"Format detecte : {(fmt or 'inconnu').upper()}"))

                dossier = None
                if extraction_auto and fmt in ("zip", "7z"):
                    self.after(0, lambda: self.set_prog(100, "Extraction de l'archive..."))
                    try:
                        dossier = unzip_and_open_avec_retry(
                            dst, fmt, log=lambda t: self.after(0, lambda: self.log(t))
                        )
                        self.after(0, lambda: self.log(f"Archive extraite dans : {dossier}"))
                        ouvrir_dossier(dossier)
                    except Exception as e_unzip:
                        msg = str(e_unzip)
                        self.after(0, lambda: self.log(f"Erreur d'extraction : {msg}"))
                elif not extraction_auto:
                    self.after(0, lambda: self.log(
                        "Extraction automatique desactivee (case decochee) : archive enregistree sans extraction."
                    ))
                else:
                    self.after(0, lambda: self.log(
                        "Format non reconnu (ni ZIP ni 7z) : extraction automatique impossible."
                    ))

                self.after(0, lambda: self.set_prog(100, "Termine."))

                nom_affiche = os.path.basename(dst)
                self.after(0, lambda: self._ajouter_playlist_avec_exe(nom_affiche, url_pour_playlist or "(local)", dst, dossier))

                if url_entry_ref is not None:
                    url_entry_ref["last_path"] = dst
                    self.after(0, self.sauvegarder_urls_auto)

                dossier_msg = f"\nDossier : {dossier}" if dossier else ""
                self.after(0, lambda: messagebox.showinfo(
                    "Succes", f"Archive enregistree :\n{dst}{dossier_msg}"
                ))
            except Exception as e:
                msg = str(e)
                self.after(0, lambda: self.set_prog(0, "Erreur."))
                self.after(0, lambda: self.log(f"Erreur : {msg}"))
                self.after(0, lambda: messagebox.showerror("Erreur", msg))

        threading.Thread(target=travailler, daemon=True).start()

    # ------------------------------------------------------------------
    # Executable (.exe)
    # ------------------------------------------------------------------
    def on_parcourir_exe(self):
        f = filedialog.askopenfilename(
            title="Choisir l'executable",
            filetypes=[("Executable", "*.exe"), ("Tous les fichiers", "*.*")],
        )
        if f:
            self.exe_path_var.set(f)
            self.sauvegarder_config_auto()

    def on_lancer_exe(self):
        exe = self.exe_path_var.get().strip()
        if not exe or not os.path.isfile(exe):
            messagebox.showwarning("Executable introuvable", "Selectionnez d'abord un .exe valide.")
            return

        cwd = None
        sel = self.listbox_playlist.curselection()
        if sel:
            entree = self.playlist[sel[0]]
            if entree.get("dossier") and os.path.isdir(entree["dossier"]):
                cwd = entree["dossier"]
        if cwd is None:
            cwd = os.path.dirname(exe)

        try:
            subprocess.Popen([exe], cwd=cwd)
            self.log(f"Lancement : {exe} (cwd={cwd})")
        except Exception as e:
            messagebox.showerror("Erreur de lancement", str(e))

    # ------------------------------------------------------------------
    # Playlist
    # ------------------------------------------------------------------
    def ajouter_playlist(self, entree):
        self.playlist.append(entree)
        self.listbox_playlist.insert("end", self._libelle_playlist(entree))
        self.sauvegarder_config_auto()

    def _ajouter_playlist_avec_exe(self, nom, url, archive, dossier):
        """Ajoute un entree a la playlist avec le choix de l'executable.
        Le choix est demande une seule fois (quand plusieurs .exe sont trouves)
        puis enregistre ; il est reutilise sans redemander. L'entree enregistre
        l'exe (choix de l'utilisateur), jamais le chemin de l'archive."""
        exe = self.exe_path_var.get().strip() or None
        if dossier and os.path.isdir(dossier):
            exes = chercher_exe_dans_dossier(dossier, recursive=False)
            if not exes:
                exes = chercher_exe_dans_dossier(dossier, recursive=True)
            if exes:
                saved = self.exe_path_var.get().strip()
                if saved in exes:
                    exe = saved
                    self.log(f"Exe utilise (choix enregistre) : {exe}")
                elif len(exes) == 1:
                    exe = exes[0]
                    self.exe_path_var.set(exe)
                    self.sauvegarder_config_auto()
                    self.log(f"Exe trouve et enregistre : {exe}")
                else:
                    exe = self._demander_selection_exe(exes, dossier)
                    if exe:
                        self.exe_path_var.set(exe)
                        self.sauvegarder_config_auto()
                        self.log(f"Exe selectionne et enregistre : {exe}")
        entree = {"nom": nom, "url": url, "exe": exe}
        self.ajouter_playlist(entree)

    def _libelle_playlist(self, entree):
        exe = entree.get("exe")
        return entree["nom"] + (f"  [{os.path.basename(exe)}]" if exe else "")

    def on_lancer_playlist(self):
        sel = self.listbox_playlist.curselection()
        if not sel:
            messagebox.showinfo("Aucune selection", "Selectionnez un element de la playlist.")
            return
        entree = self.playlist[sel[0]]
        exe = entree.get("exe") or self.exe_path_var.get().strip()
        if not exe or not os.path.isfile(exe):
            messagebox.showwarning("Executable introuvable",
                "Selectionnez d'abord un .exe valide pour cette entree.")
            return
        cwd = os.path.dirname(exe) if exe else None
        try:
            subprocess.Popen([exe], cwd=cwd)
            self.log(f"Lancement : {exe} (cwd={cwd})")
        except Exception as e:
            messagebox.showerror("Erreur de lancement", str(e))

    def on_ajouter_playlist_manuel(self):
        dossier = filedialog.askdirectory(title="Choisir un dossier deja extrait")
        if not dossier:
            return
        nom = simpledialog.askstring(
            "Nom de l'entree", "Nom a afficher dans la playlist :",
            initialvalue=os.path.basename(dossier.rstrip("/\\"))
        )
        if not nom:
            nom = os.path.basename(dossier.rstrip("/\\"))
        self.ajouter_playlist({"nom": nom, "url": "(local)", "exe": None})

    def on_supprimer_playlist(self):
        sel = self.listbox_playlist.curselection()
        if not sel:
            messagebox.showinfo("Aucune selection", "Selectionnez un element de la playlist.")
            return
        idx = sel[0]
        if messagebox.askyesno("Confirmer", f"Supprimer '{self.playlist[idx]['nom']}' de la playlist ?"):
            del self.playlist[idx]
            self.listbox_playlist.delete(idx)
            self.sauvegarder_config_auto()

    def on_ouvrir_dossier_playlist(self):
        sel = self.listbox_playlist.curselection()
        if not sel:
            messagebox.showinfo("Aucune selection", "Selectionnez un element de la playlist.")
            return
        entree = self.playlist[sel[0]]
        exe = entree.get("exe") or self.exe_path_var.get().strip()
        if exe and os.path.isfile(exe):
            ouvrir_dossier(os.path.dirname(exe))
        else:
            messagebox.showwarning("Dossier introuvable", "Aucun executable valide pour cet element.")

    # ------------------------------------------------------------------
    # Onglet URLs
    # ------------------------------------------------------------------
    def on_ajouter_url(self):
        url = self.entry_nouvelle_url.get().strip()
        if not url:
            return
        self.urls_data.append({"url": url, "last_path": None})
        self.listbox_urls.insert("end", url)
        self.entry_nouvelle_url.delete(0, "end")
        self.sauvegarder_urls_auto()

    def on_supprimer_url(self):
        sel = self.listbox_urls.curselection()
        if not sel:
            messagebox.showinfo("Aucune selection", "Selectionnez une URL.")
            return
        idx = sel[0]
        if messagebox.askyesno("Confirmer", "Supprimer cette URL de la liste ?"):
            del self.urls_data[idx]
            self.listbox_urls.delete(idx)
            self.sauvegarder_urls_auto()

    def on_charger_urls(self):
        f = filedialog.askopenfilename(
            title="Charger une liste d'URLs",
            initialfile="urls.json",
            filetypes=[("JSON", "*.json"), ("Tous les fichiers", "*.*")],
        )
        if f:
            self._charger_urls_depuis(f)

    def on_enregistrer_urls(self):
        f = filedialog.asksaveasfilename(
            title="Enregistrer la liste d'URLs",
            defaultextension=".json",
            initialfile="urls.json",
            filetypes=[("JSON", "*.json"), ("Tous les fichiers", "*.*")],
        )
        if f:
            self._enregistrer_urls_vers(f)

    def on_url_clic(self):
        """Clic sur une URL de l'onglet : la recopie dans le champ URL
        de l'onglet Decodage et bascule sur cet onglet."""
        sel = self.listbox_urls.curselection()
        if not sel:
            return
        url = self.listbox_urls.get(sel[0])
        self.entry_url.delete(0, "end")
        self.entry_url.insert(0, url)
        self.notebook.select(self.tab_decode)

    def _demander_selection_exe(self, exes, dossier):
        """Boite modale avec combobox pour choisir un .exe quand il y en a
        plusieurs. Retourne le chemin choisi ou None."""
        dlg = tk.Toplevel(self)
        dlg.title("Choisir l'executable")
        dlg.transient(self)
        dlg.grab_set()
        ttk.Label(
            dlg,
            text=f"Plusieurs .exe trouves dans :\n{dossier}\nSelectionnez celui a lancer :",
        ).pack(padx=12, pady=(10, 6))
        var = tk.StringVar(value=exes[0])
        cb = ttk.Combobox(dlg, textvariable=var, values=exes, state="readonly", width=70)
        cb.pack(padx=12, pady=6)
        btns = ttk.Frame(dlg)
        btns.pack(padx=12, pady=(6, 12))
        result = {"val": None}

        def ok():
            result["val"] = var.get()
            dlg.destroy()

        def annuler():
            dlg.destroy()

        ttk.Button(btns, text="Choisir", command=ok).pack(side="left", padx=5)
        ttk.Button(btns, text="Annuler", command=annuler).pack(side="left", padx=5)
        dlg.wait_window(dlg)
        return result["val"]

    # ------------------------------------------------------------------
    # Persistance JSON automatique
    # config.json : exe + playlist + case "extraction auto" + geometrie fenetre
    # urls.json   : liste des urls (geree via les boutons de l'onglet URLs)
    # ------------------------------------------------------------------
    def _obtenir_geometrie(self):
        try:
            self.update_idletasks()
            return self.geometry()
        except Exception:
            return None

    def _enregistrer_config_vers(self, chemin):
        data = {
            "exe_path": self.exe_path_var.get(),
            "playlist": self.playlist,
            "extraction_auto": self.extraction_auto_var.get(),
            "window": self._obtenir_geometrie(),
        }
        try:
            with open(chemin, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
        except Exception as e:
            print(f"Impossible d'enregistrer la config : {e}")

    def _charger_config_depuis(self, chemin):
        try:
            with open(chemin, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            print(f"Impossible de charger la config : {e}")
            return

        self.exe_path_var.set(data.get("exe_path", ""))
        self.extraction_auto_var.set(data.get("extraction_auto", True))

        self.playlist = []
        self.listbox_playlist.delete(0, "end")
        for entree in data.get("playlist", []):
            entree = {k: entree.get(k) for k in ("nom", "url", "exe", "dossier")}
            self.playlist.append(entree)
            self.listbox_playlist.insert("end", self._libelle_playlist(entree))

        geom = data.get("window")
        if geom:
            try:
                self.geometry(geom)
            except Exception:
                pass

    def sauvegarder_config_auto(self):
        self._enregistrer_config_vers(CONFIG_FILE_DEFAUT)

    def _enregistrer_urls_vers(self, chemin):
        try:
            with open(chemin, "w", encoding="utf-8") as f:
                json.dump(self.urls_data, f, indent=2, ensure_ascii=False)
        except Exception as e:
            messagebox.showerror("Erreur", f"Impossible d'enregistrer les URLs : {e}")

    def _charger_urls_depuis(self, chemin):
        try:
            with open(chemin, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            messagebox.showerror("Erreur", f"Impossible de charger les URLs : {e}")
            return

        self.urls_data = data
        self.listbox_urls.delete(0, "end")
        for entree in self.urls_data:
            self.listbox_urls.insert("end", entree.get("url", ""))

    def sauvegarder_urls_auto(self):
        self._enregistrer_urls_vers(URLS_FILE_DEFAUT)

    def _auto_charger(self):
        if os.path.isfile(CONFIG_FILE_DEFAUT):
            try:
                self._charger_config_depuis(CONFIG_FILE_DEFAUT)
            except Exception:
                pass
        if os.path.isfile(URLS_FILE_DEFAUT):
            try:
                self._charger_urls_depuis(URLS_FILE_DEFAUT)
            except Exception:
                pass

    def _fermer(self):
        self.sauvegarder_config_auto()
        self.sauvegarder_urls_auto()
        self.destroy()


if __name__ == "__main__":
    app = DecodeApp()
    app.mainloop()
