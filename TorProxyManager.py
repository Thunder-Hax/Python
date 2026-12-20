
# -*- coding: utf-8 -*-

import os
import sys
import subprocess
import importlib.util
import traceback
import json
import time
import threading
import queue
import socket
import tarfile
import urllib.request
import shutil
import random
import winreg
import webbrowser
import ipaddress
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from concurrent.futures import ThreadPoolExecutor, as_completed


# ============================================================
# DOSSIER DE BASE
# ============================================================

def choose_base_directory():
    """Choisit un dossier accessible en écriture."""
    if not getattr(sys, "frozen", False):
        return Path(__file__).resolve().parent

    exe_dir = Path(sys.executable).resolve().parent
    probe = exe_dir / f".tor_proxy_write_test_{os.getpid()}.tmp"

    try:
        with probe.open("w", encoding="utf-8") as file:
            file.write("ok")
        probe.unlink(missing_ok=True)
        return exe_dir
    except OSError:
        try:
            probe.unlink(missing_ok=True)
        except OSError:
            pass

    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "TorProxyManager"

    return Path.home() / "AppData" / "Local" / "TorProxyManager"


BASE = choose_base_directory()
BASE.mkdir(parents=True, exist_ok=True)

CONFIG_FILE = BASE / "config.json"
ERROR_LOG = BASE / "tor_startup_error.log"
DEBUG_LOG = BASE / "tor_debug.log"
APP_LOG = BASE / "log.txt"


# ============================================================
# AFFICHAGE DES ERREURS
# ============================================================

def show_error(title, message):
    """Affiche une erreur et conserve une trace sur disque."""
    try:
        window = tk.Tk()
        window.withdraw()
        messagebox.showerror(title, message, parent=window)
        window.destroy()
    except Exception:
        try:
            with (BASE / "startup_error.txt").open(
                "a", encoding="utf-8"
            ) as file:
                file.write(
                    f"\n{time.strftime('%Y-%m-%d %H:%M:%S')}"
                    f"\n{title}\n{message}\n"
                )
        except Exception:
            pass


# ============================================================
# CONFIGURATION
# ============================================================

DEFAULT_CONFIG = {
    "instances": 2,
    "parallel_downloads": 3,
    "segments_per_download": 4,
    "max_proxies_per_download": 100,
    "download_directory": str(BASE / "downloads"),
    "auto": False,
    "visible": True,
    "invisible": False,
    "delay_seconds": 5,
    "connect_timeout": 15,
    "read_timeout": 60,
    "max_retries": 3,
}


def load_config():
    """Charge la configuration ou utilise les valeurs par défaut."""
    try:
        if CONFIG_FILE.is_file():
            data = json.loads(
                CONFIG_FILE.read_text(encoding="utf-8")
            )

            if isinstance(data, dict):
                result = DEFAULT_CONFIG.copy()
                result.update(data)
                return result

    except (OSError, ValueError, TypeError) as exc:
        show_error(
            "Configuration",
            f"Impossible de lire config.json :\n{exc}",
        )

    return DEFAULT_CONFIG.copy()


def save_config(data):
    """Enregistre la configuration de manière atomique."""
    temp_file = CONFIG_FILE.with_suffix(".tmp")

    try:
        CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
        temp_file.write_text(
            json.dumps(data, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(temp_file, CONFIG_FILE)

    except OSError as exc:
        try:
            temp_file.unlink(missing_ok=True)
        except OSError:
            pass

        raise RuntimeError(
            f"Impossible d'enregistrer config.json : {exc}"
        ) from exc


config = load_config()
try:
    config["segments_per_download"] = max(1, min(200, int(config.get("segments_per_download", 4))))
    config["max_retries"] = max(1, min(10, int(config.get("max_retries", 3))))
    config["delay_seconds"] = max(1, min(60, int(config.get("delay_seconds", 5))))
except (TypeError, ValueError):
    config.update({"segments_per_download": 4, "max_retries": 3, "delay_seconds": 5})


# ============================================================
# VÉRIFICATION DES DÉPENDANCES
# ============================================================

def ensure_dependencies():
    """Vérifie les dépendances nécessaires au programme."""
    if os.name != "nt":
        show_error(
            "Système incompatible",
            "Tor Proxy Manager fonctionne uniquement sous Windows.",
        )
        raise SystemExit(1)

    packages = {
        "requests": "requests",
        "socks": "PySocks",
    }

    missing = [
        package
        for module, package in packages.items()
        if importlib.util.find_spec(module) is None
    ]

    if not missing:
        return

    if getattr(sys, "frozen", False):
        show_error(
            "Dépendances manquantes",
            "Modules absents de l'EXE :\n"
            + "\n".join(missing)
            + "\n\nRecompile l'application en incluant ces dépendances.",
        )
        raise SystemExit(1)

    try:
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                *missing,
            ],
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
            creationflags=getattr(
                subprocess, "CREATE_NO_WINDOW", 0
            ),
        )

        still_missing = [
            module
            for module in packages
            if importlib.util.find_spec(module) is None
        ]

        if result.returncode != 0 or still_missing:
            details = (
                result.stderr
                or result.stdout
                or ", ".join(still_missing)
            )

            show_error(
                "Installation impossible",
                "Échec de l'installation des dépendances :\n\n"
                f"{details[-3000:]}",
            )
            raise SystemExit(1)

    except subprocess.TimeoutExpired:
        show_error(
            "Délai dépassé",
            "L'installation a dépassé 180 secondes.",
        )
        raise SystemExit(1)


try:
    ensure_dependencies()
    import requests

except SystemExit:
    raise

except Exception:
    show_error(
        "Erreur de démarrage",
        traceback.format_exc()[-3000:],
    )
    raise SystemExit(1)


# ============================================================
# WINDOWS : MASQUER LA CONSOLE SI NÉCESSAIRE
# ============================================================

if os.name == "nt":
    try:
        import ctypes
        ctypes.windll.kernel32.FreeConsole()
    except Exception:
        pass


# ============================================================
# CONFIGURATION DE TOR
# ============================================================

TOR_DIR = BASE / "tor"
ARCHIVE = BASE / "tor-expert-bundle.tar.gz"
TORRC = TOR_DIR / "torrc"
DATA_DIR = TOR_DIR / "data"

TOR_VERSION = "15.0.26"
TOR_URL = (
    f"https://dist.torproject.org/torbrowser/{TOR_VERSION}/"
    f"tor-expert-bundle-windows-x86_64-{TOR_VERSION}.tar.gz"
)

SOCKS_HOST, SOCKS_PORT = "127.0.0.1", 9050
CONTROL_HOST, CONTROL_PORT = "127.0.0.1", 9051
HTTP_HOST, HTTP_PORT = "127.0.0.1", 8118

REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"


events = queue.Queue()
state_lock = threading.RLock()
control_lock = threading.Lock()
renewal_lock = threading.Lock()
proxy_lock = threading.Lock()

tor_process = None
http_server = None
http_thread = None
saved_proxy = None

running = False
starting = False
stopping = False
auto_circuit = False
circuit_thread = None
last_ip = None


def log(message):
    """Journal en mémoire et dans un fichier."""
    message = str(message)
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{timestamp}] {message}"

    events.put(line)

    try:
        with APP_LOG.open("a", encoding="utf-8") as file:
            file.write(line + "\n")
    except OSError:
        pass


log(f"Dossier des données de l'application : {BASE}")


def ui_call(callback, *args):
    """Exécute une modification de l'interface dans le thread Tk."""
    try:
        root.after(0, lambda: callback(*args))
    except (RuntimeError, tk.TclError):
        pass


def set_status(value):
    ui_call(status_var.set, value)


def set_tor_status(value):
    ui_call(tor_var.set, value)


def set_ip(value):
    ui_call(ip_var.set, value)


def set_timer(value):
    ui_call(timer_var.set, value)


def set_auto_text(value):
    ui_call(auto_check_text.set, value)


def is_running():
    with state_lock:
        return running and not stopping


# Récupère automatiquement l'installation créée par l'ancienne version dans
# LOCALAPPDATA, afin d'éviter de retélécharger Tor lors du premier lancement
# de cette version compilée à côté de l'EXE.
if getattr(sys, "frozen", False):
    _old_local_app_data = os.environ.get("LOCALAPPDATA")
    if _old_local_app_data:
        _old_base = Path(_old_local_app_data) / "TorProxyManager"
        _old_tor_dir = _old_base / "tor"
        _new_tor_dir = BASE / "tor"
        try:
            if (
                _old_base.resolve() != BASE.resolve()
                and _old_tor_dir.is_dir()
                and not _new_tor_dir.exists()
            ):
                shutil.copytree(_old_tor_dir, _new_tor_dir)
                log(f"Ancienne installation Tor copiée à côté de l'EXE : {_new_tor_dir}")
        except OSError as exc:
            log(f"Migration Tor ignorée; le bundle pourra être téléchargé : {exc}")

# ============================================================
# VÉRIFICATION ET INSTALLATION DE TOR
# ============================================================

def tor_executable():
    """Réutilise tor.exe s'il existe ; sinon télécharge le bundle."""
    TOR_DIR.mkdir(parents=True, exist_ok=True)

    candidates = list(TOR_DIR.rglob("tor.exe"))
    for candidate in candidates:
        if candidate.is_file():
            log(f"Tor déjà installé : {candidate}")
            return candidate.resolve()

    log("tor.exe absent : téléchargement du bundle Tor...")

    request = urllib.request.Request(
        TOR_URL,
        headers={"User-Agent": "TorProxyManager/1.0"},
    )

    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            with ARCHIVE.open("wb") as output:
                shutil.copyfileobj(response, output)
    except Exception:
        ARCHIVE.unlink(missing_ok=True)
        raise

    if not ARCHIVE.is_file() or ARCHIVE.stat().st_size < 1024:
        ARCHIVE.unlink(missing_ok=True)
        raise RuntimeError("Téléchargement Tor incomplet ou invalide.")

    try:
        with tarfile.open(ARCHIVE, "r:gz") as archive:
            root_path = TOR_DIR.resolve()

            # Vérifie tous les chemins avant l'extraction.
            for member in archive.getmembers():
                target = (TOR_DIR / member.name).resolve()

                if not target.is_relative_to(root_path):
                    raise RuntimeError(
                        f"Chemin interdit dans l'archive : {member.name}"
                    )

                if member.issym() or member.islnk():
                    raise RuntimeError(
                        "Lien symbolique inattendu dans l'archive Tor."
                    )

            # Compatible avec les versions de Python sans filter='data'.
            for member in archive.getmembers():
                if not (member.isfile() or member.isdir()):
                    continue
                archive.extract(member, TOR_DIR)

    finally:
        ARCHIVE.unlink(missing_ok=True)

    candidates = list(TOR_DIR.rglob("tor.exe"))
    if not candidates:
        raise RuntimeError(
            "Extraction terminée, mais aucun tor.exe n'a été trouvé."
        )

    exe = candidates[0].resolve()
    log(f"Installation Tor vérifiée : {exe}")
    return exe


def recv_exact(sock, size):
    """Lit exactement le nombre d'octets demandé."""
    chunks = []
    remaining = size

    while remaining:
        chunk = sock.recv(remaining)
        if not chunk:
            raise ConnectionError("Réponse réseau incomplète.")
        chunks.append(chunk)
        remaining -= len(chunk)

    return b"".join(chunks)


import os
import threading
import requests

from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed


MAX_PROXIES_PER_DOWNLOAD = 200
CHUNK_SIZE = 256 * 1024  # 256 Kio par lecture

# Liste Python des adresses de sortie Tor récemment observées et vérifiées.
# IMPORTANT : ce sont des IP de sortie, pas des serveurs SOCKS. Elles servent
# à comparer les sorties; le trafic passe toujours par le SOCKS Tor local.
VALID_TOR_IPS = []
TOR_PROXY_EXIT_IPS = {}
TOR_EXIT_IPS_LOCK = threading.RLock()
TOR_IP_HISTORY_FILE = BASE / "valid_tor_ips.json"
LEGACY_TOR_IP_HISTORY_FILE = BASE / "valid_tor_ips.py"
TOR_IP_CHECK_URL = "https://check.torproject.org/api/ip"


def load_valid_tor_ips():
    """Charge l'historique JSON, ou migre l'ancienne liste Python si nécessaire.

    Le JSON est écrit avec un élément par ligne pour rester lisible.
    Les IP historiques ne sont pas présumées encore valides : seules les
    sorties contrôlées réellement via Tor sont confirmées à nouveau.
    """
    values = []
    if TOR_IP_HISTORY_FILE.is_file():
        try:
            loaded = json.loads(TOR_IP_HISTORY_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                values = loaded
        except (OSError, ValueError, TypeError) as exc:
            try:
                log(f"JSON des IP Tor illisible; recréation après récupération possible : {exc}")
            except Exception:
                pass
    elif LEGACY_TOR_IP_HISTORY_FILE.is_file():
        # Migration douce de l'ancien fichier valid_tor_ips.py.
        try:
            import ast
            tree = ast.parse(LEGACY_TOR_IP_HISTORY_FILE.read_text(encoding="utf-8"))
            for node in tree.body:
                if isinstance(node, ast.Assign) and any(
                    isinstance(target, ast.Name) and target.id == "VALID_TOR_IPS"
                    for target in node.targets
                ):
                    candidate = ast.literal_eval(node.value)
                    if isinstance(candidate, (list, tuple)):
                        values = list(candidate)
                    break
        except (OSError, SyntaxError, ValueError, TypeError):
            values = []

    with TOR_EXIT_IPS_LOCK:
        for value in values:
            if not isinstance(value, str):
                continue
            try:
                ip = str(ipaddress.ip_address(value.strip()))
            except ValueError:
                continue
            if ip not in VALID_TOR_IPS:
                VALID_TOR_IPS.append(ip)
    # Create the file even on first run; use an indented JSON array.
    save_valid_tor_ips()


def save_valid_tor_ips():
    """Enregistre une IP par ligne dans valid_tor_ips.json, de façon atomique."""
    try:
        with TOR_EXIT_IPS_LOCK:
            unique = list(dict.fromkeys(VALID_TOR_IPS))
        TOR_IP_HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
        temp = TOR_IP_HISTORY_FILE.with_suffix(".tmp")
        temp.write_text(json.dumps(unique, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(temp, TOR_IP_HISTORY_FILE)
    except OSError as exc:
        try:
            log(f"Impossible d'enregistrer valid_tor_ips.json : {exc}")
        except Exception:
            pass


def tor_isolated_proxy():
    """Construit un identifiant SOCKS distinct pour demander un circuit isolé."""
    username = f"dl{os.getpid()}_{threading.get_ident()}_{random.getrandbits(64):016x}"
    password = f"{random.getrandbits(128):032x}"
    return f"socks5h://{username}:{password}@{SOCKS_HOST}:{SOCKS_PORT}"


load_valid_tor_ips()


def validate_tor_exit(proxy, timeout=12):
    """Vérifie la sortie utilisée par un circuit SOCKS Tor précis.

    Retourne l'IP seulement si le service de vérification confirme IsTor=true.
    Une panne réseau temporaire n'est pas interprétée comme une IP invalide.
    """
    with requests.get(
        TOR_IP_CHECK_URL,
        proxies=_proxy_map(proxy),
        headers={"User-Agent": "TorProxyManager/1.0", "Cache-Control": "no-cache"},
        timeout=timeout,
    ) as response:
        response.raise_for_status()
        data = response.json()
    ip = data.get("IP")
    if not isinstance(ip, str) or not ip:
        raise RuntimeError("Le service de vérification n'a pas renvoyé d'IP.")
    ipaddress.ip_address(ip)
    if data.get("IsTor") is not True:
        with TOR_EXIT_IPS_LOCK:
            if ip in VALID_TOR_IPS:
                VALID_TOR_IPS.remove(ip)
                save_valid_tor_ips()
        raise RuntimeError(f"La sortie {ip} n'est pas confirmée comme sortie Tor; IP retirée de la liste valide.")
    with TOR_EXIT_IPS_LOCK:
        if ip not in VALID_TOR_IPS:
            VALID_TOR_IPS.append(ip)
        TOR_PROXY_EXIT_IPS[proxy] = ip
        save_valid_tor_ips()
    return ip


def build_tor_proxy_pool(count, timeout=12, log_callback=None):
    """Prépare des sessions SOCKS isolées et garde une seule session par IP de sortie distincte.

    Tor ne garantit pas une IP distincte par demande. Les tests sont parallélisés pour
    éviter d'attendre séquentiellement sur chaque circuit; les doublons sont ignorés.
    """
    requested = max(1, min(MAX_PROXIES_PER_DOWNLOAD, int(count)))
    pool, observed = [], set()
    # Jusqu'à 4 essais par segment demandé : les sorties répétées sont rejetées.
    # Le nombre final dépend des circuits que Tor peut réellement fournir.
    max_attempts = min(MAX_PROXIES_PER_DOWNLOAD * 4, requested * 4)
    candidates = [tor_isolated_proxy() for _ in range(max_attempts)]
    workers = min(12, max_attempts)
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {executor.submit(validate_tor_exit, proxy, min(max(3, int(timeout)), 8)): proxy for proxy in candidates}
        for future in as_completed(futures):
            proxy = futures[future]
            if len(pool) >= requested:
                for pending in futures:
                    if not pending.done():
                        pending.cancel()
                break
            try:
                ip = future.result()
                if ip in observed:
                    if log_callback:
                        log_callback(f"Sortie Tor répétée ({ip}) ignorée; recherche d'une IP différente.")
                    continue
                observed.add(ip)
                pool.append(proxy)
                if log_callback:
                    log_callback(f"Sortie Tor distincte {len(pool)}/{requested} : {ip}.")
            except Exception as exc:
                if log_callback:
                    log_callback(f"Circuit Tor non utilisable : {type(exc).__name__}: {exc}")
    if log_callback:
        log_callback(f"Historique Python : {len(VALID_TOR_IPS)} IP de sortie déjà observées. Circuits à sorties distinctes prêts : {len(pool)}/{requested}.")
    if not pool:
        raise RuntimeError(f"Aucun circuit Tor validé sur {SOCKS_HOST}:{SOCKS_PORT}. Vérifie que Tor est démarré et que le port SOCKS écoute.")
    return pool


def validate_proxy_list(proxy_urls):
    """Déduplique les proxies et accepte HTTP(S) et SOCKS5(H)."""
    result = []
    seen = set()
    for proxy in proxy_urls:
        if not isinstance(proxy, str):
            continue
        proxy = proxy.strip()
        if not proxy or proxy in seen:
            continue
        if not proxy.startswith(("http://", "https://", "socks5://", "socks5h://")):
            continue
        seen.add(proxy)
        result.append(proxy)
        if len(result) >= MAX_PROXIES_PER_DOWNLOAD:
            break
    return result


def _proxy_map(proxy):
    return {"http": proxy, "https": proxy}


def get_download_info(url, proxy, timeout=15):
    """Vérifie que le serveur accepte Range et renvoie la taille totale."""
    with requests.get(
        url, headers={"Range": "bytes=0-0"}, proxies=_proxy_map(proxy),
        stream=True, timeout=timeout, allow_redirects=True,
    ) as response:
        if response.status_code != 206:
            raise RuntimeError(
                f"Le serveur ne prend pas en charge les segments (HTTP {response.status_code})."
            )
        content_range = response.headers.get("Content-Range", "")
        import re
        match = re.fullmatch(r"bytes\s+0-0/(\d+)", content_range.strip(), re.I)
        if not match:
            raise RuntimeError(f"En-tête Content-Range invalide : {content_range!r}")
        total_size = int(match.group(1))
        if total_size <= 0:
            raise RuntimeError("Taille de fichier invalide.")
        return total_size


# Changement automatique d'IP pendant le téléchargement : si un segment devient
# très lent par rapport aux meilleurs, la connexion est coupée puis reprise
# (à l'octet près) sur un NOUVEAU circuit Tor isolé, donc une nouvelle IP.
# Le mécanisme est volontairement prudent pour ne jamais gêner les autres
# segments : changements espacés, nombre limité, pas de validation lourde.
SLOW_CHECK_ENABLED = True
SLOW_GRACE_SECONDS = 15           # délai avant de juger un nouveau circuit
SLOW_WINDOW_SECONDS = 10          # fenêtre de mesure de la vitesse
SLOW_RATIO = 0.25                 # lent = moins de 25 % de la meilleure vitesse
SLOW_MIN_REFERENCE = 100 * 1024   # ne rien faire si tout est lent (< 100 Kio/s)
SLOW_MIN_REMAINING = 2 * 1024 * 1024  # pas de changement s'il reste < 2 Mio
SLOW_MAX_ROTATIONS = 5            # changements maximum par segment
SLOW_GLOBAL_COOLDOWN = 6          # secondes minimum entre deux changements d'IP


class DownloadCancelled(Exception):
    """Téléchargement annulé par l'utilisateur (supprimé de la file)."""


download_cancel_event = threading.Event()
download_cancel_cleanup = {}  # id du job -> supprimer aussi les fragments ?
download_cancel_mode = {}     # id du job -> "delete" (retirer) ou "stop" (garder)
download_state = {"paused": False}  # True : la file n'enchaîne plus


class SlowCircuitError(RuntimeError):
    """Circuit trop lent : changer d'IP et reprendre le segment."""


class SegmentSpeedWatch:
    def __init__(self, shared):
        self.shared = shared
        self.started = time.monotonic()
        self.window_start = self.started
        self.window_bytes = 0

    def feed(self, size, remaining):
        self.window_bytes += size
        now = time.monotonic()
        elapsed = now - self.window_start
        if elapsed < SLOW_WINDOW_SECONDS:
            return
        speed = self.window_bytes / elapsed
        self.window_start = now
        self.window_bytes = 0
        with self.shared["lock"]:
            reference = max(speed, self.shared["ref"] * 0.95)
            self.shared["ref"] = reference
            if now - self.started < SLOW_GRACE_SECONDS:
                return
            if remaining < SLOW_MIN_REMAINING or reference < SLOW_MIN_REFERENCE:
                return
            if speed >= reference * SLOW_RATIO:
                return
            if now - self.shared["last_rotation"] < SLOW_GLOBAL_COOLDOWN:
                return  # un autre segment vient de changer d'IP : on attend
            self.shared["last_rotation"] = now
        raise SlowCircuitError(
            f"vitesse {speed / 1024:.0f} Kio/s contre "
            f"{reference / 1024:.0f} Kio/s pour les meilleurs circuits"
        )


def download_segment(url, proxy, start, end, output_path, timeout=(15, 60), progress_callback=None, speed_watch=None):
    """Télécharge ou reprend un segment à partir de la taille déjà écrite."""
    output_path = Path(output_path)
    expected_size = end - start + 1
    already = output_path.stat().st_size if output_path.exists() else 0
    if already > expected_size:
        output_path.unlink(missing_ok=True)
        already = 0
    if already == expected_size:
        return
    request_start = start + already
    received = already
    import re
    with requests.get(
        url, headers={"Range": f"bytes={request_start}-{end}"}, proxies=_proxy_map(proxy),
        stream=True, timeout=timeout, allow_redirects=True,
    ) as response:
        if response.status_code != 206:
            raise RuntimeError(f"Réponse HTTP inattendue pour Range : {response.status_code}")
        content_range = response.headers.get("Content-Range", "")
        match = re.fullmatch(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", content_range.strip(), re.I)
        if not match or int(match.group(1)) != request_start or int(match.group(2)) != end:
            raise RuntimeError(f"Plage reçue incorrecte : {content_range!r}; attendu bytes {request_start}-{end}/...")
        mode = "ab" if already else "wb"
        with output_path.open(mode) as output:
            for chunk in response.iter_content(min(CHUNK_SIZE, 64 * 1024) if speed_watch else CHUNK_SIZE):
                if download_cancel_event.is_set():
                    raise DownloadCancelled()
                if not chunk:
                    continue
                received += len(chunk)
                if received > expected_size:
                    raise RuntimeError("Segment plus grand que prévu.")
                output.write(chunk)
                output.flush()
                if progress_callback:
                    progress_callback(len(chunk))
                if speed_watch:
                    speed_watch.feed(len(chunk), expected_size - received)
    if received != expected_size:
        raise RuntimeError(f"Segment incomplet : {received}/{expected_size} octets; le fragment est conservé pour reprise.")


def download_file_parallel(
    url, destination, proxy_urls, segments_per_download=4, max_retries=3,
    connect_timeout=15, read_timeout=60, progress_callback=None, log_callback=None,
    assembly_progress_callback=None,
):
    """Télécharge en divisant la taille totale en N segments équilibrés.

    Aucun segment n'est créé à 0 octet. Chaque plage HTTP est contrôlée,
    le fichier final est assemblé dans un fichier temporaire puis vérifié
    avant remplacement atomique de la destination. Les fragments sont
    supprimés uniquement après validation complète du fichier final.
    """
    proxies = validate_proxy_list(proxy_urls)
    if not proxies:
        raise RuntimeError("Aucun circuit SOCKS Tor valide disponible.")

    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    timeout = (max(1, int(connect_timeout)), max(1, int(read_timeout)))
    requested_segments = max(1, min(MAX_PROXIES_PER_DOWNLOAD, int(segments_per_download)))

    total_size = None
    errors = []
    for proxy in proxies:
        try:
            total_size = get_download_info(url, proxy, timeout=min(timeout[0], 8))
            break
        except Exception as exc:
            errors.append(f"{type(exc).__name__}: {exc}")
    if not total_size:
        raise RuntimeError(
            "Impossible de vérifier la taille ou les plages HTTP via Tor. "
            + "\n".join(errors[:6])
        )

    # Le nombre de segments correspond au réglage demandé, pas à des blocs de 25 Mio.
    # Si le fichier est très petit, on ne crée jamais de segment vide.
    segment_count = min(requested_segments, total_size)
    chunks = []
    base_size, remainder = divmod(total_size, segment_count)
    start_at = 0
    for index in range(segment_count):
        size = base_size + (1 if index < remainder else 0)
        end_at = start_at + size - 1
        if size <= 0 or end_at < start_at:
            raise RuntimeError(f"Segment vide détecté à l'index {index}.")
        chunks.append({"index": index, "start": start_at, "end": end_at})
        start_at = end_at + 1
    if start_at != total_size or any(c["end"] < c["start"] for c in chunks):
        raise RuntimeError("La division du fichier en segments est incohérente.")

    worker_count = min(requested_segments, len(chunks))
    if log_callback:
        sizes = [c["end"] - c["start"] + 1 for c in chunks]
        log_callback(
            f"Fichier {format_bytes(total_size)} divisé en {len(chunks)} segments "
            f"({format_bytes(min(sizes))} à {format_bytes(max(sizes))}); "
            f"workers parallèles : {worker_count}."
        )

    import hashlib
    fingerprint = hashlib.sha256(f"{url}\n{total_size}\n{segment_count}".encode("utf-8")).hexdigest()[:16]
    parts_root = destination.parent / (destination.name + ".parts")
    temp_dir = parts_root / fingerprint
    temp_dir.mkdir(parents=True, exist_ok=True)
    manifest = temp_dir / "resume.json"
    manifest_data = {
        "url": url,
        "total_size": total_size,
        "segments": segment_count,
        "ranges": [[c["start"], c["end"]] for c in chunks],
    }
    try:
        previous = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        previous = None
    if previous != manifest_data:
        tmp_manifest = manifest.with_suffix(".tmp")
        tmp_manifest.write_text(json.dumps(manifest_data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp_manifest, manifest)

    progress_lock = threading.Lock()
    chunk_progress = {}
    for chunk in chunks:
        part = temp_dir / f"segment_{chunk['index']:04d}_{chunk['start']:012d}_{chunk['end']:012d}.part"
        expected = chunk["end"] - chunk["start"] + 1
        if part.exists() and (part.stat().st_size <= 0 or part.stat().st_size > expected):
            part.unlink(missing_ok=True)
        chunk["part_path"] = str(part)
        chunk_progress[chunk["index"]] = part.stat().st_size if part.exists() else 0

    def report_progress(chunk_index, delta):
        with progress_lock:
            chunk_progress[chunk_index] = chunk_progress.get(chunk_index, 0) + delta
            current = min(sum(chunk_progress.values()), total_size)
        if progress_callback:
            try:
                progress_callback(current, total_size)
            except Exception:
                pass

    if progress_callback:
        progress_callback(sum(chunk_progress.values()), total_size)

    def wait_for_tor(max_wait=180):
        deadline = time.monotonic() + max_wait
        while time.monotonic() < deadline:
            try:
                with socket.create_connection((SOCKS_HOST, SOCKS_PORT), timeout=2):
                    return True
            except OSError:
                time.sleep(2)
        return False

    used_exit_ips = set()
    exit_lock = threading.Lock()
    speed_shared = {"lock": threading.Lock(), "ref": 0.0, "last_rotation": 0.0}

    def choose_fresh_proxy(chunk_index, attempt):
        last_valid = None
        for _ in range(5):
            candidate = tor_isolated_proxy()
            try:
                ip = validate_tor_exit(candidate, timeout=min(8, max(3, timeout[0])))
                last_valid = candidate
                with exit_lock:
                    if ip not in used_exit_ips:
                        used_exit_ips.add(ip)
                        if log_callback:
                            log_callback(f"Segment {chunk_index + 1}: sortie Tor validée {ip}.")
                        return candidate
            except Exception as exc:
                if log_callback:
                    log_callback(f"Sortie Tor non validée pour le segment {chunk_index + 1}: {type(exc).__name__}: {exc}")
        if last_valid:
            if log_callback:
                log_callback(f"Segment {chunk_index + 1}: réutilisation d'une sortie Tor validée.")
            return last_valid
        return proxies[(chunk_index + attempt) % len(proxies)]

    def run_chunk(chunk):
        part_path = Path(chunk["part_path"])
        expected = chunk["end"] - chunk["start"] + 1
        if part_path.exists() and part_path.stat().st_size == expected and expected > 0:
            return part_path
        last_error = None
        rotations = 0
        attempt = 0
        rotate_now = False
        while attempt < max(1, int(max_retries)):
            if download_cancel_event.is_set():
                raise DownloadCancelled()
            if rotate_now:
                # Changement d'IP : nouveau circuit isolé, sans validation lourde.
                proxy = tor_isolated_proxy()
                rotate_now = False
            else:
                proxy = choose_fresh_proxy(chunk["index"], attempt)
            try:
                already = part_path.stat().st_size if part_path.exists() else 0
                if already >= expected or already < 0:
                    part_path.unlink(missing_ok=True)
                    already = 0
                if log_callback:
                    log_callback(
                        f"Segment {chunk['index'] + 1}/{len(chunks)} "
                        f"({format_bytes(expected)}), essai {attempt + 1}/{max_retries}; "
                        f"reprise à {format_bytes(already)}."
                    )
                download_segment(
                    url, proxy, chunk["start"], chunk["end"], part_path,
                    timeout=timeout,
                    progress_callback=lambda delta, idx=chunk["index"]: report_progress(idx, delta),
                    speed_watch=(
                        SegmentSpeedWatch(speed_shared)
                        if SLOW_CHECK_ENABLED and rotations < SLOW_MAX_ROTATIONS
                        else None
                    ),
                )
                actual = part_path.stat().st_size if part_path.exists() else 0
                if actual != expected or actual <= 0:
                    raise RuntimeError(f"Segment invalide : {actual}/{expected} octets.")
                return part_path
            except DownloadCancelled:
                raise
            except SlowCircuitError as exc:
                # Changement d'IP : ne compte pas comme un échec.
                rotations += 1
                rotate_now = True
                if log_callback:
                    log_callback(
                        f"Segment {chunk['index'] + 1} lent ({exc}); "
                        f"changement d'IP {rotations}, reprise à l'octet près."
                    )
                continue
            except Exception as exc:
                last_error = exc
                attempt += 1
                if log_callback:
                    log_callback(f"Segment {chunk['index'] + 1} interrompu ({type(exc).__name__}: {exc}); reprise au prochain essai.")
                if not wait_for_tor(max_wait=180):
                    if log_callback:
                        log_callback("Le port SOCKS Tor n'est pas revenu après 180 s; les fragments valides sont conservés pour reprise.")
                    break
        raise RuntimeError(f"Échec du segment {chunk['index'] + 1} après {max_retries} tentatives : {last_error}. Fragments : {temp_dir}")

    assembled = destination.with_name(destination.name + ".assembling")
    try:
        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            futures = [executor.submit(run_chunk, chunk) for chunk in chunks]
            for future in as_completed(futures):
                future.result()

        # Vérifier tous les segments avant d'assembler quoi que ce soit.
        for chunk in chunks:
            part_path = Path(chunk["part_path"])
            expected = chunk["end"] - chunk["start"] + 1
            actual = part_path.stat().st_size if part_path.exists() else 0
            if expected <= 0 or actual != expected or actual == 0:
                raise RuntimeError(f"Segment {chunk['index'] + 1} invalide : {actual}/{expected} octets; fichier final non remplacé.")

        copied = 0
        if assembly_progress_callback:
            assembly_progress_callback(0, total_size)
        with assembled.open("wb") as output:
            for chunk in chunks:
                with Path(chunk["part_path"]).open("rb") as part:
                    while True:
                        data = part.read(CHUNK_SIZE)
                        if not data:
                            break
                        output.write(data)
                        copied += len(data)
                        if assembly_progress_callback:
                            assembly_progress_callback(copied, total_size)
            output.flush()
            os.fsync(output.fileno())

        assembled_size = assembled.stat().st_size
        if assembled_size != total_size or assembled_size <= 0 or copied != total_size:
            raise RuntimeError(f"Fichier assemblé invalide : {assembled_size}/{total_size} octets; fragments conservés.")

        # N'annoncer 100 % et ne remplacer la destination qu'après la vérification complète.
        if assembly_progress_callback:
            assembly_progress_callback(total_size, total_size)
        os.replace(assembled, destination)
        final_size = destination.stat().st_size
        if final_size != total_size or final_size <= 0:
            raise RuntimeError(f"Vérification finale échouée : {final_size}/{total_size} octets.")

        # Ne supprimer les parties qu'après confirmation du fichier final.
        shutil.rmtree(temp_dir, ignore_errors=True)
        try:
            parts_root.rmdir()  # supprimé seulement si vide
        except OSError:
            pass

        if log_callback:
            log_callback(f"Téléchargement terminé et vérifié : {destination} ({format_bytes(final_size)}). Segments temporaires supprimés.")
        if progress_callback:
            progress_callback(total_size, total_size)
        return destination
    except Exception:
        if log_callback:
            log_callback(f"Téléchargement interrompu; fragments conservés pour reprise dans : {temp_dir}")
        raise
    finally:
        assembled.unlink(missing_ok=True)


# ============================================================
# CONNEXION SOCKS5 VERS TOR
# ============================================================

def socks_connect(host, port):
    """Connecte une destination par SOCKS5, sans fuite DNS locale."""
    if not host or not 1 <= int(port) <= 65535:
        raise OSError("Destination ou port invalide.")

    sock = socket.create_connection(
        (SOCKS_HOST, SOCKS_PORT), timeout=5
    )

    try:
        sock.settimeout(45)

        # SOCKS5, aucune authentification.
        sock.sendall(b"\x05\x01\x00")

        if recv_exact(sock, 2) != b"\x05\x00":
            raise OSError("Négociation SOCKS5 refusée.")

        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            encoded = host.encode("idna")
            if not encoded or len(encoded) > 255:
                raise OSError("Nom de domaine invalide.")
            request = b"\x05\x01\x00\x03" + bytes([len(encoded)]) + encoded
        else:
            if address.version == 4:
                request = b"\x05\x01\x00\x01" + address.packed
            else:
                request = b"\x05\x01\x00\x04" + address.packed

        sock.sendall(request + int(port).to_bytes(2, "big"))

        reply = recv_exact(sock, 4)
        if reply[0] != 5 or reply[1] != 0:
            raise OSError(
                f"Connexion SOCKS5 refusée (code {reply[1]})."
            )

        address_type = reply[3]

        if address_type == 1:
            recv_exact(sock, 4)
        elif address_type == 3:
            size = recv_exact(sock, 1)[0]
            recv_exact(sock, size)
        elif address_type == 4:
            recv_exact(sock, 16)
        else:
            raise OSError("Type d'adresse SOCKS5 inconnu.")

        recv_exact(sock, 2)
        sock.settimeout(None)
        return sock

    except Exception:
        sock.close()
        raise


def relay_data(source, destination):
    """Transfère les données dans un sens."""
    try:
        while True:
            data = source.recv(65536)
            if not data:
                break
            destination.sendall(data)
    except OSError:
        pass
    finally:
        try:
            destination.shutdown(socket.SHUT_WR)
        except OSError:
            pass


# ============================================================
# RELAIS HTTP LOCAL
# ============================================================

class TorHTTPHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def do_CONNECT(self):
        remote = None

        try:
            host, port_text = self.path.rsplit(":", 1)
            host = host.strip("[]")
            port = int(port_text)

            remote = socks_connect(host, port)

            self.send_response(200, "Connection Established")
            self.end_headers()

            client = self.connection
            client.settimeout(None)
            remote.settimeout(None)

            upstream = threading.Thread(
                target=relay_data,
                args=(client, remote),
                daemon=True,
            )
            upstream.start()
            relay_data(remote, client)

        except Exception as exc:
            log(f"Erreur HTTPS CONNECT : {type(exc).__name__}: {exc}")
            try:
                self.send_error(502, "Connexion Tor impossible")
            except OSError:
                pass
        finally:
            if remote:
                remote.close()

    def _forward_http(self):
        remote = None

        try:
            parsed = urlsplit(self.path)

            if parsed.scheme and parsed.hostname:
                if parsed.scheme.lower() != "http":
                    self.send_error(400, "Utiliser CONNECT pour HTTPS")
                    return

                host = parsed.hostname
                port = parsed.port or 80
                path = parsed.path or "/"
                if parsed.query:
                    path += "?" + parsed.query
            else:
                host_header = self.headers.get("Host", "")
                parsed_host = urlsplit("//" + host_header)
                host = parsed_host.hostname
                port = parsed_host.port or 80
                path = self.path

            if not host:
                self.send_error(400, "Destination HTTP invalide")
                return

            remote = socks_connect(host, port)

            headers = []
            for key, value in self.headers.items():
                if key.lower() not in (
                    "proxy-connection",
                    "proxy-authorization",
                    "connection",
                ):
                    headers.append(f"{key}: {value}\r\n")

            request = (
                f"{self.command} {path} {self.request_version}\r\n"
                + "".join(headers)
                + "Connection: close\r\n\r\n"
            )
            remote.sendall(request.encode("iso-8859-1"))

            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0

            if length < 0 or length > 10_000_000:
                self.send_error(413, "Corps de requête trop volumineux")
                return

            remaining = length
            while remaining:
                data = self.rfile.read(min(65536, remaining))
                if not data:
                    raise ConnectionError("Corps HTTP incomplet.")
                remote.sendall(data)
                remaining -= len(data)

            while True:
                data = remote.recv(65536)
                if not data:
                    break
                self.connection.sendall(data)

        except Exception as exc:
            log(f"Erreur HTTP : {type(exc).__name__}: {exc}")
            try:
                self.send_error(502, "Connexion Tor impossible")
            except OSError:
                pass
        finally:
            if remote:
                remote.close()

    do_GET = _forward_http
    do_POST = _forward_http
    do_HEAD = _forward_http
    do_PUT = _forward_http
    do_DELETE = _forward_http
    do_OPTIONS = _forward_http
    do_PATCH = _forward_http


class SafeThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        """Journalise la vraie exception du relais, sans masquer sa cause."""
        exc_type, exc_value, _ = sys.exc_info()
        if exc_type is None:
            log(
                "Erreur du relais HTTP depuis "
                f"{client_address[0]}:{client_address[1]} "
                "(exception non disponible)."
            )
            return

        detail = f"{exc_type.__name__}: {exc_value}"
        # Les navigateurs ferment fréquemment une connexion locale après un
        # changement d'onglet, une annulation ou une requête interrompue.
        # C'est courant et ne signifie pas nécessairement que Tor est en panne.
        if issubclass(exc_type, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)):
            # Les navigateurs et la vérification IP ferment parfois la socket
            # avant la fin du relais, notamment pendant un changement de circuit.
            # Ce n'est pas une panne Tor : on ignore ces fermetures attendues.
            return
        else:
            log(
                "Erreur du relais HTTP depuis "
                f"{client_address[0]}:{client_address[1]} — {detail}"
            )


def start_http_proxy():
    global http_server, http_thread

    if http_server is not None:
        return

    server = SafeThreadingHTTPServer(
        (HTTP_HOST, HTTP_PORT), TorHTTPHandler
    )
    http_server = server

    http_thread = threading.Thread(
        target=server.serve_forever,
        name="TorHTTPProxy",
        daemon=True,
    )
    http_thread.start()

    log(f"Relais HTTP actif sur {HTTP_HOST}:{HTTP_PORT}.")


def stop_http_proxy():
    global http_server, http_thread

    server = http_server
    http_server = None
    http_thread = None

    if server is not None:
        try:
            server.shutdown()
        except Exception as exc:
            log(f"Arrêt du relais : {exc}")
        try:
            server.server_close()
        except OSError:
            pass
        log("Relais HTTP arrêté.")


# ============================================================
# CONTRÔLE TOR : PROTOCOLE ET COOKIE
# ============================================================

def read_control_reply(reader):
    """Lit une réponse Tor complète en ignorant les événements asynchrones 650."""
    while True:
        lines = []
        code = None
        while True:
            raw = reader.readline(65537)
            if not raw:
                raise ConnectionError("Tor a fermé le contrôle sans réponse.")
            if len(raw) > 65536:
                raise ConnectionError("Réponse Tor trop longue.")

            line = raw.decode("ascii", "replace").rstrip("\r\n")
            if len(line) < 4 or not line[:3].isdigit() or line[3] not in " -+":
                raise ConnectionError(f"Ligne de contrôle Tor invalide : {line!r}")

            # Les événements 650 sont asynchrones et ne doivent pas être
            # pris pour la réponse à AUTHENTICATE ou SIGNAL NEWNYM.
            line_code = line[:3]
            if code is None and line_code == "650":
                if line[3] == " ":
                    break
                while True:
                    event_line = reader.readline(65537)
                    if not event_line:
                        raise ConnectionError("Tor a fermé pendant un événement 650.")
                    event_text = event_line.decode("ascii", "replace").rstrip("\r\n")
                    if event_text.startswith("650 "):
                        break
                break

            if code is None:
                code = line_code
            elif line_code == "650":
                if line[3] != " ":
                    while True:
                        event_line = reader.readline(65537)
                        if not event_line:
                            raise ConnectionError("Tor a fermé pendant un événement 650.")
                        event_text = event_line.decode("ascii", "replace").rstrip("\r\n")
                        if event_text.startswith("650 "):
                            break
                continue

            lines.append(line)
            if line_code == code and line[3] == " ":
                return lines


def control_command(sock, reader, command):
    log(f"Contrôle Tor : envoi {command.split()[0]}…")
    sock.sendall(command.encode("ascii") + b"\r\n")
    response = read_control_reply(reader)
    log(f"Contrôle Tor : réponse {command.split()[0]} : " + " | ".join(response))
    return response


def request_new_circuit():
    """Authentifie le contrôle Tor et demande SIGNAL NEWNYM avec étapes journalisées."""
    cookie = DATA_DIR / "control_auth_cookie"
    if not cookie.is_file():
        log(f"Cookie de contrôle introuvable : {cookie}")
        log("Vérifie DataDirectory et CookieAuthentication.")
        return False

    try:
        cookie_data = cookie.read_bytes()
        if len(cookie_data) != 32:
            log(f"Taille du cookie inattendue : {len(cookie_data)} octets.")
            return False

        with control_lock:
            log(f"Connexion TCP au contrôle Tor {CONTROL_HOST}:{CONTROL_PORT}…")
            try:
                sock = socket.create_connection((CONTROL_HOST, CONTROL_PORT), timeout=5)
            except Exception as exc:
                log(f"Échec connexion TCP au port {CONTROL_PORT} : {type(exc).__name__}: {exc}")
                return False

            with sock:
                sock.settimeout(8)
                log("TCP contrôle connecté; authentification du contrôle Tor…")
                # Le protocole de contrôle Tor n'envoie pas de bannière d'accueil
                # spontanée. Il faut envoyer AUTHENTICATE directement; attendre
                # une bannière ici provoque un timeout à chaque cycle de 5 s.
                with sock.makefile("rb") as reader:
                    response = control_command(
                        sock, reader, "AUTHENTICATE " + cookie_data.hex()
                    )
                    if not response[-1].startswith("250 "):
                        log("Authentification du contrôle refusée.")
                        return False

                    response = control_command(sock, reader, "SIGNAL NEWNYM")
                    if response[-1].startswith("250 "):
                        log("Demande de nouveau circuit acceptée par Tor.")
                        return True

                    log("Tor n'a pas accepté NEWNYM; le processus Tor reste actif.")
                    return False

    except (OSError, ConnectionError, TimeoutError, ValueError) as exc:
        log(f"Erreur contrôle Tor : {type(exc).__name__}: {exc}")
        log("Vérifie que le port de contrôle Tor 9051 répond et que le cookie correspond au DataDirectory actif.")
        return False


# ============================================================
# VÉRIFICATION DE LA SORTIE TOR
# ============================================================

def obtenir_infos_tor():
    """Vérifie l'IP via le relais HTTP local et reprend les erreurs TLS transitoires."""
    proxy = f"http://{HTTP_HOST}:{HTTP_PORT}"
    url = "https://check.torproject.org/api/ip"
    derniere_erreur = None

    # Un renouvellement NEWNYM peut interrompre une connexion TLS en cours.
    # On recommence avec une courte pause; un échec de vérification ne doit
    # jamais arrêter Tor ni modifier le proxy Windows.
    for tentative in range(1, 5):
        try:
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({"http": proxy, "https": proxy})
            )
            request = urllib.request.Request(
                url,
                headers={
                    "User-Agent": "TorProxyManager/1.0",
                    "Connection": "close",
                    "Cache-Control": "no-cache",
                },
            )
            with opener.open(request, timeout=12) as response:
                result = json.loads(response.read().decode("utf-8"))

            ip = result.get("IP")
            is_tor = result.get("IsTor", False)
            if not isinstance(ip, str) or not ip:
                raise ValueError("Le service n'a pas renvoyé d'adresse IP.")
            ipaddress.ip_address(ip)
            log(f"IP de sortie : {ip}")
            log(f"Tor confirmé : {'Oui' if is_tor else 'Non'}")
            return ip, bool(is_tor)

        except Exception as exc:
            derniere_erreur = exc
            if tentative < 4:
                log(
                    f"Vérification IP temporairement interrompue "
                    f"(tentative {tentative}/4) : {type(exc).__name__}: {exc}. "
                    "Nouvelle tentative sans arrêter Tor…"
                )
                time.sleep(min(0.75 * tentative, 2.0))

    log(
        "Vérification IP impossible après 4 tentatives; Tor reste démarré : "
        f"{type(derniere_erreur).__name__}: {derniere_erreur}"
    )
    return None, False


def refresh_ip():
    global last_ip

    ip, is_tor = obtenir_infos_tor()

    if not ip or not is_tor:
        log("La sortie Tor n'a pas pu être confirmée.")
        return False

    old_ip = last_ip
    last_ip = ip
    set_ip(f"IP de sortie Tor : {ip}")
    set_tor_status("Statut Tor : confirmé")

    if old_ip and old_ip != ip:
        log(f"Nouvelle IP de sortie : {ip}")
    elif old_ip == ip:
        log("Même IP de sortie ; le changement n'est pas garanti.")
    else:
        log(f"IP Tor vérifiée : {ip}")

    return True


def renew_circuit_once(source="manuel"):
    """Fonction commune au bouton New IP et au renouvellement automatique."""
    global last_ip

    # Empêche deux SIGNAL NEWNYM / vérifications de s'entrecroiser si le bouton
    # est cliqué pendant le cycle automatique.
    if not renewal_lock.acquire(blocking=False):
        log("Renouvellement déjà en cours; demande ignorée pour éviter les conflits.")
        return False

    try:
        if not is_running():
            log("Renouvellement impossible : Tor n'est pas en cours d'exécution.")
            return False

        previous_ip = last_ip
        log(f"Renouvellement de circuit demandé ({source}).")
        if not request_new_circuit():
            log("Tor n'a pas accepté le renouvellement; Tor reste démarré.")
            return False

        log("Commande NEWNYM acceptée; vérification de l'IP de sortie…")
        # Le circuit a besoin d'un court délai pour être utilisé. On vérifie
        # plusieurs fois, mais on n'envoie pas de nouvelles commandes NEWNYM.
        for attempt in range(1, 4):
            if not is_running():
                log("Vérification interrompue car Tor est en cours d'arrêt.")
                return False
            time.sleep(1.0 if attempt == 1 else 1.5)
            ip, is_tor = obtenir_infos_tor()
            if ip and is_tor:
                last_ip = ip
                set_ip(f"IP de sortie Tor : {ip}")
                set_tor_status("Statut Tor : confirmé")
                if previous_ip and ip != previous_ip:
                    log(f"Nouvelle IP de sortie : {ip}")
                    return True
                if not previous_ip:
                    log(f"IP Tor vérifiée : {ip}")
                    return True
                if attempt < 3:
                    log(f"Tor confirmé, mais l'IP est encore identique (vérification {attempt}/3); nouvelle vérification…")
                else:
                    log("Tor est confirmé, mais l'IP n'a pas changé après plusieurs vérifications. Tor peut réutiliser la même sortie.")
                    return False
            elif attempt < 3:
                log(f"Vérification de l'IP non concluante ({attempt}/3); Tor reste actif et une nouvelle vérification sera tentée.")

        log("La nouvelle IP n'a pas pu être confirmée; Tor reste actif et le proxy Windows est conservé.")
        return False
    finally:
        renewal_lock.release()


# ============================================================
# DÉMARRAGE DE TOR
# ============================================================
def normal_connection_button():
    """Arrête Tor et restaure la connexion normale de Windows."""

    if not messagebox.askyesno(
        "Connexion normale",
        "Arrêter Tor, désactiver le renouvellement automatique "
        "et restaurer la connexion normale de Windows ?",
    ):
        return

    def worker():
        # Vérifie si une configuration précédente a été sauvegardée.
        had_backup = (
            saved_proxy is not None or PROXY_BACKUP.is_file()
        )

        # Arrête Tor et restaure les paramètres sauvegardés.
        stop_all()

        # Si aucune sauvegarde n'existe, désactive le proxy manuel
        # que Windows pourrait encore utiliser.
        if not had_backup:
            try:
                with winreg.OpenKey(
                    winreg.HKEY_CURRENT_USER,
                    REG_PATH,
                    0,
                    winreg.KEY_SET_VALUE,
                ) as key:
                    winreg.SetValueEx(
                        key,
                        "ProxyEnable",
                        0,
                        winreg.REG_DWORD,
                        0,
                    )

                notify_windows()
                log(
                    "Aucune sauvegarde trouvée : "
                    "proxy manuel Windows désactivé."
                )

            except Exception as exc:
                log(
                    "Impossible de désactiver le proxy Windows : "
                    f"{type(exc).__name__}: {exc}"
                )
                ui_call(
                    messagebox.showerror,
                    "Erreur",
                    "Impossible de désactiver le proxy Windows.\n"
                    f"{exc}",
                )
                return

        set_status("Connexion normale")
        set_tor_status("Statut Tor : arrêté")
        set_timer("Renouvellement désactivé")
        log("Connexion normale demandée.")

    threading.Thread(
        target=worker,
        name="RestoreNormalConnection",
        daemon=True,
    ).start()
    
def start_tor():
    global tor_process

    exe = tor_executable()
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    config = (
        f"SocksPort {SOCKS_HOST}:{SOCKS_PORT} IsolateSOCKSAuth\n"
        f"ControlPort {CONTROL_HOST}:{CONTROL_PORT}\n"
        "CookieAuthentication 1\n"
        f'DataDirectory "{DATA_DIR.resolve().as_posix()}"\n'
        # Tor écrit ses messages sur stdout, capturé dans tor_startup_error.log.
        # Éviter une directive Log avec un chemin Windows contenant des espaces.
    )

    TORRC.write_text(config, encoding="utf-8", newline="\n")
    log(f"Exécutable Tor : {exe}")
    log(f"Configuration Tor : {TORRC}")
    log("Démarrage de Tor...")

    # Double protection contre toute fenêtre console de tor.exe :
    # CREATE_NO_WINDOW + STARTUPINFO avec SW_HIDE.
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = subprocess.SW_HIDE

    with ERROR_LOG.open("w", encoding="utf-8") as error_file:
        tor_process = subprocess.Popen(
            [str(exe), "-f", str(TORRC)],
            cwd=str(exe.parent),
            stdin=subprocess.DEVNULL,
            stdout=error_file,
            stderr=subprocess.STDOUT,
            startupinfo=startupinfo,
            creationflags=subprocess.CREATE_NO_WINDOW,
            close_fds=True,
        )

    for _ in range(90):
        if tor_process.poll() is not None:
            details = ERROR_LOG.read_text(
                encoding="utf-8", errors="replace"
            )
            raise RuntimeError(
                "Tor s'est arrêté au démarrage.\n"
                + (details[-4000:] or "Aucun détail disponible.")
            )

        try:
            with socket.create_connection(
                (SOCKS_HOST, SOCKS_PORT), timeout=1
            ):
                log("Port SOCKS5 opérationnel.")
                break
        except OSError:
            time.sleep(1)
    else:
        raise TimeoutError(
            "Tor ne répond pas après 90 secondes. "
            "Consulte tor_startup_error.log et tor_debug.log."
        )

    # Attend le cookie, car SOCKS peut répondre avant le contrôle.
    cookie = DATA_DIR / "control_auth_cookie"
    for _ in range(20):
        if cookie.is_file() and cookie.stat().st_size == 32:
            log("Cookie de contrôle Tor détecté.")
            break
        if tor_process.poll() is not None:
            raise RuntimeError("Tor s'est arrêté avant de créer le cookie.")
        time.sleep(0.5)
    else:
        log("Attention : cookie de contrôle pas encore disponible.")


# ============================================================
# SAUVEGARDE ET RESTAURATION DU PROXY WINDOWS
# ============================================================

PROXY_BACKUP = BASE / "proxy_windows_backup.json"


def proxy_values():
    names = (
        "ProxyEnable",
        "ProxyServer",
        "ProxyOverride",
        "AutoConfigURL",
    )

    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER,
        REG_PATH,
        0,
        winreg.KEY_READ,
    ) as key:
        saved = {}

        for name in names:
            try:
                data, kind = winreg.QueryValueEx(key, name)
                saved[name] = {"data": data, "kind": kind}
            except FileNotFoundError:
                saved[name] = None

        return saved


def save_proxy_backup(saved):
    """Sauvegarde persistante avant toute modification de Windows."""
    temp = PROXY_BACKUP.with_suffix(".tmp")

    temp.write_text(
        json.dumps(saved, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(temp, PROXY_BACKUP)


def load_proxy_backup():
    if not PROXY_BACKUP.is_file():
        return None

    try:
        data = json.loads(PROXY_BACKUP.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Format de sauvegarde invalide.")
        return data
    except Exception as exc:
        log(f"Sauvegarde proxy illisible : {exc}")
        return None


def notify_windows():
    import ctypes

    wininet = ctypes.WinDLL("wininet", use_last_error=True)
    wininet.InternetSetOptionW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_void_p,
        ctypes.c_ulong,
    ]
    wininet.InternetSetOptionW.restype = ctypes.c_bool

    # INTERNET_OPTION_SETTINGS_CHANGED = 39
    # INTERNET_OPTION_REFRESH = 37
    wininet.InternetSetOptionW(None, 39, None, 0)
    wininet.InternetSetOptionW(None, 37, None, 0)


def restore_proxy_data(saved):
    """Restaure les valeurs sauvegardées dans le registre."""
    if not isinstance(saved, dict):
        raise ValueError("Sauvegarde du proxy invalide.")

    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER,
        REG_PATH,
        0,
        winreg.KEY_SET_VALUE,
    ) as key:
        for name in (
            "ProxyEnable",
            "ProxyServer",
            "ProxyOverride",
            "AutoConfigURL",
        ):
            value = saved.get(name)

            if value is None:
                try:
                    winreg.DeleteValue(key, name)
                except FileNotFoundError:
                    pass
            else:
                winreg.SetValueEx(
                    key,
                    name,
                    0,
                    value["kind"],
                    value["data"],
                )

    notify_windows()


def enable_proxy():
    global saved_proxy

    with proxy_lock:
        # Une sauvegarde persistante existe peut-être après un arrêt brutal.
        if saved_proxy is None:
            previous_backup = load_proxy_backup()

            if previous_backup is not None:
                saved_proxy = previous_backup
                log(
                    "Sauvegarde proxy précédente retrouvée. "
                    "Restauration avant une nouvelle activation."
                )
                restore_proxy_data(saved_proxy)
                saved_proxy = None
                PROXY_BACKUP.unlink(missing_ok=True)

            saved_proxy = proxy_values()
            save_proxy_backup(saved_proxy)

        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                REG_PATH,
                0,
                winreg.KEY_SET_VALUE,
            ) as key:
                winreg.SetValueEx(
                    key, "ProxyServer", 0, winreg.REG_SZ,
                    f"http={HTTP_HOST}:{HTTP_PORT};"
                    f"https={HTTP_HOST}:{HTTP_PORT}",
                )
                winreg.SetValueEx(
                    key, "ProxyOverride", 0, winreg.REG_SZ, ""
                )
                winreg.SetValueEx(
                    key, "ProxyEnable", 0, winreg.REG_DWORD, 1
                )

                try:
                    winreg.DeleteValue(key, "AutoConfigURL")
                except FileNotFoundError:
                    pass

            notify_windows()

            # Relit les paramètres après écriture pour confirmer que Windows
            # conserve bien le proxy local attendu.
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                REG_PATH,
                0,
                winreg.KEY_READ,
            ) as verify_key:
                enabled = winreg.QueryValueEx(verify_key, "ProxyEnable")[0]
                server_value = winreg.QueryValueEx(verify_key, "ProxyServer")[0]

            expected_server = (
                f"http={HTTP_HOST}:{HTTP_PORT};https={HTTP_HOST}:{HTTP_PORT}"
            )
            if enabled != 1 or server_value != expected_server:
                raise RuntimeError(
                    "Windows n'a pas conservé les paramètres du proxy "
                    f"(ProxyEnable={enabled}, ProxyServer={server_value!r})."
                )

            log(
                "Proxy Windows vérifié : activé, "
                f"serveur={server_value}."
            )

        except Exception:
            # Si l'activation échoue, tente une restauration immédiate.
            try:
                restore_proxy_data(saved_proxy)
                PROXY_BACKUP.unlink(missing_ok=True)
                saved_proxy = None
            except Exception as restore_error:
                log(f"Restauration après erreur : {restore_error}")
            raise


def restore_proxy():
    global saved_proxy

    with proxy_lock:
        saved = saved_proxy

        if saved is None:
            saved = load_proxy_backup()

        if saved is None:
            log("Aucune sauvegarde proxy à restaurer.")
            return

        restore_proxy_data(saved)

        saved_proxy = None
        PROXY_BACKUP.unlink(missing_ok=True)
        log("Proxy Windows d'origine restauré.")



def auto_circuit_loop():
    global auto_circuit

    try:
        while auto_circuit and is_running():
            interval = max(1, int(config.get("delay_seconds", 5)))
            for seconds in range(interval, 0, -1):
                if not auto_circuit or not is_running():
                    return

                set_timer(f"Prochain circuit dans : {seconds}s")
                set_auto_text(f"Proxy Tor {seconds}s")

                time.sleep(1)

            if not auto_circuit or not is_running():
                return

            # Si la case est cochée, continuer le renouvellement même pendant les téléchargements.
            # Tor ne garantit pas que les sockets déjà ouvertes changeront de sortie; certaines
            # connexions peuvent être réinitialisées. Les fragments .part sont conservés pour reprise.
            log("Compte à rebours terminé : demande d'un nouveau circuit (téléchargements actifs possibles).")
            renew_circuit_once("automatique")

    except Exception as exc:
        log(
            f"Erreur du renouvellement automatique : "
            f"{type(exc).__name__}: {exc}"
        )

    finally:
        if not auto_circuit:
            set_timer("Renouvellement désactivé")
            set_auto_text("Proxy Tor 5s")
        elif not is_running():
            set_timer("En attente du démarrage de Tor")



def activate_auto_circuit():
    global auto_circuit, circuit_thread

    if not is_running():
        log("Tor n'est pas encore prêt pour le renouvellement automatique.")
        return

    if circuit_thread is not None and circuit_thread.is_alive():
        if auto_circuit:
            return

    auto_circuit = True

    circuit_thread = threading.Thread(
        target=auto_circuit_loop,
        name="TorCircuitRenewal",
        daemon=True,
    )
    circuit_thread.start()

    log("Renouvellement automatique activé.")


def force_kill_tor():
    """Arrête les processus tor.exe résiduels avant un nouveau démarrage."""
    log("Vérification des anciens processus Tor...")

    try:
        result = subprocess.run(
            ["taskkill", "/F", "/T", "/IM", "tor.exe"],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=getattr(
                subprocess, "CREATE_NO_WINDOW", 0
            ),
            check=False,
        )

        if result.returncode == 0:
            log("Anciens processus Tor arrêtés.")
        else:
            output = (result.stdout + "\n" + result.stderr).strip()
            if "not found" in output.lower() or "introuvable" in output.lower():
                log("Aucun ancien processus Tor trouvé.")
            else:
                log(
                    "Résultat de l'arrêt des anciens processus Tor : "
                    + (output[-1000:] or str(result.returncode))
                )

    except subprocess.TimeoutExpired:
        raise RuntimeError(
            "Délai dépassé pendant l'arrêt des anciens processus Tor."
        )
        
def start_all():
    global running, starting, stopping, last_ip

    with state_lock:
        if running or starting:
            log("Tor fonctionne déjà ou démarre.")
            return

        starting = True
        stopping = False

    try:
        force_kill_tor()

        start_tor()
        start_http_proxy()

        # Confirme la sortie Tor avant de modifier Windows.
        ip, is_tor = obtenir_infos_tor()

        if not ip or not is_tor:
            raise RuntimeError(
                "Sortie Tor non confirmée. "
                "Le proxy Windows ne sera pas activé."
            )

        last_ip = ip
        set_ip(f"IP de sortie Tor : {ip}")
        set_tor_status("Statut Tor : confirmé")

        enable_proxy()

        with state_lock:
            if stopping:
                raise RuntimeError(
                    "Arrêt demandé pendant le démarrage."
                )
            running = True

        set_status("Connecté à Tor")
        log("Tor et le proxy HTTP sont opérationnels.")

        if config.get("auto", False) and auto_var.get():
            try:
                activate_auto_circuit()
            except Exception as exc:
                log(
                    "Erreur d'activation du renouvellement automatique : "
                    f"{type(exc).__name__}: {exc}"
                )
                
            except Exception as exc:
                log(
                    "Erreur d'activation du renouvellement automatique : "
                    f"{type(exc).__name__}: {exc}"
                )
                set_timer("Renouvellement automatique arrêté")

    except Exception as exc:
        log(f"Erreur de démarrage : {type(exc).__name__}: {exc}")
        log(traceback.format_exc())

        try:
            restore_proxy()
        except Exception as restore_error:
            log(
                "Restauration du proxy impossible : "
                f"{restore_error}"
            )

        stop_http_proxy()

        process = tor_process
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

        set_status("Erreur")
        set_tor_status("Statut Tor : non confirmé")

    finally:
        with state_lock:
            if not (
                tor_process
                and tor_process.poll() is None
                and http_server is not None
                and not stopping
            ):
                running = False

            starting = False



def stop_all():
    global running, starting, stopping, auto_circuit, tor_process

    with state_lock:
        stopping = True
        running = False
        auto_circuit = False

    log("Arrêt de Tor demandé.")

    try:
        restore_proxy()
    except Exception as exc:
        log(f"Restauration du proxy impossible : {exc}")

    stop_http_proxy()

    # Conserver la référence au processus jusqu'à son arrêt complet.
    process = tor_process

    if process is not None:
        if process.poll() is None:
            try:
                process.terminate()
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            except OSError as exc:
                log(f"Erreur pendant l'arrêt de Tor : {exc}")

        if process.poll() is not None:
            log("Processus Tor arrêté.")
            tor_process = None
        else:
            log("Attention : le processus Tor est toujours actif.")
    else:
        log("Aucun processus Tor enregistré.")

    set_status("Arrêté")
    set_tor_status("Statut Tor : arrêté")
    set_timer("Renouvellement désactivé")
    set_auto_text("Proxy Tor 5s")
    ui_call(auto_var.set, False)

    with state_lock:
        starting = False
        stopping = False

        

# ============================================================
# RENOUVELLEMENT AUTOMATIQUE
# ============================================================


def auto_circuit_loop():
    global auto_circuit

    try:
        while auto_circuit and is_running():
            interval = max(1, int(config.get("delay_seconds", 5)))
            for seconds in range(interval, 0, -1):
                if not auto_circuit or not is_running():
                    return

                set_timer(f"Prochain circuit dans : {seconds}s")
                set_auto_text(f"Proxy Tor {seconds}s")

                time.sleep(1)

            if not auto_circuit or not is_running():
                return

            # Si la case est cochée, continuer le renouvellement même pendant les téléchargements.
            # Tor ne garantit pas que les sockets déjà ouvertes changeront de sortie; certaines
            # connexions peuvent être réinitialisées. Les fragments .part sont conservés pour reprise.
            log("Compte à rebours terminé : demande d'un nouveau circuit (téléchargements actifs possibles).")
            renew_circuit_once("automatique")

    except Exception as exc:
        log(
            f"Erreur du renouvellement automatique : "
            f"{type(exc).__name__}: {exc}"
        )

    finally:
        if not auto_circuit:
            set_timer("Renouvellement désactivé")
            set_auto_text("Proxy Tor 5s")
        elif not is_running():
            set_timer("En attente du démarrage de Tor")


def toggle_auto():
    global auto_circuit

    checked = bool(auto_var.get())
    config["auto"] = checked

    try:
        save_config(config)
    except Exception as exc:
        log(f"Erreur de sauvegarde de la configuration : {exc}")

    if not checked:
        auto_circuit = False
        set_timer("Renouvellement désactivé")
        set_auto_text("Proxy Tor 5s")
        log("Renouvellement automatique désactivé.")
        return

    if not is_running():
        log("Mode automatique en attente : Tor n'est pas prêt.")
        set_timer("En attente du démarrage de Tor")
        return

    activate_auto_circuit()


def on_auto_checkbox_changed():
    """Enregistre et applique le changement de la case."""
    toggle_auto()

def start_button():
    threading.Thread(
        target=start_all,
        name="TorStartup",
        daemon=True,
    ).start()

def stop_button():
    threading.Thread(
        target=stop_all,
        name="TorShutdown",
        daemon=True,
    ).start()


def visit_tor_check():
    """Ouvre le site officiel de vérification Tor dans le navigateur par défaut."""
    url = "https://check.torproject.org/"
    try:
        log(f"Ouverture du site de vérification Tor : {url}")
        opened = webbrowser.open(url, new=2)
        if not opened:
            log("Le navigateur n'a pas confirmé l'ouverture du site.")
    except Exception as exc:
        log(f"Impossible d'ouvrir le site de vérification Tor : {type(exc).__name__}: {exc}")
        messagebox.showerror(
            "Ouverture du site impossible",
            f"Impossible d'ouvrir le site de vérification Tor.\n\n{exc}",
        )


def circuit_button():
    """Demande une nouvelle IP une seule fois, sans toucher à la case à cocher."""
    if not is_running():
        messagebox.showwarning(
            "Tor",
            "Démarre Tor et attends la confirmation de connexion avant de demander une nouvelle IP.",
        )
        return

    threading.Thread(
        target=manual_circuit,
        name="TorManualNewIP",
        daemon=True,
    ).start()


def manual_circuit():
    """Lance exactement la même fonction que la case automatique, sans la modifier."""
    renew_circuit_once("bouton New IP")


def clear_log():
    log_box.configure(state="normal")
    log_box.delete("1.0", "end")
    log_box.configure(state="disabled")


def ui_log_poll():
    while True:
        try:
            item = events.get_nowait()
        except queue.Empty:
            break

        try:
            log_box.configure(state="normal")
            log_box.insert("end", item + "\n")
            log_box.see("end")
            log_box.configure(state="disabled")
        except tk.TclError:
            return

    root.after(150, ui_log_poll)


def save_download_options(*_args):
    """Sauvegarde les options de téléchargement et le répertoire sélectionné."""
    try:
        workers = max(1, min(MAX_PROXIES_PER_DOWNLOAD, int(download_segments_var.get())))
        retries = max(1, min(10, int(download_retries_var.get())))
        config["segments_per_download"] = workers
        config["max_retries"] = retries
        if "download_destination_var" in globals():
            destination = download_destination_var.get().strip()
            if destination:
                config["download_directory"] = str(Path(destination).expanduser().parent)
        save_config(config)
        return True
    except (ValueError, OSError, RuntimeError) as exc:
        try:
            log(f"Options non sauvegardées (valeur invalide ou erreur disque) : {exc}")
        except Exception:
            pass
        return False


def on_worker_spinbox_change():
    save_download_options()


def on_retry_spinbox_change():
    save_download_options()


def on_close():
    if not messagebox.askyesno(
        "Quitter",
        "Arrêter Tor, restaurer le proxy Windows et quitter ?",
    ):
        return

    # Sauvegarde options et file avant l’arrêt. Les fragments restent sur disque.
    save_download_options()
    save_download_queue()
    log("File des téléchargements sauvegardée; les fragments incomplets restent disponibles pour reprise.")
    # Arrêt synchrone pour restaurer les paramètres Windows. Les transferts interrompus seront repris au prochain lancement.
    stop_all()
    root.destroy()


# ============================================================
# TÉLÉCHARGEMENT SEGMENTÉ : callbacks de l'interface
# ============================================================

download_running = False
download_started_at = 0.0
download_bytes_latest = 0
download_jobs = queue.Queue()
download_queue_lock = threading.Lock()
download_worker_active = False
download_job_counter = 0
active_download_job = None
failed_download_jobs = []
download_queue_rows = {}
DOWNLOAD_QUEUE_FILE = BASE / "downloads_queue.json"


def save_download_queue():
    """Persist active, pending and failed jobs so closing the GUI doesn't lose the queue."""
    try:
        with download_queue_lock:
            pending = list(getattr(download_jobs, "queue", []))
            active = dict(active_download_job) if isinstance(active_download_job, dict) else None
            failed = [dict(job) for job in failed_download_jobs]
            payload = {
                "version": 1,
                "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "active": active,
                "jobs": pending,
                "failed": failed,
                "next_id": download_job_counter + 1,
            }
            temp = DOWNLOAD_QUEUE_FILE.with_suffix(".tmp")
            temp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(temp, DOWNLOAD_QUEUE_FILE)
    except Exception as exc:
        try:
            log(f"Impossible de sauvegarder la file des téléchargements : {exc}")
        except Exception:
            pass


def restore_saved_download_queue():
    """Restore active/pending/failed jobs on startup; fragment files remain on disk."""
    global download_job_counter
    if not DOWNLOAD_QUEUE_FILE.is_file():
        return
    try:
        data = json.loads(DOWNLOAD_QUEUE_FILE.read_text(encoding="utf-8"))
        restored = []
        if isinstance(data.get("active"), dict):
            restored.append(data["active"])
        restored.extend(j for j in data.get("jobs", []) if isinstance(j, dict))
        restored.extend(j for j in data.get("failed", []) if isinstance(j, dict))
        seen = set()
        for job in restored:
            if not job.get("url") or not job.get("destination"):
                continue
            key = (job.get("url"), job.get("destination"), job.get("workers", 4), job.get("retries", 3))
            if key in seen:
                continue
            seen.add(key)
            download_jobs.put(job)
            download_job_counter = max(download_job_counter, int(job.get("id", 0)))
            row = f"#{job.get('id', '?')}  À reprendre — {job['url']} → {job['destination']} [{job.get('workers', 4)} workers]"
            download_queue_list.insert("end", row)
            download_queue_rows[job.get("id")] = download_queue_list.size() - 1
        download_job_counter = max(download_job_counter, int(data.get("next_id", 1)) - 1)
        if restored:
            log(f"File restaurée : {len(seen)} téléchargement(s). Les fragments existants seront vérifiés et repris.")
            save_download_queue()
    except Exception as exc:
        log(f"Impossible de restaurer la file {DOWNLOAD_QUEUE_FILE.name} : {exc}")


def format_bytes(value):
    value = float(max(0, value))
    for unit in ("o", "Kio", "Mio", "Gio", "Tio"):
        if value < 1024 or unit == "Tio":
            return f"{value:.1f} {unit}" if unit != "o" else f"{int(value)} o"
        value /= 1024
    return f"{value:.1f} Tio"


def suggest_download_filename(*_):
    """Déduit automatiquement un nom de fichier du chemin URL si le champ est encore générique."""
    raw_url = download_url_var.get().strip()
    if not raw_url.startswith(("http://", "https://")):
        return
    current = download_destination_var.get().strip()
    default_name = "fichier_telecharge"
    try:
        from urllib.parse import unquote
        name = Path(unquote(urlsplit(raw_url).path)).name
        if not name:
            return
        if not current or Path(current).name == default_name:
            folder = Path(config.get("download_directory", str(BASE / "downloads")))
            download_destination_var.set(str(folder / name))
    except Exception:
        pass



def browse_download_destination():
    selected = filedialog.askdirectory(
        title="Choisir le dossier de téléchargement",
        initialdir=download_destination_var.get()
        if Path(download_destination_var.get()).is_dir()
        else str(BASE)
    )

    if selected:
        download_destination_var.set(selected)
        config["download_directory"] = selected
        save_config(config)
        log(f"Dossier de téléchargement défini : {selected}")



def prepare_download_destination(url):
    """Utilise toujours le dossier downloads, jamais le nom du fichier."""
    destination = BASE / "downloads"

    try:
        destination.mkdir(parents=True, exist_ok=True)

        result = str(destination.resolve())
        download_destination_var.set(result)
        config["download_directory"] = result
        save_config(config)

        log(f"Dossier de destination : {result}")
        return result

    except OSError as exc:
        log(f"Erreur de destination : {exc}")
        messagebox.showerror(
            "Erreur de destination",
            f"Impossible d'utiliser le dossier downloads :\n{exc}"
        )
        return None




def start_parallel_download(_resume_queue=False):
    """Ajoute un téléchargement ou relance la file existante."""
    global download_running
    global download_started_at
    global download_bytes_latest
    global download_worker_active
    global download_job_counter

    if not _resume_queue:
        download_state["paused"] = False

        url = download_url_var.get().strip()

        # Toujours utiliser le dossier downloads.
        destination_path = BASE / "downloads"

        if not url.startswith(("http://", "https://")):
            messagebox.showwarning(
                "URL invalide",
                "Entre une URL HTTP ou HTTPS valide."
            )
            return

        try:
            # Crée le dossier s'il n'existe pas.
            destination_path.mkdir(parents=True, exist_ok=True)
            destination = str(destination_path.resolve())

            # Affiche et sauvegarde uniquement le chemin du dossier.
            download_destination_var.set(destination)
            config["download_directory"] = destination
            save_config(config)

        except (OSError, ValueError) as exc:
            messagebox.showerror(
                "Erreur de destination",
                f"Impossible d'utiliser le dossier downloads :\n{exc}"
            )
            log(f"Erreur de destination : {exc}")
            return

        try:
            segment_count = max(
                1, min(200, int(download_segments_var.get()))
            )
            retries = max(
                1, min(10, int(download_retries_var.get()))
            )
        except (ValueError, tk.TclError):
            messagebox.showwarning(
                "Paramètres invalides",
                "Le nombre de workers ou de tentatives est invalide."
            )
            return

        download_job_counter += 1

        job = {
            "id": download_job_counter,
            "url": url,
            "destination": destination,
            "workers": segment_count,
            "retries": retries,
        }

        download_jobs.put(job)

        try:
            download_queue_list.insert(
                "end",
                f"#{job['id']}  0.0% — En attente — "
                f"{url} → {destination} [{segment_count} workers]"
            )
            download_queue_rows[job["id"]] = (
                download_queue_list.size() - 1
            )
        except Exception:
            pass

        save_download_queue()

        log(
            f"Téléchargement #{job['id']} ajouté à la file. "
            f"Destination : {destination}"
        )

        download_status_var.set(
            f"En file : {download_jobs.qsize()} téléchargement(s) "
            "en attente ou actif(s)."
        )

    with download_queue_lock:
        if download_worker_active:
            return
        download_worker_active = True

    def worker():
        global download_running, download_started_at, download_bytes_latest, download_worker_active, active_download_job, failed_download_jobs
        try:
            while True:
                with download_queue_lock:
                    if download_state["paused"]:
                        download_worker_active = False
                        break
                    try:
                        job = download_jobs.get_nowait()
                    except queue.Empty:
                        download_worker_active = False
                        break
                with download_queue_lock:
                    active_download_job = dict(job)
                save_download_queue()
                download_cancel_event.clear()
                download_running = True
                download_started_at = time.monotonic()
                download_bytes_latest = 0
                ui_call(download_progress_var.set, 0)
                ui_call(assembly_progress_var.set, 0)
                ui_call(assembly_status_var.set, "Reconstitution : en attente")
                ui_call(download_status_var.set, f"Téléchargement #{job['id']} : préparation des circuits Tor…")
                log(f"Début du téléchargement #{job['id']} : {job['url']}")

                def progress(received, total, job_id=job["id"]):
                    global download_bytes_latest
                    download_bytes_latest = received
                    percent = 100.0 * received / max(1, total)
                    elapsed = max(0.001, time.monotonic() - download_started_at)
                    speed = received / elapsed
                    ui_call(download_progress_var.set, percent)
                    ui_call(download_status_var.set, f"#{job_id} — {percent:.1f}% — {format_bytes(received)} / {format_bytes(total)} — {format_bytes(speed)}/s")
                    def update_job_row():
                        row = download_queue_rows.get(job_id)
                        if row is not None and row < download_queue_list.size():
                            old = download_queue_list.get(row)
                            prefix = old.split("—", 1)[0].strip()
                            was_selected = row in download_queue_list.curselection()
                            download_queue_list.delete(row)
                            download_queue_list.insert(row, f"{prefix} — {percent:.1f}% — {format_bytes(received)} / {format_bytes(total)} — {format_bytes(speed)}/s")
                            if was_selected:
                                download_queue_list.selection_set(row)
                    ui_call(update_job_row)

                try:
                    # Construit un petit pool initial; chaque bloc demande ensuite sa session isolée.
                    tor_pool = build_tor_proxy_pool(
                        count=min(MAX_PROXIES_PER_DOWNLOAD, job["workers"]),
                        timeout=max(5, min(int(config.get("connect_timeout", 15)), 15)),
                        log_callback=log,
                    )
                    def assembly_progress(received, total, job_id=job["id"]):
                        percent = 100.0 * received / max(1, total)
                        ui_call(assembly_progress_var.set, percent)
                        ui_call(assembly_status_var.set, f"Reconstitution #{job_id} — {percent:.1f}% — {format_bytes(received)} / {format_bytes(total)}")

                    result = download_file_parallel(
                        job["url"], job["destination"], tor_pool,
                        segments_per_download=job["workers"], max_retries=job["retries"],
                        connect_timeout=int(config.get("connect_timeout", 15)),
                        read_timeout=int(config.get("read_timeout", 60)),
                        progress_callback=progress, log_callback=log,
                        assembly_progress_callback=assembly_progress,
                    )
                    ui_call(download_status_var.set, f"Téléchargement #{job['id']} terminé : {result}")
                    log(f"Téléchargement #{job['id']} terminé : {result}")
                except DownloadCancelled:
                    mode = download_cancel_mode.pop(job["id"], "delete")
                    cleanup = download_cancel_cleanup.pop(job["id"], False)
                    if mode == "stop":
                        with download_queue_lock:
                            failed_download_jobs.append(dict(job))
                        log(f"Téléchargement #{job['id']} arrêté; fragments conservés, reprise possible.")
                        ui_call(download_status_var.set, f"Téléchargement #{job['id']} arrêté — fragments conservés.")
                        ui_call(set_download_row_text, dict(job), "Arrêté (fragments conservés)")
                    else:
                        download_queue_rows.pop(job["id"], None)
                        log(f"Téléchargement #{job['id']} annulé et retiré de la file.")
                        ui_call(download_status_var.set, f"Téléchargement #{job['id']} annulé.")
                        ui_call(remove_download_rows, [job["id"]])
                        if cleanup:
                            delete_download_parts(job)
                except Exception as exc:
                    log(f"Échec du téléchargement #{job['id']} : {type(exc).__name__}: {exc}. Les fragments sont conservés; le travail restera dans la file sauvegardée.")
                    ui_call(download_status_var.set, f"Échec #{job['id']} — fragments conservés; relance possible après rétablissement de Tor.")
                    with download_queue_lock:
                        failed_download_jobs.append(dict(job))
                finally:
                    download_running = False
                    with download_queue_lock:
                        active_download_job = None
                    download_jobs.task_done()
                    save_download_queue()
                    row = download_queue_rows.get(job["id"])
                    if row is not None:
                        ui_call(lambda r=row: download_queue_list.itemconfig(r, foreground="gray"))
            if not download_state["paused"]:
                ui_call(download_status_var.set, "File de téléchargements terminée.")
        finally:
            download_running = False
            with download_queue_lock:
                download_worker_active = False
                pending_jobs = not download_jobs.empty()
            ui_call(lambda: download_start_button.configure(state="normal"))
            # Si une tâche est arrivée au moment exact où la file se vidait, relancer sans en ajouter.
            if pending_jobs:
                ui_call(start_parallel_download_worker_if_needed)

    threading.Thread(target=worker, name="ParallelDownloadQueue", daemon=True).start()


def resume_saved_downloads():
    """Réinsère les téléchargements en échec dans la file pour reprendre leurs fragments."""
    global failed_download_jobs
    download_state["paused"] = False
    with download_queue_lock:
        retry = [dict(job) for job in failed_download_jobs]
        failed_download_jobs.clear()
        for job in retry:
            download_jobs.put(job)
    for job in retry:
        set_download_row_text(job, "En attente")
    if retry:
        log(f"{len(retry)} téléchargement(s) en échec replacé(s) dans la file; les fragments existants seront repris.")
        save_download_queue()
    start_parallel_download(_resume_queue=True)


def start_parallel_download_worker_if_needed():
    """Relance le worker si un ajout arrive exactement au moment où la file se vide."""
    global download_worker_active
    with download_queue_lock:
        if download_worker_active or download_jobs.empty() or download_state["paused"]:
            return
    start_parallel_download(_resume_queue=True)


# ============================================================
# SUPPRESSION DE TÉLÉCHARGEMENTS DE LA FILE
# ============================================================

download_selected_cache = []  # ids sélectionnés (secours si la sélection saute)


def remember_queue_selection(_event=None):
    download_selected_cache[:] = [
        _queue_row_id(download_queue_list.get(i))
        for i in download_queue_list.curselection()
        if _queue_row_id(download_queue_list.get(i)) is not None
    ]


def get_selected_queue_rows():
    """Indices sélectionnés, avec repli sur la dernière sélection connue."""
    rows = list(download_queue_list.curselection())

    if rows:
        return rows

    wanted = set(download_selected_cache)
    return [
        i for i in range(download_queue_list.size())
        if _queue_row_id(download_queue_list.get(i)) in wanted
    ]


def set_download_row_text(job, label):
    """Remplace le texte d'une ligne (thread interface)."""
    row = download_queue_rows.get(job.get("id"))

    if row is None or row >= download_queue_list.size():
        return

    was_selected = row in download_queue_list.curselection()
    download_queue_list.delete(row)
    download_queue_list.insert(
        row,
        f"#{job.get('id', '?')}  {label} — {job.get('url', '')} → "
        f"{job.get('destination', '')} [{job.get('workers', 4)} workers]",
    )
    download_queue_list.itemconfig(row, foreground="")

    if was_selected:
        download_queue_list.selection_set(row)


def stop_active_download():
    """Arrête le téléchargement en cours (fragments conservés) et met la file en pause."""
    job_id = None

    with download_queue_lock:
        active = active_download_job

        if download_running and isinstance(active, dict):
            job_id = active.get("id")
            download_state["paused"] = True
            download_cancel_mode[job_id] = "stop"
            download_cancel_cleanup[job_id] = False
            download_cancel_event.set()

    if job_id is None:
        messagebox.showinfo("Arrêter", "Aucun téléchargement n'est en cours.")
        return

    log(f"Arrêt du téléchargement #{job_id} demandé (fragments conservés).")
    download_status_var.set(f"Arrêt du téléchargement #{job_id} en cours…")


def start_selected_downloads():
    """Fait passer la sélection en tête de file et la démarre."""
    rows = get_selected_queue_rows()

    if not rows:
        messagebox.showinfo(
            "Démarrer",
            "Sélectionne d'abord un téléchargement dans la file.",
        )
        return

    ids = []
    for index in rows:
        row_id = _queue_row_id(download_queue_list.get(index))
        if row_id is not None and row_id not in ids:
            ids.append(row_id)

    moved, already, finished, from_failed = [], [], [], 0

    with download_queue_lock:
        active = active_download_job

        for job_id in ids:
            if (
                download_running
                and isinstance(active, dict)
                and active.get("id") == job_id
            ):
                already.append(job_id)
                continue

            job = None

            with download_jobs.mutex:
                for item in list(download_jobs.queue):
                    if item.get("id") == job_id:
                        download_jobs.queue.remove(item)
                        job = dict(item)
                        break

            if job is None:
                for item in list(failed_download_jobs):
                    if item.get("id") == job_id:
                        failed_download_jobs.remove(item)
                        job = dict(item)
                        from_failed += 1
                        break

            if job is None:
                finished.append(job_id)
            else:
                moved.append(job)

        with download_jobs.mutex:
            for job in reversed(moved):
                download_jobs.queue.appendleft(job)
            download_jobs.unfinished_tasks += from_failed

        if moved:
            download_state["paused"] = False

    for job in moved:
        set_download_row_text(job, "En attente")

    if not moved:
        if already:
            messagebox.showinfo("Démarrer", "Ce téléchargement est déjà en cours.")
        elif finished:
            messagebox.showinfo(
                "Démarrer",
                "Ce téléchargement est déjà terminé : il n'est plus à démarrer.",
            )
        return

    save_download_queue()
    log(f"{len(moved)} téléchargement(s) placé(s) en tête de file et démarré(s).")

    if download_running:
        download_status_var.set(
            "Sélection placée en tête : elle démarre juste après le "
            "téléchargement en cours (utilise « Arrêter » pour l'interrompre)."
        )
    else:
        download_status_var.set("Démarrage de la sélection…")

    start_parallel_download(_resume_queue=True)


def _queue_row_id(text):
    import re as _re

    match = _re.match(r"#(\d+)", str(text))
    return int(match.group(1)) if match else None


def remove_download_rows(ids):
    """Retire des lignes de la liste puis reconstruit la table id -> ligne."""
    ids = set(ids)

    for index in range(download_queue_list.size() - 1, -1, -1):
        if _queue_row_id(download_queue_list.get(index)) in ids:
            download_queue_list.delete(index)

    download_selected_cache[:] = [i for i in download_selected_cache if i not in ids]
    download_queue_rows.clear()
    for index in range(download_queue_list.size()):
        row_id = _queue_row_id(download_queue_list.get(index))
        if row_id is not None:
            download_queue_rows[row_id] = index


def delete_download_parts(job):
    """Supprime UNIQUEMENT le dossier de fragments '<fichier>.parts'.

    Le fichier final et son dossier ne sont jamais touchés.
    """
    try:
        destination = Path(job["destination"])
        parts_root = destination.parent / (destination.name + ".parts")

        if (
            parts_root.name != destination.name + ".parts"
            or parts_root.parent != destination.parent
        ):
            return False

        if not parts_root.is_dir():
            return False

        with download_queue_lock:
            others = list(getattr(download_jobs, "queue", []))
            others += list(failed_download_jobs)
            if isinstance(active_download_job, dict):
                others.append(active_download_job)

        for other in others:
            if (
                other.get("id") != job.get("id")
                and str(other.get("destination")) == str(job["destination"])
            ):
                log(
                    f"Fragments conservés : {parts_root} est encore "
                    "utilisé par un autre téléchargement de la file."
                )
                return False

        shutil.rmtree(parts_root)
        log(f"Dossier de fragments supprimé : {parts_root}")
        return True
    except Exception as exc:
        log(f"Impossible de supprimer les fragments : {exc}")
        return False


def delete_selected_downloads(_event=None):
    selection = get_selected_queue_rows()

    if not selection:
        messagebox.showinfo(
            "File d'attente",
            "Sélectionne d'abord un ou plusieurs téléchargements "
            "à supprimer dans la file.",
        )
        return

    ids = []
    for index in selection:
        row_id = _queue_row_id(download_queue_list.get(index))
        if row_id is not None and row_id not in ids:
            ids.append(row_id)

    if not ids:
        return

    answer = messagebox.askyesnocancel(
        "Supprimer de la file",
        f"Retirer {len(ids)} téléchargement(s) de la file ?\n\n"
        "Oui : retirer ET supprimer leurs dossiers de fragments (.parts) "
        "uniquement.\n"
        "Non : retirer seulement de la file (fragments conservés).\n"
        "Annuler : ne rien faire.\n\n"
        "Le fichier final déjà téléchargé n'est jamais supprimé.",
    )

    if answer is None:
        return

    delete_parts = bool(answer)
    removed_rows = []
    parts_jobs = []

    for job_id in ids:
        job = None

        with download_queue_lock:
            active = active_download_job

            if (
                download_running
                and isinstance(active, dict)
                and active.get("id") == job_id
            ):
                # Téléchargement en cours : annulation propre par le worker.
                download_cancel_cleanup[job_id] = delete_parts
                download_cancel_mode[job_id] = "delete"
                download_cancel_event.set()
                log(f"Annulation du téléchargement #{job_id} demandée.")
                continue

            with download_jobs.mutex:
                for item in list(download_jobs.queue):
                    if item.get("id") == job_id:
                        download_jobs.queue.remove(item)
                        download_jobs.unfinished_tasks = max(
                            0, download_jobs.unfinished_tasks - 1
                        )
                        job = dict(item)
                        break

            if job is None:
                for item in list(failed_download_jobs):
                    if item.get("id") == job_id:
                        failed_download_jobs.remove(item)
                        job = dict(item)
                        break

        removed_rows.append(job_id)

        if job is not None and delete_parts:
            parts_jobs.append(job)

    if removed_rows:
        remove_download_rows(removed_rows)
        log(f"{len(removed_rows)} téléchargement(s) retiré(s) de la file.")

    save_download_queue()

    if parts_jobs:
        threading.Thread(
            target=lambda: [delete_download_parts(j) for j in parts_jobs],
            name="DeleteDownloadParts",
            daemon=True,
        ).start()

    download_status_var.set(
        f"File mise à jour : {download_jobs.qsize()} en attente."
    )


# ============================================================
# MISE À JOUR (ancien update.py intégré)
# ============================================================

import re as _upd_re
import urllib.parse as _upd_parse
from html.parser import HTMLParser as _UpdHTMLParser

UPDATE_PAGE_URL = (
    "https://www.mediafire.com/file/"
    "n1jebw79zymb7k6/TorProxyManager.7z"
)
UPDATE_FILENAME = "TorProxyManager.7z"
UPDATE_DIR = BASE
UPDATE_ARCHIVE = UPDATE_DIR / UPDATE_FILENAME

# Proxy facultatif : exemple http://127.0.0.1:8080
UPDATE_PROXY_URL = os.environ.get("HTTP_PROXY", "").strip()


def update_valid_download_url(url):
    try:
        parsed = urlsplit(url)
        hostname = (parsed.hostname or "").lower()

        return (
            parsed.scheme == "https"
            and "download" in hostname
            and "mediafire.com" in hostname
            and parsed.path.endswith("/" + UPDATE_FILENAME)
        )
    except (ValueError, TypeError):
        return False


class UpdateLinkParser(_UpdHTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() != "a":
            return

        attrs = dict(attrs)
        href = attrs.get("href", "")

        if not href:
            return

        if attrs.get("id") == "downloadButton":
            self.links.append(href)
        elif "popsok" in (attrs.get("class") or "").split():
            self.links.append(href)


def update_make_opener():
    handlers = [urllib.request.HTTPRedirectHandler()]

    if UPDATE_PROXY_URL:
        handlers.append(
            urllib.request.ProxyHandler({
                "http": UPDATE_PROXY_URL,
                "https": UPDATE_PROXY_URL,
            })
        )

    return urllib.request.build_opener(*handlers)


def update_get_headers(referer=None):
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": (
            "text/html,application/xhtml+xml,"
            "application/xml;q=0.9,*/*;q=0.8"
        ),
        "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
        "Connection": "keep-alive",
    }

    if referer:
        headers["Referer"] = referer

    return headers


def update_find_download_url(opener):
    """Recherche le lien de téléchargement actuel dans la page."""
    request = urllib.request.Request(
        UPDATE_PAGE_URL, headers=update_get_headers()
    )

    with opener.open(request, timeout=30) as response:
        page_url = response.geturl()
        html = response.read().decode("utf-8", errors="replace")

    parser = UpdateLinkParser()
    parser.feed(html)

    for href in parser.links:
        candidate = _upd_parse.urljoin(page_url, href.strip())

        if update_valid_download_url(candidate):
            return candidate

    pattern = _upd_re.compile(r'https://[^\s"\'<>\\]+', _upd_re.I)

    for candidate in pattern.findall(html):
        candidate = candidate.rstrip("),;")
        candidate = candidate.replace("&amp;", "&")

        if update_valid_download_url(candidate):
            return candidate

    raise RuntimeError(
        "Lien de téléchargement introuvable.\n\n"
        "Le lien doit commencer par HTTPS, contenir "
        "'download' et 'mediafire.com' dans le domaine, "
        "et finir par /TorProxyManager.7z.\n\n"
        "MediaFire a peut-être modifié sa page."
    )


def update_find_7zip():
    candidates = [
        shutil.which("7z"),
        shutil.which("7za"),
        r"C:\Program Files\7-Zip\7z.exe",
        r"C:\Program Files (x86)\7-Zip\7z.exe",
    ]

    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(candidate)

    raise RuntimeError(
        "7-Zip est introuvable sur cet ordinateur.\n"
        "Aucun outil ne sera téléchargé automatiquement."
    )


UPDATE_EXTRACTED_DIR = UPDATE_DIR / "TorProxyManager"
UPDATE_OPEN_FOLDER = True        # ouvre le dossier extrait automatiquement
UPDATE_DELETE_EXTRACTED = False  # supprimer le dossier extrait après la copie
# Fichiers de l'utilisateur jamais écrasés par la mise à jour.
UPDATE_KEEP_FILES = [
    "config.json",
    "downloads_queue.json",
    "valid_tor_ips.json",
    "valid_tor_ips.py",
]


def update_app_dir():
    """Dossier où le programme est lancé (celui à remplacer)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def update_relaunch_command(auto=False):
    args = list(sys.argv[1:])

    # Si Tor tournait, la nouvelle version le redémarre toute seule.
    if auto and "-auto" not in args:
        args.append("-auto")

    if getattr(sys, "frozen", False):
        return [sys.executable] + args
    return [sys.executable, str(Path(__file__).resolve())] + args


def _bat(value):
    return str(value).replace("%", "%%")


def update_write_helper(source, target, auto=False):
    """Crée le script qui copie le nouveau dossier après la fermeture."""
    import tempfile

    relaunch = " ".join(
        f'"{_bat(part)}"' for part in update_relaunch_command(auto)
    )
    keep = " ".join(UPDATE_KEEP_FILES)
    lines = [
        #"@echo off",
        #"chcp 65001 >nul",
        #f'set "PID={os.getpid()}"',
        #"set /a N=0",
        #":wait",
        #"""'tasklist /FI "PID eq %PID%" /NH 2>nul | find "%PID%" >nul',"""
        #"if errorlevel 1 goto copy",
        #"set /a N+=1",
        #"if %N% GEQ 30 taskkill /F /PID %PID% >nul 2>&1",
        #"if %N% GEQ 30 goto copy",
        #"ping -n 2 127.0.0.1 >nul",
        #"goto wait",
        #":copy",
        #"taskkill /F /IM tor.exe >nul 2>&1",
        #"ping -n 2 127.0.0.1 >nul",
        (
            f'robocopy "{_bat(source)}" "{_bat(target)}" /E /IS /IT '
            f"/R:10 /W:1 /NFL /NDL /NJH /NJS /NP /XF {keep} >nul"
        ),
        "if errorlevel 8 goto failed",
        (
            f'rmdir /s /q "{_bat(source)}" 2>nul'
            if UPDATE_DELETE_EXTRACTED
            else "rem dossier extrait conserve"
        ),
        f'del /q "{_bat(UPDATE_ARCHIVE)}" 2>nul',
        f"start \"\" {relaunch}",
        "goto end",
        ":failed",
        f'echo Copie de la mise a jour impossible > "{_bat(Path(target) / "update_error.log")}"',
        f"start \"\" {relaunch}",
        ":end",
        '(goto) 2>nul & del "%~f0"',
        "",
    ]
    bat = Path(tempfile.gettempdir()) / f"tpm_update_{os.getpid()}.bat"
    bat.write_text("\r\n".join(lines), encoding="utf-8")
    return bat


class UpdateWindow:
    def __init__(self, parent):
        self.parent = parent
        self.running = False
        self.opener = update_make_opener()
        self.root = tk.Toplevel(parent)

        root = self.root
        root.title("Tor Proxy Manager - Update")
        root.geometry("450x235")
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.close)

        ttk.Label(
            root,
            text="Tor Proxy Manager",
            font=("Segoe UI", 15, "bold"),
        ).pack(pady=15)

        self.status = ttk.Label(root, text="Prêt")
        self.status.pack()

        self.progress = ttk.Progressbar(
            root, length=380, maximum=100, mode="determinate"
        )
        self.progress.pack(pady=10)

        self.percent = ttk.Label(root, text="0 %")
        self.percent.pack()

        btns = ttk.Frame(root)
        btns.pack(pady=12)

        self.update_button = ttk.Button(
            btns, text="Update", command=self.start
        )
        self.update_button.pack(side="left", padx=8)

        self.open_button = ttk.Button(
            btns,
            text="Ouvrir",
            command=self.open_folder,
            state="disabled",
        )
        # Bouton « Ouvrir » retiré : le dossier s'ouvre tout seul.

    def ui(self, callback, *args, **kwargs):
        try:
            self.root.after(0, lambda: callback(*args, **kwargs))
        except Exception:
            pass

    def set_status(self, text):
        self.ui(self.status.config, text=text)

    def set_progress(self, value):
        def update():
            self.progress["value"] = value
            self.percent.config(text=f"{value:.1f} %")

        self.ui(update)

    def start(self):
        if self.running:
            return

        self.running = True
        self.update_button.config(state="disabled")
        self.open_button.config(state="disabled")
        self.progress["value"] = 0
        self.percent.config(text="0 %")

        threading.Thread(
            target=self.worker, name="UpdateWorker", daemon=True
        ).start()

    def worker(self):
        try:
            # Tor reste actif : la connexion actuelle sert au téléchargement.
            shutil.rmtree(UPDATE_EXTRACTED_DIR, ignore_errors=True)

            self.set_status("Recherche du lien actuel...")
            link = update_find_download_url(self.opener)

            self.set_status("Téléchargement...")
            request = urllib.request.Request(
                link, headers=update_get_headers(UPDATE_PAGE_URL)
            )

            with self.opener.open(request, timeout=60) as response:
                content_type = response.headers.get(
                    "Content-Type", ""
                ).lower()

                if "text/html" in content_type:
                    raise RuntimeError(
                        "Le serveur a renvoyé une page HTML "
                        "au lieu de l'archive."
                    )

                total = int(response.headers.get("Content-Length", 0))
                downloaded = 0

                with open(UPDATE_ARCHIVE, "wb") as file:
                    while True:
                        chunk = response.read(65536)

                        if not chunk:
                            break

                        file.write(chunk)
                        downloaded += len(chunk)

                        if total > 0:
                            self.set_progress(downloaded * 100 / total)

                        size = downloaded / 1048576

                        if total > 0:
                            text = (
                                f"Téléchargé : {size:.2f} Mo / "
                                f"{total / 1048576:.2f} Mo"
                            )
                        else:
                            text = f"Téléchargé : {size:.2f} Mo"

                        self.set_status(text)

            if (
                not UPDATE_ARCHIVE.exists()
                or UPDATE_ARCHIVE.stat().st_size == 0
            ):
                raise RuntimeError("L'archive téléchargée est vide.")

            self.set_status("Recherche de 7-Zip...")
            seven_zip = update_find_7zip()

            self.set_status("Extraction en cours...")

            subprocess.run(
                [
                    seven_zip,
                    "x",
                    str(UPDATE_ARCHIVE),
                    f"-o{UPDATE_DIR}",
                    "-y",
                ],
                check=True,
                capture_output=True,
                text=True,
            )

            self.set_progress(100)
            self.ui(self.install)

        except Exception as exc:
            self.ui(self.failure, str(exc))

    def install(self):
        """Ferme le programme, copie le dossier extrait puis relance."""
        try:
            source = UPDATE_EXTRACTED_DIR
            if not source.is_dir():
                raise RuntimeError(
                    "Le dossier 'TorProxyManager' est introuvable après "
                    f"l'extraction :\n{source}"
                )

            target = update_app_dir()
            helper = update_write_helper(
                source, target, getattr(self, "relaunch_auto", False)
            )

            if UPDATE_OPEN_FOLDER:
                self.open_folder(source)

            self.status.config(text="Installation et redémarrage...")
            flags = (
                getattr(subprocess, "CREATE_NO_WINDOW", 0)
                | getattr(subprocess, "DETACHED_PROCESS", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            )
            subprocess.Popen(
                ["cmd", "/c", str(helper)],
                creationflags=flags,
                close_fds=True,
                cwd=tempfile_dir(),
            )
            log(f"Mise à jour : copie de {source} vers {target} au redémarrage.")
        except Exception as exc:
            self.failure(str(exc))
            return

        self.root.after(300, self.quit_program)

    def quit_program(self):
        try:
            self.root.destroy()
        except Exception:
            pass
        try:
            self.parent.destroy()
        except Exception:
            pass

    def close(self):
        if self.running:
            return

        global _update_window
        _update_window = None

        try:
            self.root.destroy()
        except Exception:
            pass

        try:
            self.parent.deiconify()
            self.parent.lift()
        except Exception:
            pass

    def success(self):
        self.running = False
        self.status.config(text="Terminé !")
        self.update_button.config(state="normal")
        self.open_button.config(state="normal")

        messagebox.showinfo(
            "Update",
            f"Téléchargement et extraction terminés.\n\n"
            f"Dossier :\n{UPDATE_DIR}",
            parent=self.root,
        )

    def failure(self, error):
        self.running = False
        self.status.config(text="Erreur")
        self.update_button.config(state="normal")

        messagebox.showerror("Erreur", error, parent=self.root)

    def open_folder(self, path=None):
        target = str(path or UPDATE_DIR)

        try:
            if sys.platform == "win32":
                os.startfile(target)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", target])
            else:
                subprocess.Popen(["xdg-open", target])
        except Exception as exc:
            log(f"Ouverture du dossier impossible : {exc}")


_update_window = None


def tempfile_dir():
    import tempfile

    return tempfile.gettempdir()


def update_button():
    """Ferme la fenêtre principale, met à jour, copie puis relance."""
    global _update_window

    try:
        if _update_window is not None and _update_window.root.winfo_exists():
            _update_window.root.deiconify()
            _update_window.root.lift()
            _update_window.root.focus_force()
            return
    except Exception:
        pass

    if not messagebox.askyesno(
        "Update",
        "Tor reste actif pendant le téléchargement. La fenêtre sera "
        "fermée puis le programme relancé automatiquement avec la "
        "nouvelle fennêtre de la version (A Copier Coller).\n\n"
        "Continuer ?",
    ):
        return

    # Même sauvegarde que lors d'une fermeture normale.
    try:
        save_download_options()
        save_download_queue()
    except Exception as exc:
        log(f"Sauvegarde avant mise à jour : {exc}")

    tor_was_running = bool(running)

    root.withdraw()
    _update_window = UpdateWindow(root)
    _update_window.relaunch_auto = tor_was_running
    _update_window.start()


# ============================================================
# INTERFACE GRAPHIQUE
# ============================================================

root = tk.Tk()
root.title("Tor Proxy Manager")
root.geometry("900x980")
root.minsize(820, 820)

style = ttk.Style()
style.configure("Title.TLabel", font=("Segoe UI", 17, "bold"))
style.configure("Status.TLabel", font=("Segoe UI", 10, "bold"))

main = ttk.Frame(root, padding=12)
main.pack(fill="both", expand=True)

header = ttk.Frame(main)
header.pack(fill="x")
ttk.Label(
    header,
    text="Tor Proxy Manager",
    style="Title.TLabel",
).pack(anchor="w")

ttk.Label(
    header,
    text="Gestion temporaire de Tor pour Windows",
).pack(anchor="w", pady=(0, 8))

notebook = ttk.Notebook(main)
notebook.pack(fill="both", expand=True)
tor_tab = ttk.Frame(notebook, padding=10)
download_tab = ttk.Frame(notebook, padding=10)
logs_tab = ttk.Frame(notebook, padding=10)
notebook.add(tor_tab, text="Tor / Proxy")
notebook.add(download_tab, text="Téléchargements")
notebook.add(logs_tab, text="Logs")

status_var = tk.StringVar(value="Arrêté")
ttk.Label(
    tor_tab, textvariable=status_var, style="Status.TLabel"
).pack(anchor="w", pady=5)

buttons = ttk.Frame(tor_tab)
buttons.pack(fill="x", pady=8)

ttk.Button(
    buttons, text="Démarrer Tor", command=start_button
).pack(side="left", padx=3)

ttk.Button(
    buttons,
    text="Arrêter Tor",
    command=stop_button,
).pack(side="left", padx=3)

ttk.Button(
    buttons,
    text="Connexion normale",
    command=normal_connection_button,
).pack(side="left", padx=3)

ttk.Button(
    buttons, text="New IP", command=circuit_button
).pack(side="left", padx=3)

ttk.Button(
    buttons, text="Vérifier Tor", command=visit_tor_check
).pack(side="left", padx=3)

ttk.Button(
    buttons, text="Update", command=update_button
).pack(side="left", padx=3)

proxy_frame = ttk.LabelFrame(tor_tab, text="Proxy", padding=10)
proxy_frame.pack(fill="x", pady=8)

ttk.Label(
    proxy_frame,
    text=f"Tor SOCKS5 : {SOCKS_HOST}:{SOCKS_PORT}",
).pack(anchor="w")

ttk.Label(
    proxy_frame,
    text=f"Relais HTTP : {HTTP_HOST}:{HTTP_PORT}",
).pack(anchor="w")

ttk.Label(
    proxy_frame,
    text=(
        "Le proxy Windows est activé uniquement après "
        "confirmation de la sortie Tor."
    ),
    wraplength=650,
).pack(anchor="w", pady=4)

ip_var = tk.StringVar(value="IP de sortie Tor : non vérifiée")
tor_var = tk.StringVar(value="Statut Tor : inconnu")

ttk.Label(
    tor_tab,
    textvariable=ip_var,
    font=("Segoe UI", 11, "bold"),
).pack(anchor="w", pady=3)

ttk.Label(tor_tab, textvariable=tor_var).pack(anchor="w", pady=3)

auto_var = tk.BooleanVar(
    value=bool(config.get("auto", False))
)
auto_check_text = tk.StringVar(value="Proxy Tor 5s")
timer_var = tk.StringVar(value="Renouvellement désactivé")

ttk.Checkbutton(
    tor_tab,
    textvariable=auto_check_text,
    variable=auto_var,
    command=on_auto_checkbox_changed,
).pack(anchor="w", pady=8)

interval_frame = ttk.Frame(tor_tab)
interval_frame.pack(anchor="w", pady=(0, 5))
ttk.Label(interval_frame, text="Intervalle de renouvellement :").pack(side="left", padx=(0, 6))
renewal_interval_var = tk.StringVar(value=str(config.get("delay_seconds", 5)))
renewal_interval_combo = ttk.Combobox(interval_frame, width=7, textvariable=renewal_interval_var, values=(1, 2, 5, 10, 15, 30, 60), state="readonly")
renewal_interval_combo.pack(side="left")
def save_renewal_interval(_event=None):
    try:
        config["delay_seconds"] = max(1, int(renewal_interval_var.get()))
        save_config(config)
        log(f"Intervalle de renouvellement défini à {config['delay_seconds']} seconde(s).")
    except Exception as exc:
        log(f"Intervalle invalide : {exc}")
renewal_interval_combo.bind("<<ComboboxSelected>>", save_renewal_interval)

ttk.Label(
    tor_tab,
    textvariable=timer_var,
    font=("Segoe UI", 11, "bold"),
).pack(anchor="w", pady=4)

download_frame = ttk.LabelFrame(download_tab, text="Téléchargements parallèles et reprise", padding=8)
download_frame.pack(fill="x", pady=(2, 4))

ttk.Label(download_frame, text="URL du fichier (nom suggéré automatiquement) :").grid(row=0, column=0, sticky="w", padx=3, pady=2)
download_url_var = tk.StringVar()
download_url_entry = ttk.Entry(download_frame, textvariable=download_url_var)
download_url_entry.grid(row=0, column=1, columnspan=3, sticky="ew", padx=3, pady=2)
download_url_entry.bind("<FocusOut>", suggest_download_filename)
download_url_entry.bind("<Return>", suggest_download_filename)

ttk.Label(download_frame, text="Destination :").grid(row=1, column=0, sticky="w", padx=3, pady=2)
download_destination_var = tk.StringVar(value=str(Path(config.get("download_directory", str(BASE / "downloads"))) / "fichier_telecharge"))
ttk.Entry(download_frame, textvariable=download_destination_var).grid(row=1, column=1, columnspan=2, sticky="ew", padx=3, pady=2)
ttk.Button(download_frame, text="Parcourir…", command=browse_download_destination).grid(row=1, column=3, padx=3, pady=2)

ttk.Label(download_frame, text="Proxy Tor :").grid(row=2, column=0, sticky="w", padx=3, pady=2)
ttk.Label(
    download_frame,
    text=f"SOCKS Tor local {SOCKS_HOST}:{SOCKS_PORT}; sessions isolées. Jusqu'à 200 segments, mais le nombre réel d'IP distinctes dépend des sorties Tor disponibles.",
    wraplength=560,
).grid(row=2, column=1, columnspan=3, sticky="w", padx=3, pady=2)

ttk.Label(download_frame, text="Workers parallèles (1–200) :").grid(row=3, column=0, sticky="w", padx=3, pady=2)
download_segments_var = tk.StringVar(value=str(max(1, min(200, int(config.get("segments_per_download", 4))))))
download_segments_spin = ttk.Spinbox(
    download_frame, from_=1, to=200, increment=1, width=8,
    textvariable=download_segments_var, command=on_worker_spinbox_change,
)
download_segments_spin.grid(row=3, column=1, sticky="w", padx=3, pady=2)
download_segments_spin.bind("<FocusOut>", lambda _e: save_download_options())
download_segments_spin.bind("<Return>", lambda _e: save_download_options())
ttk.Label(download_frame, text="Tentatives / bloc :").grid(row=3, column=2, sticky="e", padx=3, pady=2)
download_retries_var = tk.StringVar(value=str(max(1, min(10, int(config.get("max_retries", 3))))))
download_retries_spin = ttk.Spinbox(
    download_frame, from_=1, to=10, increment=1, width=8,
    textvariable=download_retries_var, command=on_retry_spinbox_change,
)
download_retries_spin.grid(row=3, column=3, sticky="w", padx=3, pady=2)
download_retries_spin.bind("<FocusOut>", lambda _e: save_download_options())
download_retries_spin.bind("<Return>", lambda _e: save_download_options())

download_destination_var.trace_add("write", lambda *_: save_download_options())
download_start_button = ttk.Button(download_frame, text="Ajouter à la file", command=start_parallel_download)
download_start_button.grid(row=4, column=0, columnspan=4, sticky="ew", padx=3, pady=(5, 2))
download_progress_var = tk.DoubleVar(value=0)
ttk.Progressbar(download_frame, maximum=100, variable=download_progress_var).grid(row=5, column=0, columnspan=4, sticky="ew", padx=3, pady=3)
download_status_var = tk.StringVar(value="En attente")
ttk.Label(download_frame, textvariable=download_status_var, wraplength=740).grid(row=6, column=0, columnspan=4, sticky="w", padx=3, pady=2)
ttk.Label(download_frame, text="Progression de la reconstitution du fichier final :").grid(row=7, column=0, columnspan=4, sticky="w", padx=3, pady=(4, 0))
assembly_progress_var = tk.DoubleVar(value=0)
ttk.Progressbar(download_frame, maximum=100, variable=assembly_progress_var).grid(row=8, column=0, columnspan=4, sticky="ew", padx=3, pady=3)
assembly_status_var = tk.StringVar(value="Reconstitution : en attente")
ttk.Label(download_frame, textvariable=assembly_status_var, wraplength=740).grid(row=9, column=0, columnspan=4, sticky="w", padx=3, pady=2)
ttk.Label(download_frame, text="File d’attente (les téléchargements s’exécutent un par un) :").grid(row=10, column=0, columnspan=4, sticky="w", padx=3, pady=(6, 1))
download_queue_list = tk.Listbox(download_frame, height=3)
download_queue_list.grid(row=11, column=0, columnspan=4, sticky="ew", padx=3, pady=2)
ttk.Button(download_frame, text="Reprendre la file sauvegardée", command=resume_saved_downloads).grid(row=11, column=4, sticky="ew", padx=3, pady=2)
download_queue_list.configure(selectmode="extended", exportselection=False, height=5)
download_queue_list.bind("<Delete>", delete_selected_downloads)
download_queue_list.bind("<<ListboxSelect>>", remember_queue_selection)
queue_buttons = ttk.Frame(download_frame)
queue_buttons.grid(row=13, column=0, columnspan=5, sticky="w", padx=3, pady=2)
ttk.Button(queue_buttons, text="Démarrer la sélection", command=start_selected_downloads).pack(side="left", padx=3)
ttk.Button(queue_buttons, text="Arrêter", command=stop_active_download).pack(side="left", padx=3)
ttk.Button(queue_buttons, text="Supprimer de la file", command=delete_selected_downloads).pack(side="left", padx=3)
ttk.Label(download_frame, text="Taille divisée en segments selon le nombre choisi. Les fragments valides sont conservés si l'application ferme ou si le téléchargement échoue; le fichier final n'est remplacé qu'après une reconstitution vérifiée à 100 %.", wraplength=740).grid(row=12, column=0, columnspan=4, sticky="w", padx=3, pady=3)
download_frame.columnconfigure(1, weight=1)
download_frame.columnconfigure(2, weight=1)

# Envoi HTTP multipart générique : l'endpoint doit accepter les uploads et peut exiger une authentification.
upload_frame = ttk.LabelFrame(download_tab, text="Envoyer un fichier vers un endpoint HTTP", padding=8)
upload_frame.pack(fill="x", pady=(4, 6))
upload_url_var = tk.StringVar()
upload_file_var = tk.StringVar()
ttk.Label(upload_frame, text="URL de réception :").grid(row=0, column=0, sticky="w", padx=3, pady=2)
ttk.Entry(upload_frame, textvariable=upload_url_var).grid(row=0, column=1, columnspan=2, sticky="ew", padx=3, pady=2)
ttk.Label(upload_frame, text="Fichier :").grid(row=1, column=0, sticky="w", padx=3, pady=2)
ttk.Entry(upload_frame, textvariable=upload_file_var).grid(row=1, column=1, columnspan=2, sticky="ew", padx=3, pady=2)
def browse_upload_file():
    selected = filedialog.askopenfilename(title="Choisir un fichier à envoyer")
    if selected:
        upload_file_var.set(selected)
def start_upload():
    endpoint = upload_url_var.get().strip()
    filename = upload_file_var.get().strip()
    if not endpoint.startswith(("http://", "https://")):
        messagebox.showwarning("URL invalide", "Entre l'URL HTTP/HTTPS de l'endpoint qui reçoit le fichier.")
        return
    if not filename or not Path(filename).is_file():
        messagebox.showwarning("Fichier manquant", "Choisis un fichier existant à envoyer.")
        return
    def do_upload():
        try:
            log(f"Envoi HTTP multipart commencé : {filename} → {endpoint}")
            with open(filename, "rb") as handle:
                response = requests.post(endpoint, files={"file": (Path(filename).name, handle)}, timeout=(15, 300), proxies={"http": f"http://{HTTP_HOST}:{HTTP_PORT}", "https": f"http://{HTTP_HOST}:{HTTP_PORT}"})
                response.raise_for_status()
                status = f"Envoi terminé : HTTP {response.status_code}"
                log(status)
                ui_call(download_status_var.set, status)
        except Exception as exc:
            log(f"Échec de l'envoi : {type(exc).__name__}: {exc}")
            ui_call(download_status_var.set, f"Échec de l'envoi : {exc}")
    threading.Thread(target=do_upload, name="HttpUpload", daemon=True).start()
ttk.Button(upload_frame, text="Parcourir…", command=browse_upload_file).grid(row=1, column=3, padx=3, pady=2)
ttk.Button(upload_frame, text="Envoyer via Tor", command=start_upload).grid(row=2, column=0, columnspan=4, sticky="ew", padx=3, pady=3)
ttk.Label(upload_frame, text="Fonctionne pour les API/endpoints HTTP qui acceptent un formulaire multipart nommé 'file'; les sites avec connexion/CSRF ou champs spécifiques nécessitent une adaptation.", wraplength=740).grid(row=3, column=0, columnspan=4, sticky="w", padx=3, pady=2)
upload_frame.columnconfigure(1, weight=1)

ttk.Label(logs_tab, text="Journal d'activité").pack(anchor="w")

log_container = ttk.Frame(logs_tab)
log_container.pack(fill="both", expand=True, pady=5)
log_box = tk.Text(log_container, height=18, state="disabled", wrap="word")
log_scroll = ttk.Scrollbar(log_container, orient="vertical", command=log_box.yview)
log_box.configure(yscrollcommand=log_scroll.set)
log_box.pack(side="left", fill="both", expand=True)
log_scroll.pack(side="right", fill="y")
ttk.Button(logs_tab, text="Effacer le journal", command=clear_log).pack(anchor="e")

restore_saved_download_queue()
root.protocol("WM_DELETE_WINDOW", on_close)
root.after(150, ui_log_poll)

# Récupération au prochain lancement si une exécution précédente
# s'est terminée sans pouvoir restaurer les paramètres Windows.
if PROXY_BACKUP.exists():
    log(
        "ATTENTION : sauvegarde proxy d'une session précédente détectée. "
        "Utilise Arrêter Tor ou restaure les paramètres Windows "
        "si le proxy est resté activé."
    )


import argparse


def parse_args_safe():
    parser = argparse.ArgumentParser(
        description="Tor Proxy Manager"
    )
    parser.add_argument(
        "-auto",
        action="store_true",
        help="Démarrer Tor automatiquement",
    )
    parser.add_argument(
        "-delay5",
        action="store_true",
        help="Définir le délai automatique à 5 secondes",
    )

    parser.add_argument(
        "-visible",
        action="store_true",
        help="Afficher la fenêtre au démarrage",
    )
    parser.add_argument(
        "-invisible",
        action="store_true",
        help="Masquer la fenêtre au démarrage",
    )

    args, unknown = parser.parse_known_args()

    if unknown:
        log(f"Arguments ignorés : {unknown}")

    return args


def safe_startup():
    try:
        args = parse_args_safe()

        saved_auto = bool(config.get("auto", False))

        if args.auto:
            saved_auto = True

        if args.delay5:
            config["delay_seconds"] = 5

        # Les options de ligne de commande ont priorité et sont mémorisées.
        if args.visible:
            config["visible"] = True
            config["invisible"] = False
        elif args.invisible:
            config["visible"] = False
            config["invisible"] = True
        else:
            # Répare aussi une configuration absente ou contradictoire.
            saved_visible = bool(config.get("visible", True))
            saved_invisible = bool(config.get("invisible", not saved_visible))
            if saved_visible == saved_invisible:
                saved_visible, saved_invisible = True, False
            config["visible"] = saved_visible
            config["invisible"] = saved_invisible

        config["auto"] = saved_auto
        save_config(config)

        auto_var.set(saved_auto)

        log(f"Configuration chargée depuis : {CONFIG_FILE}")
        log(f"Mode automatique : {'activé' if saved_auto else 'désactivé'}")

        if config.get("invisible", False):
            root.withdraw()
            log("Mode invisible activé.")
        else:
            root.deiconify()
            root.update_idletasks()
            root.lift()
            log("Mode visible activé.")
            
        if saved_auto:
            log("Démarrage automatique de Tor demandé.")
            root.after(500, start_button)

        root.mainloop()

    except Exception as exc:
        log(f"Erreur fatale : {type(exc).__name__}: {exc}")
        log(traceback.format_exc())

        try:
            root.deiconify()
            messagebox.showerror(
                "Erreur de démarrage",
                f"Le programme n'a pas pu démarrer :\n\n{exc}"
            )
        except Exception:
            pass


if __name__ == "__main__":
    safe_startup()



