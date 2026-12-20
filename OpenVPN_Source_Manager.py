
import os
import sys
import re
import csv
import io
import json
import time
import queue
import shutil
import ctypes
import threading
import subprocess
import webbrowser
import urllib.request
import urllib.parse
import ipaddress
import platform
import tkinter as tk
import uuid

from pathlib import Path
from tkinter import ttk, filedialog, messagebox


# ============================================================
# VPN MANAGER - WINDOWS
# OpenVPN Connect / OpenVPN 3 Core + WireGuard for Windows
# ============================================================

APP_DIR = Path(__file__).resolve().parent
PROFILE_DIR = APP_DIR / "profiles"
RUNTIME_DIR = APP_DIR / "runtime"
LOG_DIR = APP_DIR / "logs"
DOWNLOAD_DIR = APP_DIR / "downloads"

SETTINGS_FILE = APP_DIR / "vpn_settings.json"
SERVERS_FILE = APP_DIR / "vpn_servers.json"
LOG_FILE = LOG_DIR / "vpn_manager.log"

# Pays toujours affichés dans la liste : code ISO -> (nom VPN Gate, nom français).
# Un pays à (0) n'a aucun serveur dans les données téléchargées.
COUNTRIES = {
    "CA": ("Canada", "Canada"), "US": ("United States", "États-Unis"),
    "MX": ("Mexico", "Mexique"), "BR": ("Brazil", "Brésil"),
    "AR": ("Argentina", "Argentine"), "CL": ("Chile", "Chili"),
    "PE": ("Peru", "Pérou"), "PY": ("Paraguay", "Paraguay"),
    "EC": ("Ecuador", "Équateur"), "CO": ("Colombia", "Colombie"),
    "VE": ("Venezuela", "Venezuela"), "UY": ("Uruguay", "Uruguay"),
    "FR": ("France", "France"), "GB": ("United Kingdom", "Royaume-Uni"),
    "DE": ("Germany", "Allemagne"), "ES": ("Spain", "Espagne"),
    "IT": ("Italy", "Italie"), "NL": ("Netherlands", "Pays-Bas"),
    "BE": ("Belgium", "Belgique"), "CH": ("Switzerland", "Suisse"),
    "SE": ("Sweden", "Suède"), "FI": ("Finland", "Finlande"),
    "PT": ("Portugal", "Portugal"), "PL": ("Poland", "Pologne"),
    "RO": ("Romania", "Roumanie"), "HR": ("Croatia", "Croatie"),
    "RS": ("Serbia", "Serbie"), "UA": ("Ukraine", "Ukraine"),
    "RU": ("Russian Federation", "Russie"), "LT": ("Lithuania", "Lituanie"),
    "LV": ("Latvia", "Lettonie"), "BG": ("Bulgaria", "Bulgarie"),
    "SK": ("Slovakia", "Slovaquie"), "CZ": ("Czech Republic", "Tchéquie"),
    "HU": ("Hungary", "Hongrie"), "GE": ("Georgia", "Géorgie"),
    "AM": ("Armenia", "Arménie"), "TR": ("Turkey", "Turquie"),
    "AT": ("Austria", "Autriche"), "DK": ("Denmark", "Danemark"),
    "NO": ("Norway", "Norvège"), "IE": ("Ireland", "Irlande"),
    "GR": ("Greece", "Grèce"), "EE": ("Estonia", "Estonie"),
    "SI": ("Slovenia", "Slovénie"), "LU": ("Luxembourg", "Luxembourg"),
    "BY": ("Belarus", "Biélorussie"), "MD": ("Moldova", "Moldavie"),
    "JP": ("Japan", "Japon"), "KR": ("Korea Republic of", "Corée du Sud"),
    "TH": ("Thailand", "Thaïlande"), "VN": ("Viet Nam", "Vietnam"),
    "IN": ("India", "Inde"), "ID": ("Indonesia", "Indonésie"),
    "CN": ("China", "Chine"), "TW": ("Taiwan", "Taïwan"),
    "HK": ("Hong Kong", "Hong Kong"), "SG": ("Singapore", "Singapour"),
    "PK": ("Pakistan", "Pakistan"), "IR": ("Iran", "Iran"),
    "AZ": ("Azerbaijan", "Azerbaïdjan"), "MY": ("Malaysia", "Malaisie"),
    "PH": ("Philippines", "Philippines"), "KZ": ("Kazakhstan", "Kazakhstan"),
    "IL": ("Israel", "Israël"), "AE": ("United Arab Emirates", "Émirats arabes unis"),
    "SA": ("Saudi Arabia", "Arabie saoudite"), "BD": ("Bangladesh", "Bangladesh"),
    "KH": ("Cambodia", "Cambodge"), "NP": ("Nepal", "Népal"),
    "AU": ("Australia", "Australie"), "NZ": ("New Zealand", "Nouvelle-Zélande"),
    "ZA": ("South Africa", "Afrique du Sud"), "EG": ("Egypt", "Égypte"),
    "MA": ("Morocco", "Maroc"), "NG": ("Nigeria", "Nigéria"),
    "KE": ("Kenya", "Kenya"),
}
_NAME_TO_CODE = {en.lower(): code for code, (en, fr) in COUNTRIES.items()}
_NAME_TO_CODE.update({fr.lower(): code for code, (en, fr) in COUNTRIES.items()})
_NAME_TO_CODE.update({"uk": "GB", "usa": "US", "emirates": "AE", "russia": "RU", "korea, republic of": "KR", "south korea": "KR",
                      "vietnam": "VN", "iran, islamic republic of": "IR",
                      "iran (islamic republic of)": "IR", "czechia": "CZ",
                      "united states of america": "US", "türkiye": "TR",
                      "taiwan, province of china": "TW"})


def country_key_of(item):
    """Clé stable d'un serveur : code ISO, sinon nom du pays."""
    code = str(item.get("country_code") or "").strip().upper()
    if code in COUNTRIES:
        return code
    name = str(item.get("country") or "").strip()
    found = _NAME_TO_CODE.get(name.lower())
    if found:
        return found
    return code or ("name:" + name)

# Source open source optionnelle : configs OpenVPN de fournisseurs (compte requis).
OSS_REPO = "haugene/vpn-configs-contrib"
OSS_BRANCH = "main"
OSS_MAX_PER_COUNTRY = 12
OSS_MAX_TOTAL = 200

VPN_GATE_API = "https://www.vpngate.net/api/iphone/"

VPN_GATE_USERNAME = "vpn"
VPN_GATE_PASSWORD = "vpn"

OPENVPN_WINGET_ID = "OpenVPNTechnologies.OpenVPNConnect"
WIREGUARD_WINGET_ID = "WireGuard.WireGuard"

def ensure_dirs():
    """Recrée les dossiers de travail s'ils ont été effacés (même en cours d'exécution)."""
    for folder in (PROFILE_DIR, RUNTIME_DIR, LOG_DIR, DOWNLOAD_DIR):
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass


ensure_dirs()


# ============================================================
# WINDOWS HELPERS
# ============================================================

def is_windows():
    return os.name == "nt"


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def restart_as_admin():
    try:
        params = subprocess.list2cmdline(sys.argv)
        result = ctypes.windll.shell32.ShellExecuteW(
            None,
            "runas",
            sys.executable,
            params,
            str(APP_DIR),
            1
        )
        return result > 32
    except Exception:
        return False


def run_command(args, timeout=120, check=False):
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=timeout,
        check=check,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
    )


def safe_name(value):
    value = re.sub(r'[<>:"/\\|?*]', "_", str(value))
    value = re.sub(r"\s+", "_", value.strip())
    return value[:90] or "VPN"


def find_winget():
    return shutil.which("winget.exe") or shutil.which("winget")


def find_openvpn_connector():
    candidates = [
        Path(os.environ.get("ProgramFiles", "C:/Program Files"))
        / "OpenVPN Connect" / "ovpnconnector.exe",

        Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)"))
        / "OpenVPN Connect" / "ovpnconnector.exe"
    ]

    for path in candidates:
        if path.exists():
            return path

    return None


def find_openvpn_app():
    candidates = [
        Path(os.environ.get("ProgramFiles", "C:/Program Files"))
        / "OpenVPN Connect" / "OpenVPNConnect.exe",

        Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)"))
        / "OpenVPN Connect" / "OpenVPNConnect.exe"
    ]

    for path in candidates:
        if path.exists():
            return path

    return None



def find_openvpn_community():
    """Trouve le binaire OpenVPN Community (openvpn.exe)."""
    found = shutil.which("openvpn.exe") or shutil.which("openvpn")
    if found:
        return Path(found)

    roots = [
        Path(os.environ.get("ProgramFiles", "C:/Program Files")),
        Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")),
    ]
    candidates = []
    for root in roots:
        candidates.extend([
            root / "OpenVPN" / "bin" / "openvpn.exe",
            root / "OpenVPN" / "openvpn.exe",
        ])
    for path in candidates:
        if path.is_file():
            return path
    return None



def openvpn_community_msi_url():
    """URL MSI officiel OpenVPN Community selon l'architecture Windows."""
    machine = (os.environ.get("PROCESSOR_ARCHITEW6432")
               or os.environ.get("PROCESSOR_ARCHITECTURE")
               or platform.machine()).lower()
    if "arm64" in machine or "aarch64" in machine:
        filename = "OpenVPN-2.7.8-I002-arm64.msi"
    elif machine in ("x86", "i386", "i686"):
        filename = "OpenVPN-2.7.8-I002-x86.msi"
    else:
        filename = "OpenVPN-2.7.8-I002-amd64.msi"
    return "https://build.openvpn.net/downloads/releases/" + filename


def download_file(url, destination, timeout=180):
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "VPNManager/2.0", "Accept": "*/*"}
    )
    temporary = destination.with_suffix(destination.suffix + ".part")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            with temporary.open("wb") as output:
                while True:
                    block = response.read(1024 * 256)
                    if not block:
                        break
                    output.write(block)
        if not temporary.exists() or temporary.stat().st_size < 100000:
            raise RuntimeError("Téléchargement incomplet ou fichier MSI invalide.")
        temporary.replace(destination)
        return destination
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except Exception:
            pass


def find_wireguard():
    candidates = [
        Path(os.environ.get("ProgramFiles", "C:/Program Files"))
        / "WireGuard" / "wireguard.exe",

        Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)"))
        / "WireGuard" / "wireguard.exe"
    ]

    for path in candidates:
        if path.exists():
            return path

    return None


# ============================================================
# MAIN APPLICATION
# ============================================================

class VPNManager:

    def __init__(self, root):
        self.root = root
        self.root.title("VPN Manager - OpenVPN Community / OpenVPN Connect / WireGuard")
        self.root.geometry("1050x790")
        self.root.minsize(850, 650)

        self.events = queue.Queue()

        self.settings = self.load_settings()

        self.servers = []
        self.filtered_servers = []

        self.installing = False
        self.downloading = False
        self.connecting = False
        self.connected = False

        self.active_engine = None
        self.active_profile = None
        self.active_wireguard_service = None
        self.openvpn_community_process = None
        self.ipv4_var = tk.StringVar(value="IPv4 : non testée")
        self.ipv6_var = tk.StringVar(value="IPv6 : non testée")
        self.pending_connect = None
        self.real_public_ip = None

        self.openvpn_connector = None
        self.openvpn_app = None
        self.wireguard_exe = None

        self.current_profile_runtime = None

        self.engine_var = tk.StringVar(
            value=self.settings.get("engine", "OpenVPN 3")
        )

        self.country_var = tk.StringVar(
            value=self.settings.get("country", "Tous les pays")
        )

        self.server_var = tk.StringVar()

        self.protocol_var = tk.StringVar(
            value=self.settings.get("protocol", "adaptive")
        )

        self.dns_var = tk.StringVar(
            value=self.settings.get("dns", "")
        )

        self.theme_var = tk.StringVar(
            value=self.settings.get("theme", "Sombre")
        )

        self.status_var = tk.StringVar(
            value="Vérification des composants..."
        )

        self.ip_var = tk.StringVar(
            value="IP public VPN : non vérifié"
        )
        self.real_ip_var = tk.StringVar(
            value="IP réelle (hors VPN) : inconnue"
        )

        self.gh_user_var = tk.StringVar(value=self.settings.get("gh_user", ""))
        self.gh_pass_var = tk.StringVar(value=self.settings.get("gh_pass", ""))
        self.gh_provider_var = tk.StringVar(value=self.settings.get("gh_provider", ""))
        self._auto_dl_tried = False
        self.pending_after_download = False

        self.openvpn_community_var = tk.BooleanVar(
            value=self.settings.get("openvpn_community", True)
        )

        self.dco_var = tk.BooleanVar(
            value=self.settings.get("dco", False)
        )

        self.seamless_var = tk.BooleanVar(
            value=self.settings.get("seamless", True)
        )

        self.block_ipv6_var = tk.BooleanVar(
            value=self.settings.get("block_ipv6", True)
        )

        self.auto_reconnect_var = tk.BooleanVar(
            value=self.settings.get("auto_reconnect", True)
        )

        self.auto_download_var = tk.BooleanVar(
            value=self.settings.get("auto_download", True)
        )

        self.startup_var = tk.BooleanVar(
            value=self.settings.get("start_with_windows", False)
        )

        self.build_ui()
        self.apply_theme()

        self.root.protocol("WM_DELETE_WINDOW", self.close_app)

        self.log("VPN Manager démarré.")
        self.log("Vérification des moteurs VPN.")

        self.root.after(100, self.startup)
        self.root.after(150, self.process_events)

    # ========================================================
    # SETTINGS
    # ========================================================

    def load_settings(self):
        ensure_dirs()
        try:
            if SETTINGS_FILE.exists():
                with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception:
            pass

        return {}

    def save_settings(self):
        ensure_dirs()
        self.settings = {
            "engine": self.engine_var.get(),
            "country": self.country_var.get(),
            "selected_server_ip": self.selected_server_identity().get("ip", ""),
            "selected_server_file": self.selected_server_identity().get("file", ""),
            "selected_server_country": self.selected_server_identity().get("country", ""),
            "protocol": self.protocol_var.get(),
            "dns": self.dns_var.get(),
            "theme": self.theme_var.get(),
            "openvpn_community": self.openvpn_community_var.get(),
            "openvpn_adapter": "TAP" if self.openvpn_community_var.get() else "DCO",
            "server_selection_mode": self.settings.get("server_selection_mode", "manual"),
            "dco": self.dco_var.get(),
            "seamless": self.seamless_var.get(),
            "block_ipv6": self.block_ipv6_var.get(),
            "auto_reconnect": self.auto_reconnect_var.get(),
            "auto_download": self.auto_download_var.get(),
            "start_with_windows": self.startup_var.get(),
            "gh_user": self.gh_user_var.get(),
            "gh_pass": self.gh_pass_var.get(),
            "gh_provider": self.gh_provider_var.get()
        }

        try:
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(
                    self.settings,
                    f,
                    indent=4,
                    ensure_ascii=False
                )

            self.log("Paramètres sauvegardés.")

        except Exception as error:
            self.log(f"Erreur sauvegarde : {error}")

    # ========================================================
    # LOGGING
    # ========================================================

    def log(self, message):
        ensure_dirs()
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        line = f"[{stamp}] {message}"

        try:
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass

        if hasattr(self, "log_text"):
            self.events.put(("log", line))

    # ========================================================
    # INTERFACE
    # ========================================================

    def build_ui(self):
        self.root.configure(bg="#171a21")

        style = ttk.Style()
        style.theme_use("clam")

        style.configure(
            "TFrame",
            background="#171a21"
        )

        style.configure(
            "TLabel",
            background="#171a21",
            foreground="#eeeeee",
            font=("Segoe UI", 10)
        )

        style.configure(
            "TLabelframe",
            background="#171a21",
            foreground="#55b8ff"
        )

        style.configure(
            "TLabelframe.Label",
            background="#171a21",
            foreground="#55b8ff"
        )

        style.configure(
            "TButton",
            padding=7,
            font=("Segoe UI", 9)
        )

        style.configure(
            "TCheckbutton",
            background="#171a21",
            foreground="#eeeeee"
        )

        style.configure(
            "TNotebook",
            background="#171a21"
        )

        style.configure(
            "TNotebook.Tab",
            padding=(12, 7)
        )

        main = ttk.Frame(self.root, padding=12)
        main.pack(fill="both", expand=True)

        header = ttk.Frame(main)
        header.pack(fill="x", pady=(0, 10))

        ttk.Label(
            header,
            text="VPN MANAGER",
            font=("Segoe UI", 21, "bold"),
            foreground="#55b8ff"
        ).pack(side="left")

        ttk.Label(
            header,
            text="OpenVPN 3  |  WireGuard",
            foreground="#aaaaaa"
        ).pack(side="right")

        self.notebook = ttk.Notebook(main)
        self.notebook.pack(fill="both", expand=True)

        self.tab_connection = ttk.Frame(self.notebook, padding=12)
        self.tab_profiles = ttk.Frame(self.notebook, padding=12)
        self.tab_settings = ttk.Frame(self.notebook, padding=12)
        self.tab_tools = ttk.Frame(self.notebook, padding=12)
        self.tab_logs = ttk.Frame(self.notebook, padding=12)

        self.notebook.add(
            self.tab_connection,
            text="Connexion"
        )

        self.notebook.add(
            self.tab_profiles,
            text="Profils"
        )

        self.notebook.add(
            self.tab_settings,
            text="Paramètres"
        )

        self.notebook.add(
            self.tab_tools,
            text="Outils"
        )

        self.notebook.add(
            self.tab_logs,
            text="Journal"
        )

        self.build_connection_tab()
        self.build_profiles_tab()
        self.build_settings_tab()
        self.build_tools_tab()
        self.build_logs_tab()

    # ========================================================
    # CONNECTION TAB
    # ========================================================

    def build_connection_tab(self):
        tab = self.tab_connection

        engine_box = ttk.LabelFrame(
            tab,
            text="Moteur VPN",
            padding=12
        )
        engine_box.pack(fill="x", pady=6)

        ttk.Label(
            engine_box,
            text="Protocole :"
        ).grid(row=0, column=0, sticky="w", padx=5)

        engine_combo = ttk.Combobox(
            engine_box,
            textvariable=self.engine_var,
            values=["OpenVPN 3", "WireGuard"],
            state="readonly",
            width=25
        )
        engine_combo.grid(
            row=0,
            column=1,
            sticky="w",
            padx=5
        )
        engine_combo.bind(
            "<<ComboboxSelected>>",
            lambda e: self.engine_changed()
        )

        country_box = ttk.LabelFrame(
            tab,
            text="Pays et serveurs",
            padding=12
        )
        country_box.pack(fill="x", pady=6)

        ttk.Label(
            country_box,
            text="Pays :"
        ).grid(row=0, column=0, sticky="w", padx=5)

        self.country_combo = ttk.Combobox(
            country_box,
            textvariable=self.country_var,
            state="readonly",
            width=35
        )
        self.country_combo.grid(
            row=0,
            column=1,
            sticky="ew",
            padx=5
        )
        self.country_combo.bind(
            "<<ComboboxSelected>>",
            lambda e: self.filter_servers()
        )

        ttk.Button(
            country_box,
            text="Actualiser",
            command=self.download_profiles
        ).grid(row=0, column=2, padx=5)

        ttk.Label(
            country_box,
            text="Serveur :"
        ).grid(row=1, column=0, sticky="w", padx=5, pady=8)

        self.server_combo = ttk.Combobox(
            country_box,
            textvariable=self.server_var,
            state="readonly"
        )
        self.server_combo.grid(
            row=1,
            column=1,
            sticky="ew",
            padx=5,
            pady=8
        )

        self.server_combo.bind(
            "<<ComboboxSelected>>",
            lambda e: self.server_changed()
        )

        server_actions = ttk.Frame(country_box)
        server_actions.grid(row=1, column=2, sticky="e", padx=5, pady=8)
        ttk.Button(
            server_actions,
            text="Plus rapide",
            command=self.select_fastest_server
        ).pack(side="left", padx=2)
        ttk.Button(
            server_actions,
            text="Aléatoire (top 10)",
            command=self.select_random_fast_server
        ).pack(side="left", padx=2)

        self.server_details = ttk.Label(
            country_box,
            text="Aucun serveur sélectionné",
            foreground="#55b8ff"
        )
        self.server_details.grid(
            row=2,
            column=0,
            columnspan=3,
            sticky="w",
            padx=5
        )

        country_box.columnconfigure(1, weight=1)

        status_box = ttk.LabelFrame(
            tab,
            text="État de la connexion",
            padding=15
        )
        status_box.pack(fill="x", pady=8)

        ttk.Label(
            status_box,
            textvariable=self.status_var,
            font=("Segoe UI", 14, "bold"),
            foreground="#55b8ff"
        ).pack(anchor="w", pady=4)

        ttk.Label(
            status_box,
            textvariable=self.ip_var
        ).pack(anchor="w", pady=4)

        ttk.Label(
            status_box,
            textvariable=self.real_ip_var
        ).pack(anchor="w", pady=4)

        ttk.Label(status_box, textvariable=self.ipv4_var).pack(anchor="w", pady=2)
        ttk.Label(status_box, textvariable=self.ipv6_var).pack(anchor="w", pady=2)

        buttons = ttk.Frame(status_box)
        buttons.pack(fill="x", pady=10)

        self.connect_button = ttk.Button(
            buttons,
            text="CONNECTER",
            command=self.connect
        )
        self.connect_button.pack(side="left", padx=5)

        self.disconnect_button = ttk.Button(
            buttons,
            text="DÉCONNECTER",
            command=self.disconnect
        )
        self.disconnect_button.pack(side="left", padx=5)

        ttk.Button(
            buttons,
            text="Tester mon IP",
            command=self.check_ip
        ).pack(side="left", padx=5)

        ttk.Button(
            buttons,
            text="Changer IP",
            command=self.change_ip
        ).pack(side="left", padx=5)

        ttk.Button(
            buttons,
            text="Kill OpenVPN",
            command=self.kill_all_clicked
        ).pack(side="left", padx=5)

        ttk.Button(
            buttons,
            text="ipleak.net",
            command=lambda: webbrowser.open("https://ipleak.net/")
        ).pack(side="left", padx=5)

        info = ttk.Label(
            tab,
            text=(
                "VPN Gate fournit des profils OpenVPN publics. "
                "WireGuard nécessite un fichier .conf provenant "
                "d'un fournisseur ou de ton propre serveur."
            ),
            wraplength=850,
            foreground="#bbbbbb"
        )
        info.pack(anchor="w", pady=12)

    # ========================================================
    # PROFILE TAB
    # ========================================================

    def build_profiles_tab(self):
        tab = self.tab_profiles

        ttk.Label(
            tab,
            text="Dossier des profils :"
        ).pack(anchor="w")

        ttk.Label(
            tab,
            text=str(PROFILE_DIR),
            foreground="#55b8ff",
            wraplength=850
        ).pack(anchor="w", pady=5)

        buttons = ttk.Frame(tab)
        buttons.pack(fill="x", pady=10)

        ttk.Button(
            buttons,
            text="Importer un profil .ovpn",
            command=lambda: self.import_profile(".ovpn")
        ).pack(side="left", padx=4)

        ttk.Button(
            buttons,
            text="Importer un profil WireGuard .conf",
            command=lambda: self.import_profile(".conf")
        ).pack(side="left", padx=4)

        ttk.Button(
            buttons,
            text="Ouvrir le dossier",
            command=lambda: self.open_folder(PROFILE_DIR)
        ).pack(side="left", padx=4)

        ttk.Button(
            buttons,
            text="Recharger la liste",
            command=self.load_all_profiles
        ).pack(side="left", padx=4)

        ttk.Button(
            buttons,
            text="Réinstaller tous les profils",
            command=self.reinstall_profiles
        ).pack(side="left", padx=4)

        self.profile_list = tk.Listbox(
            tab,
            bg="#101319",
            fg="#eeeeee",
            selectbackground="#286da8",
            font=("Consolas", 10),
            height=20
        )
        self.profile_list.pack(
            fill="both",
            expand=True,
            pady=8
        )

        ttk.Button(
            tab,
            text="Supprimer le profil sélectionné",
            command=self.delete_profile
        ).pack(anchor="w", pady=5)

    # ========================================================
    # SETTINGS TAB
    # ========================================================

    def build_settings_tab(self):
        tab = self.tab_settings

        engine_box = ttk.LabelFrame(
            tab,
            text="Options OpenVPN",
            padding=12
        )
        engine_box.pack(fill="x", pady=6)

        ttk.Checkbutton(
            engine_box,
            text="OpenVPN Community (GPL-2.0) — décocher pour OpenVPN Connect",
            variable=self.openvpn_community_var,
            command=self.openvpn_engine_changed
        ).grid(row=0, column=0, columnspan=3, sticky="w", padx=5, pady=(0, 8))

        ttk.Label(
            engine_box,
            text="Transport :"
        ).grid(row=1, column=0, sticky="w", padx=5)

        ttk.Combobox(
            engine_box,
            textvariable=self.protocol_var,
            values=["adaptive", "udp", "tcp"],
            state="readonly",
            width=20
        ).grid(row=1, column=1, sticky="w", padx=5)

        ttk.Checkbutton(
            engine_box,
            text="Activer DCO (si pris en charge par le serveur)",
            variable=self.dco_var
        ).grid(
            row=2,
            column=0,
            columnspan=2,
            sticky="w",
            pady=5
        )

        ttk.Checkbutton(
            engine_box,
            text="Activer Seamless Tunnel",
            variable=self.seamless_var
        ).grid(
            row=3,
            column=0,
            columnspan=2,
            sticky="w",
            pady=5
        )

        ttk.Checkbutton(
            engine_box,
            text="Bloquer IPv6 avec OpenVPN Connect",
            variable=self.block_ipv6_var
        ).grid(
            row=4,
            column=0,
            columnspan=2,
            sticky="w",
            pady=5
        )

        dns_box = ttk.LabelFrame(
            tab,
            text="DNS personnalisé",
            padding=12
        )
        dns_box.pack(fill="x", pady=6)

        ttk.Label(
            dns_box,
            text="Adresse DNS (vide = DNS du profil) :"
        ).pack(anchor="w")

        ttk.Entry(
            dns_box,
            textvariable=self.dns_var
        ).pack(fill="x", pady=5)

        gh_box = ttk.LabelFrame(
            tab,
            text="Source open source (vpn-configs-contrib) : fournisseur + ton compte",
            padding=12
        )
        gh_box.pack(fill="x", pady=6)
        ttk.Label(gh_box, text="Dossier fournisseur (ex. protonvpn, vide = désactivé) :").grid(row=0, column=0, sticky="w", padx=5)
        ttk.Entry(gh_box, textvariable=self.gh_provider_var, width=30).grid(row=0, column=1, sticky="w", padx=5)
        ttk.Label(gh_box, text="Utilisateur OpenVPN :").grid(row=1, column=0, sticky="w", padx=5, pady=4)
        ttk.Entry(gh_box, textvariable=self.gh_user_var, width=30).grid(row=1, column=1, sticky="w", padx=5, pady=4)
        ttk.Label(gh_box, text="Mot de passe OpenVPN :").grid(row=2, column=0, sticky="w", padx=5)
        ttk.Entry(gh_box, textvariable=self.gh_pass_var, width=30, show="*").grid(row=2, column=1, sticky="w", padx=5)

        behavior_box = ttk.LabelFrame(
            tab,
            text="Comportement",
            padding=12
        )
        behavior_box.pack(fill="x", pady=6)

        ttk.Checkbutton(
            behavior_box,
            text="Réessayer automatiquement (selon le moteur)",
            variable=self.auto_reconnect_var
        ).pack(anchor="w", pady=4)

        ttk.Checkbutton(
            behavior_box,
            text="Télécharger les profils au démarrage si le dossier est vide",
            variable=self.auto_download_var
        ).pack(anchor="w", pady=4)

        ttk.Checkbutton(
            behavior_box,
            text="Démarrer le gestionnaire avec Windows",
            variable=self.startup_var
        ).pack(anchor="w", pady=4)

        theme_box = ttk.LabelFrame(
            tab,
            text="Apparence",
            padding=12
        )
        theme_box.pack(fill="x", pady=6)

        ttk.Label(
            theme_box,
            text="Thème :"
        ).pack(side="left", padx=5)

        ttk.Combobox(
            theme_box,
            textvariable=self.theme_var,
            values=["Sombre", "Clair"],
            state="readonly",
            width=15
        ).pack(side="left", padx=5)

        buttons = ttk.Frame(tab)
        buttons.pack(fill="x", pady=12)

        ttk.Button(
            buttons,
            text="Sauvegarder les paramètres",
            command=self.save_all_settings
        ).pack(side="left", padx=4)

        ttk.Button(
            buttons,
            text="Appliquer le thème",
            command=self.apply_theme
        ).pack(side="left", padx=4)

        ttk.Label(
            tab,
            text=(
                "Attention : le réglage IPv6 concerne OpenVPN Connect. "
                "Il ne constitue pas un Kill Switch Windows universel. "
                "Le DNS personnalisé est appliqué au profil utilisé."
            ),
            foreground="#e5b85c",
            wraplength=850
        ).pack(anchor="w", pady=8)

    # ========================================================
    # TOOLS TAB
    # ========================================================

    def build_tools_tab(self):
        tab = self.tab_tools

        ttk.Label(
            tab,
            text="Composants natifs",
            font=("Segoe UI", 14, "bold"),
            foreground="#55b8ff"
        ).pack(anchor="w", pady=8)

        self.component_status = tk.Text(
            tab,
            height=12,
            bg="#101319",
            fg="#eeeeee",
            font=("Consolas", 10),
            wrap="word"
        )
        self.component_status.pack(fill="x", pady=8)

        buttons = ttk.Frame(tab)
        buttons.pack(fill="x", pady=8)

        ttk.Button(
            buttons,
            text="Vérifier les composants",
            command=self.check_components
        ).pack(side="left", padx=4)

        ttk.Button(
            buttons,
            text="Ouvrir les journaux",
            command=lambda: self.open_folder(LOG_DIR)
        ).pack(side="left", padx=4)

        ttk.Label(
            tab,
            text=(
                "L'installation des composants nécessite une connexion "
                "Internet, winget et des droits administrateur. "
                "Les installations proviennent des paquets officiels."
            ),
            wraplength=850,
            foreground="#bbbbbb"
        ).pack(anchor="w", pady=12)

    # ========================================================
    # LOG TAB
    # ========================================================

    def build_logs_tab(self):
        tab = self.tab_logs

        self.log_text = tk.Text(
            tab,
            bg="#101319",
            fg="#dce7ef",
            insertbackground="white",
            font=("Consolas", 9),
            wrap="word"
        )
        self.log_text.pack(
            side="left",
            fill="both",
            expand=True
        )

        scrollbar = ttk.Scrollbar(
            tab,
            command=self.log_text.yview
        )
        scrollbar.pack(side="right", fill="y")

        self.log_text.configure(
            yscrollcommand=scrollbar.set
        )

        if LOG_FILE.exists():
            try:
                content = LOG_FILE.read_text(
                    encoding="utf-8",
                    errors="replace"
                )
                self.log_text.insert("end", content[-30000:])
                self.log_text.see("end")
            except Exception:
                pass

    # ========================================================
    # THEME
    # ========================================================

    def apply_theme(self):
        light = self.theme_var.get() == "Clair"

        bg = "#eeeeee" if light else "#171a21"
        fg = "#222222" if light else "#eeeeee"
        text_bg = "#ffffff" if light else "#101319"

        self.root.configure(bg=bg)

        style = ttk.Style()
        style.configure("TFrame", background=bg)
        style.configure("TLabel", background=bg, foreground=fg)
        style.configure(
            "TLabelframe",
            background=bg,
            foreground=fg
        )
        style.configure(
            "TLabelframe.Label",
            background=bg,
            foreground=fg
        )
        style.configure(
            "TCheckbutton",
            background=bg,
            foreground=fg
        )

        for widget_name in ("log_text", "component_status"):
            widget = getattr(self, widget_name, None)
            if widget:
                widget.configure(
                    bg=text_bg,
                    fg=fg
                )

        if hasattr(self, "profile_list"):
            self.profile_list.configure(
                bg=text_bg,
                fg=fg
            )

    # ========================================================
    # STARTUP
    # ========================================================

    def startup(self):
        ensure_dirs()
        self.check_components()
        self.ensure_selected_engine_installed(startup=True)

        if self.auto_download_var.get():
            profiles = list(PROFILE_DIR.glob("*.ovpn"))

            if not profiles:
                self.log("Aucun profil OpenVPN trouvé.")
                self.log("Téléchargement initial (VPN Gate + source open source).")
                self._auto_dl_tried = True
                self.download_profiles()
            else:
                self.log(
                    f"{len(profiles)} profil(s) OpenVPN déjà présent(s)."
                )
                self.load_server_index()

        self.load_all_profiles()

        if not self.installing and not self.downloading:
            self.status_var.set("Prêt")

    # ========================================================
    # COMPONENT INSTALLATION
    # ========================================================

    def install_components(self, auto=False):
        if self.installing:
            return

        if not is_admin():
            if not auto:
                messagebox.showwarning(
                    "Administrateur requis",
                    "Relance le gestionnaire en administrateur."
                )
            else:
                self.log("Installation automatique impossible : droits administrateur manquants.")
            return

        self.installing = True
        self.status_var.set("Installation automatique du moteur sélectionné...")
        use_community = bool(self.openvpn_community_var.get())
        install_wireguard = self.engine_var.get() == "WireGuard"

        threading.Thread(
            target=self.install_worker,
            args=(use_community, install_wireguard),
            daemon=True
        ).start()

    def ensure_selected_engine_installed(self, startup=False):
        """Installe silencieusement le moteur actuellement choisi s'il manque."""
        if self.installing:
            return
        engine = self.engine_var.get()
        if engine == "WireGuard":
            missing = not find_wireguard()
        elif self.openvpn_community_var.get():
            missing = not find_openvpn_community()
        else:
            missing = not find_openvpn_app()

        if missing:
            self.log("Moteur sélectionné absent : installation automatique...")
            self.install_components(auto=True)
        elif startup:
            selected = "WireGuard" if engine == "WireGuard" else (
                "OpenVPN Community" if self.openvpn_community_var.get() else "OpenVPN Connect"
            )
            self.log(f"Moteur sélectionné déjà installé : {selected}.")

    def openvpn_engine_changed(self):
        self.save_settings()
        selected = "OpenVPN Community / TAP" if self.openvpn_community_var.get() else "OpenVPN Connect / DCO"
        self.log(f"Moteur OpenVPN choisi : {selected}.")
        if self.engine_var.get() == "OpenVPN 3":
            self.ensure_selected_engine_installed()
        self.filter_servers()

    def install_worker(self, use_community=True, install_wireguard=False):
        ensure_dirs()
        try:
            if install_wireguard:
                self.events.put(("log", "Vérification / installation WireGuard..."))
                if not find_wireguard():
                    winget = find_winget()
                    if not winget:
                        raise RuntimeError("winget est introuvable pour installer WireGuard.")
                    result = run_command(
                        [winget, "install", "--id", WIREGUARD_WINGET_ID, "--exact", "--silent",
                         "--accept-package-agreements", "--accept-source-agreements"],
                        timeout=1200
                    )
                    if result.returncode not in (0, 3010):
                        raise RuntimeError("Installation WireGuard échouée : " + (result.stderr or result.stdout))
                    if not find_wireguard():
                        raise RuntimeError("WireGuard n'a pas été détecté après l'installation.")
            elif use_community:
                community = find_openvpn_community()
                if community:
                    self.events.put(("log", f"OpenVPN Community déjà installé : {community}"))
                else:
                    url = openvpn_community_msi_url()
                    msi_name = url.rsplit("/", 1)[-1]
                    msi_path = DOWNLOAD_DIR / msi_name
                    self.events.put(("log", "Téléchargement du MSI officiel OpenVPN Community..."))
                    if not msi_path.exists() or msi_path.stat().st_size < 100000:
                        download_file(url, msi_path)
                    self.events.put(("log", f"Installation OpenVPN Community depuis {msi_path}"))
                    result = run_command(
                        ["msiexec.exe", "/i", str(msi_path), "/qn", "/norestart"],
                        timeout=1200
                    )
                    if result.returncode not in (0, 3010, 1641):
                        raise RuntimeError("Installation MSI OpenVPN Community échouée : " +
                                           (result.stderr or result.stdout or f"code {result.returncode}"))
                    community = None
                    for _ in range(30):
                        community = find_openvpn_community()
                        if community:
                            break
                        time.sleep(2)
                    if not community:
                        raise RuntimeError("Le MSI s'est terminé, mais openvpn.exe reste introuvable.")
                    self.events.put(("log", f"OpenVPN Community installé : {community}"))
            else:
                self.events.put(("log", "Vérification / installation OpenVPN Connect..."))
                if not find_openvpn_connector():
                    winget = find_winget()
                    if not winget:
                        raise RuntimeError("winget est introuvable. Installe App Installer depuis Microsoft Store.")
                    result = run_command(
                        [winget, "install", "--id", OPENVPN_WINGET_ID, "--exact", "--silent",
                         "--accept-package-agreements", "--accept-source-agreements"],
                        timeout=1200
                    )
                    if result.returncode not in (0, 3010):
                        raise RuntimeError("Installation OpenVPN Connect échouée : " + (result.stderr or result.stdout))
                    if not find_openvpn_connector():
                        raise RuntimeError("OpenVPN Connect a été lancé en installation, mais son service est introuvable.")

            self.events.put(("install_done", "Installation automatique terminée."))
        except Exception as error:
            self.events.put(("install_error", str(error)))

    def check_components(self):
        self.openvpn_connector = find_openvpn_connector()
        self.openvpn_app = find_openvpn_app()
        self.openvpn_community = find_openvpn_community()
        self.wireguard_exe = find_wireguard()

        lines = [
            "ÉTAT DES COMPOSANTS",
            "===================",
            "",
            "OpenVPN Community (GPL-2.0) :",
            str(self.openvpn_community or "Non installé"),
            "",
            "OpenVPN Connect / OpenVPN 3 Core :",
            str(self.openvpn_app or "Non installé"),
            "",
            "OpenVPN Connector Service :",
            str(self.openvpn_connector or "Non installé"),
            "",
            "WireGuard for Windows :",
            str(self.wireguard_exe or "Non installé"),
            "",
            "winget :",
            str(find_winget() or "Non disponible"),
            "",
            "Droits administrateur :",
            "Oui" if is_admin() else "Non"
        ]

        if hasattr(self, "component_status"):
            self.component_status.delete("1.0", "end")
            self.component_status.insert("end", "\n".join(lines))

        self.log("Vérification des composants terminée.")

    # ========================================================
    # VPN GATE
    # ========================================================

    def download_profiles(self):
        ensure_dirs()
        if self.downloading:
            return

        self.downloading = True
        self.status_var.set("Téléchargement VPN Gate...")

        threading.Thread(
            target=self.download_worker,
            daemon=True
        ).start()

    def download_worker(self):
        ensure_dirs()
        try:
            # L'API VPN Gate ne renvoie qu'une partie de ses serveurs par requête :
            # on la rappelle plusieurs fois (https + http) et on fusionne par IP.
            urls = [VPN_GATE_API, VPN_GATE_API.replace("https://", "http://")] * 3
            rows = []
            seen_ips = set()
            last_error = None
            for n, url in enumerate(urls):
                try:
                    request = urllib.request.Request(
                        url,
                        headers={"User-Agent": "VPNManager/1.0", "Accept": "text/csv,*/*"}
                    )
                    with urllib.request.urlopen(request, timeout=60) as response:
                        content = response.read().decode("utf-8-sig", errors="replace")
                    lines = content.splitlines()
                    header_index = next(
                        (i for i, line in enumerate(lines) if line.startswith("#HostName")),
                        None
                    )
                    if header_index is None:
                        continue
                    csv_data = lines[header_index].lstrip("#") + "\n" + "\n".join(lines[header_index + 1:])
                    added = 0
                    for row in csv.DictReader(io.StringIO(csv_data)):
                        ip = (row.get("IP") or "").strip()
                        if ip and ip not in seen_ips:
                            seen_ips.add(ip)
                            rows.append(row)
                            added += 1
                    self.events.put(("log", f"VPN Gate requête {n + 1}/{len(urls)} : {added} nouveaux serveurs ({len(rows)} au total)"))
                except Exception as request_error:
                    last_error = request_error
                time.sleep(2)

            if not rows:
                self.events.put(("log", "VPN Gate indisponible" + (f" ({last_error})" if last_error else "") + " : utilisation des autres sources."))

            reader = rows

            metadata = []
            saved = 0

            for row in reader:
                try:
                    host = (row.get("HostName") or "").strip()
                    ip = (row.get("IP") or "").strip()
                    country = (
                        row.get("CountryLong") or "Inconnu"
                    ).strip()

                    encoded = (
                        row.get("OpenVPN_ConfigData_Base64") or ""
                    ).strip()

                    if not host or not ip or not encoded:
                        continue

                    import base64

                    config = base64.b64decode(
                        encoded,
                        validate=True
                    ).decode("utf-8", errors="replace")

                    if "client" not in config or "remote " not in config:
                        continue

                    filename = (
                        safe_name(country)
                        + "_"
                        + safe_name(ip)
                        + "_"
                        + safe_name(host)
                        + ".ovpn"
                    )

                    filepath = PROFILE_DIR / filename

                    # Remplace aussi un profil déjà présent : VPN Gate peut
                    # modifier le port, le protocole ou les certificats d'un serveur.
                    filepath.write_text(
                        config.replace("\r\n", "\n").replace("\r", "\n"),
                        encoding="utf-8",
                        newline="\n"
                    )

                    if filepath.stat().st_size < 100:
                        continue

                    metadata.append({
                        "file": filename,
                        "country": country,
                        "country_code": row.get("CountryShort", ""),
                        "hostname": host,
                        "ip": ip,
                        "score": row.get("Score", ""),
                        "ping": row.get("Ping", ""),
                        "speed": row.get("Speed", ""),
                        "sessions": row.get("NumVpnSessions", "")
                    })

                    saved += 1

                except Exception:
                    continue

            try:
                oss_items = self.fetch_oss_profiles()
                metadata.extend(oss_items)
                saved += len(oss_items)
            except Exception as oss_error:
                self.events.put(("log", f"Source open source indisponible : {oss_error}"))

            if not metadata:
                raise RuntimeError(
                    "Aucun profil OpenVPN valide n'a été reçu."
                )

            # Fusionne avec l'ancien index : VPN Gate ne liste que les serveurs
            # en ligne à l'instant T, donc des pays disparaissaient à chaque
            # actualisation alors que leurs profils étaient encore sur le disque.
            try:
                with open(SERVERS_FILE, "r", encoding="utf-8") as old_file:
                    previous = json.load(old_file)
            except Exception:
                previous = []
            fresh_files = {m["file"] for m in metadata}
            fresh_ips = {m["ip"] for m in metadata}
            for item in previous:
                if (item.get("file") not in fresh_files
                        and item.get("ip") not in fresh_ips
                        and (PROFILE_DIR / item.get("file", "")).exists()):
                    metadata.append(item)

            with open(
                SERVERS_FILE,
                "w",
                encoding="utf-8"
            ) as f:
                json.dump(
                    metadata,
                    f,
                    indent=2,
                    ensure_ascii=False
                )

            self.events.put(("download_done", saved))

        except Exception as error:
            self.events.put(("download_error", str(error)))

    def credentials_for(self, source):
        """Identifiants à utiliser pour un profil (VPN Gate par défaut)."""
        if "_OSS_" in Path(source).name and self.gh_user_var.get().strip():
            return self.gh_user_var.get().strip(), self.gh_pass_var.get()
        return VPN_GATE_USERNAME, VPN_GATE_PASSWORD

    def fetch_oss_profiles(self):
        """Profils OpenVPN du dépôt open source vpn-configs-contrib pour UN fournisseur
        choisi par l'utilisateur (il faut un compte chez ce fournisseur)."""
        from concurrent.futures import ThreadPoolExecutor
        provider = self.gh_provider_var.get().strip().strip("/")
        if not provider:
            return []
        ensure_dirs()
        api = f"https://api.github.com/repos/{OSS_REPO}/git/trees/{OSS_BRANCH}?recursive=1"
        request = urllib.request.Request(
            api,
            headers={"User-Agent": "VPNManager/2.0", "Accept": "application/vnd.github+json"}
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            tree = json.loads(response.read().decode("utf-8"))

        prefix = f"openvpn/{provider}/".lower()
        per_country = {}
        for entry in tree.get("tree", []):
            path = entry.get("path", "")
            if (entry.get("type") != "blob" or not path.lower().endswith(".ovpn")
                    or not path.lower().startswith(prefix) or entry.get("size", 0) > 200000):
                continue
            name = path.split("/")[-1]
            m = re.match(r"^([A-Za-z]{2})[-_.]", name)
            code = m.group(1).upper() if m else "??"
            per_country.setdefault(code, []).append(path)

        selected = []
        for code, paths in sorted(per_country.items()):
            selected.extend((code, p) for p in sorted(paths)[:OSS_MAX_PER_COUNTRY])
        selected = selected[:OSS_MAX_TOTAL]
        self.events.put(("log", f"{OSS_REPO}/{provider} : {len(selected)} profils dans {len(per_country)} pays."))

        def grab(item):
            code, path = item
            try:
                stem = path.split("/")[-1].rsplit(".", 1)[0]
                filename = safe_name(f"{code}_OSS_{provider}_{stem}") + ".ovpn"
                filepath = PROFILE_DIR / filename
                if not filepath.exists() or filepath.stat().st_size < 100:
                    url = (f"https://raw.githubusercontent.com/{OSS_REPO}/{OSS_BRANCH}/"
                           + urllib.parse.quote(path))
                    req = urllib.request.Request(url, headers={"User-Agent": "VPNManager/2.0"})
                    with urllib.request.urlopen(req, timeout=20) as resp:
                        text = resp.read(300000).decode("utf-8", errors="replace")
                    text = text.replace("\r\n", "\n").replace("\r", "\n")
                    if not re.search(r"(?im)^\s*remote\s+\S+", text):
                        return None
                    filepath.write_text(text, encoding="utf-8", newline="\n")
                text = filepath.read_text(encoding="utf-8", errors="replace")
                match = re.search(r"(?im)^\s*remote\s+(\S+)", text)
                if not match:
                    return None
                country = COUNTRIES[code][0] if code in COUNTRIES else "Inconnu"
                return {
                    "file": filename,
                    "country": country,
                    "country_code": code if code in COUNTRIES else "",
                    "hostname": stem,
                    "ip": match.group(1),
                    "score": "", "ping": "", "speed": "", "sessions": "",
                    "source": "oss"
                }
            except Exception:
                return None

        with ThreadPoolExecutor(max_workers=8) as pool:
            return [r for r in pool.map(grab, selected) if r]

    def reinstall_profiles(self):
        if self.downloading:
            return

        # Vérifier AVANT toute suppression.
        if self.connected or self.connecting:
            messagebox.showwarning(
                "VPN actif",
                "Déconnecte le VPN avant de réinstaller les profils."
            )
            return

        if not messagebox.askyesno(
            "Réinstaller les profils",
            "Supprimer tous les profils téléchargés et les re-télécharger "
            "(VPN Gate + source open source) ?\n"
            "Tes profils importés à la main seront aussi supprimés."
        ):
            return

        ensure_dirs()

        try:
            # Supprimer les profils OpenVPN.
            for path in PROFILE_DIR.glob("*.ovpn"):
                path.unlink(missing_ok=True)

            # Supprimer les profils WireGuard.
            for path in PROFILE_DIR.glob("*.conf"):
                path.unlink(missing_ok=True)

            # Nettoyer les fichiers temporaires.
            for path in RUNTIME_DIR.iterdir():
                if path.is_file():
                    path.unlink(missing_ok=True)

            # Supprimer l'ancien index.
            SERVERS_FILE.unlink(missing_ok=True)

            self.servers = []
            self.filtered_servers = []

            self.refresh_countries()
            self.load_all_profiles()

            self.log("Profils supprimés : réinstallation complète.")

            self.download_profiles()

        except Exception as error:
            messagebox.showerror(
                "Réinstallation",
                str(error)
            )

    # ========================================================
    # SERVER INDEX / COUNTRIES
    # ========================================================

    def load_server_index(self):
        ensure_dirs()
        items = []
        try:
            with open(SERVERS_FILE, "r", encoding="utf-8") as f:
                items = json.load(f)
        except FileNotFoundError:
            self.log("Index des serveurs absent : reconstruction depuis les profils.")
        except Exception as error:
            self.log(f"Index des serveurs illisible ({error}) : reconstruction.")
            items = []

        self.servers = []

        # Supprime les anciens profils de la source GitHub retirée (Zoult/.ovpn).
        for old in list(PROFILE_DIR.glob("*_GH_*.ovpn")):
            try:
                old.unlink()
            except Exception:
                pass
        items = [i for i in items if "_GH_" not in str(i.get("file", ""))]

        # Ajoute les profils .ovpn présents sur le disque mais absents de l'index.
        known = {i.get("file") for i in items}
        for ovpn in PROFILE_DIR.glob("*.ovpn"):
            if ovpn.name in known:
                continue
            m = re.match(r"^(.+?)_(\d{1,3}(?:\.\d{1,3}){3})_(.+)\.ovpn$", ovpn.name)
            g = re.match(r"^([A-Za-z?]{2})_OSS_(.+)\.ovpn$", ovpn.name)
            if m:
                items.append({
                    "file": ovpn.name,
                    "country": m.group(1).replace("_", " "),
                    "country_code": "",
                    "hostname": m.group(3),
                    "ip": m.group(2),
                    "score": "", "ping": "", "speed": "", "sessions": ""
                })
            elif g:
                host = ""
                try:
                    hm = re.search(r"(?im)^\s*remote\s+(\S+)", ovpn.read_text(encoding="utf-8", errors="replace"))
                    host = hm.group(1) if hm else ""
                except Exception:
                    pass
                code = g.group(1).upper()
                items.append({
                    "file": ovpn.name,
                    "country": COUNTRIES[code][0] if code in COUNTRIES else "Inconnu",
                    "country_code": code if code in COUNTRIES else "",
                    "hostname": g.group(2),
                    "ip": host,
                    "score": "", "ping": "", "speed": "", "sessions": "",
                    "source": "oss"
                })

        for item in items:
            path = PROFILE_DIR / item.get("file", "")
            if item.get("file") and path.exists():
                item["path"] = str(path)
                item["engine"] = "OpenVPN 3"
                self.servers.append(item)

        self.refresh_countries()

        # Auto-réparation : plus aucun profil -> re-téléchargement automatique (une fois).
        if (not self.servers and not self.downloading
                and self.auto_download_var.get() and not self._auto_dl_tried):
            self._auto_dl_tried = True
            self.log("Aucun profil disponible : re-téléchargement automatique.")
            self.download_profiles()

    @staticmethod
    def _number(value, default=0.0):
        try:
            cleaned = re.sub(r"[^0-9.]", "", str(value or ""))
            return float(cleaned) if cleaned else default
        except (TypeError, ValueError):
            return default

    def server_speed_key(self, item):
        # Priorité au débit mesuré; ensuite ping faible et score élevé.
        score = self._number(item.get("score"), 0)
        speed = self._number(item.get("speed"), 0)
        ping = self._number(item.get("ping"), 999999)
        primary = -speed if speed > 0 else -score
        return (primary, ping, -score, str(item.get("ip", "")))

    def select_fastest_server(self):
        if not self.filtered_servers:
            return
        best = min(range(len(self.filtered_servers)), key=lambda i: self.server_speed_key(self.filtered_servers[i]))
        self.server_combo.current(best)
        self.server_changed()

    def select_random_fast_server(self):
        import random
        if not self.filtered_servers:
            return
        ranked = sorted(self.filtered_servers, key=self.server_speed_key)
        candidates = ranked[:min(10, len(ranked))]
        chosen = random.choice(candidates)
        index = self.filtered_servers.index(chosen)
        self.server_combo.current(index)
        self.server_changed()
        self.log(f"Sélection aléatoire parmi les {len(candidates)} serveurs les mieux classés.")

    def country_key(self):
        """Clé du pays choisi (code ISO) ou 'Tous les pays'."""
        value = self.country_var.get()
        if value == "Tous les pays":
            return value
        labels = getattr(self, "country_labels", {})
        if value in labels:
            return labels[value]
        name = re.sub(r"\s*\(\d+\)$", "", value).strip().lower()
        for label, key in labels.items():
            if re.sub(r"\s*\(\d+\)$", "", label).strip().lower() == name:
                return key
        return "Tous les pays"

    def refresh_countries(self):
        previous_key = self.country_key()

        counts = {}
        names = {}
        for item in self.servers:
            key = country_key_of(item)
            counts[key] = counts.get(key, 0) + 1
            names.setdefault(key, item.get("country", "Inconnu"))

        # Seulement les pays qui ont de vrais serveurs (plus de pays à « 0 »).
        keys = set(counts)
        entries = []
        for key in keys:
            if key in COUNTRIES:
                name = COUNTRIES[key][1]
            else:
                name = names.get(key, key)
            entries.append((name.lower(), f"{name} ({counts.get(key, 0)})", key))
        entries.sort()

        self.country_labels = {label: key for _, label, key in entries}
        self.country_combo["values"] = ["Tous les pays"] + [e[1] for e in entries]

        chosen = "Tous les pays"
        for _, label, key in entries:
            if key == previous_key:
                chosen = label
                break
        self.country_var.set(chosen)

        self.filter_servers()
        self.start_city_lookup()

    def start_city_lookup(self):
        missing = [s for s in self.servers if "city" not in s and s.get("ip")]
        if missing and not getattr(self, "_city_lookup_running", False):
            self._city_lookup_running = True
            threading.Thread(target=self.city_worker, daemon=True).start()

    def city_worker(self):
        """Ajoute ville/région à chaque serveur (ip-api.com, gratuit, par lots de 100)."""
        try:
            targets = [s for s in self.servers if "city" not in s and s.get("ip")]
            found = {}
            for i in range(0, len(targets), 100):
                chunk = [t["ip"] for t in targets[i:i + 100]]
                request = urllib.request.Request(
                    "http://ip-api.com/batch?fields=status,query,city,regionName",
                    data=json.dumps(chunk).encode("utf-8"),
                    headers={"Content-Type": "application/json", "User-Agent": "VPNManager/2.0"}
                )
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open(request, timeout=20) as response:
                    for row in json.loads(response.read().decode("utf-8")):
                        if row.get("status") == "success":
                            found[row.get("query")] = (row.get("city") or "", row.get("regionName") or "")
                time.sleep(4)
            if found:
                for item in self.servers:
                    if item.get("ip") in found:
                        item["city"], item["region"] = found[item["ip"]]
                try:
                    with open(SERVERS_FILE, "r", encoding="utf-8") as fh:
                        stored = json.load(fh)
                except Exception:
                    stored = []
                by_ip = {x.get("ip"): x for x in stored}
                for item in self.servers:
                    row = by_ip.get(item.get("ip"))
                    if row is None:
                        row = {k: v for k, v in item.items() if k not in ("path", "engine")}
                        stored.append(row)
                    if "city" in item:
                        row["city"], row["region"] = item["city"], item.get("region", "")
                with open(SERVERS_FILE, "w", encoding="utf-8") as fh:
                    json.dump(stored, fh, indent=2, ensure_ascii=False)
                self.events.put(("cities_done", None))
        except Exception as error:
            self.events.put(("log", f"Villes indisponibles : {error}"))
        finally:
            self._city_lookup_running = False

    def filter_servers(self):
        engine = self.engine_var.get()
        country = self.country_key()

        if engine == "OpenVPN 3":
            source = [
                item for item in self.servers
                if item.get("engine") == "OpenVPN 3"
            ]
        else:
            source = self.get_wireguard_profiles()

        if country != "Tous les pays":
            source = [
                item for item in source
                if country_key_of(item) == country
            ]

        # Conserver le serveur exact (IP + fichier) lorsqu'il est toujours
        # disponible après rechargement. Lors d'un changement de pays, si
        # l'ancien serveur n'appartient pas au pays choisi, sélectionner le
        # premier résultat de ce pays, puis laisser l'utilisateur le changer.
        previous = self.selected_server_identity()
        wanted_ip = previous.get("ip") or self.settings.get("selected_server_ip", "")
        wanted_file = previous.get("file") or self.settings.get("selected_server_file", "")

        source = sorted(source, key=self.server_speed_key)
        self.filtered_servers = source
        labels = []
        selected_index = -1

        for index, item in enumerate(source):
            place = ", ".join(x for x in (item.get("city"), item.get("region")) if x)
            labels.append(
                f'{item.get("country", "Importé")}'
                + (f' ({place})' if place else '')
                + f' | {item.get("hostname", item.get("file", ""))} | '
                f'{item.get("ip", "")}'
            )
            if wanted_file and item.get("file") == wanted_file:
                selected_index = index
            elif wanted_ip and item.get("ip") == wanted_ip and selected_index < 0:
                selected_index = index

        self.server_combo["values"] = labels

        if labels:
            if selected_index < 0:
                selected_index = 0
            self.server_combo.current(selected_index)
            self.server_changed(save=False)
            # Sauvegarder le pays et l'IP retenue pour restaurer le même
            # serveur au prochain démarrage du gestionnaire.
            self.save_settings()
        else:
            self.server_combo.set("")
            self.server_details.configure(
                text=("Aucun serveur VPN Gate public pour ce pays en ce moment. "
                      "Clique sur Actualiser plus tard, ou importe un .ovpn d'un fournisseur.")
            )

    def selected_server_identity(self):
        """Retourne l'identité du serveur actuellement sélectionné."""
        try:
            index = self.server_combo.current()
            if 0 <= index < len(self.filtered_servers):
                item = self.filtered_servers[index]
                return {
                    "ip": str(item.get("ip", "")),
                    "file": str(item.get("file", "")),
                    "country": str(item.get("country", "")),
                }
        except (AttributeError, tk.TclError):
            pass
        return {"ip": "", "file": "", "country": ""}

    def get_wireguard_profiles(self):
        results = []

        for path in PROFILE_DIR.glob("*.conf"):
            country = "Importé"

            try:
                text = path.read_text(
                    encoding="utf-8",
                    errors="replace"
                )

                match = re.search(
                    r"(?im)^\s*#\s*Country\s*:\s*(.+)$",
                    text
                )

                if match:
                    country = match.group(1).strip()

            except Exception:
                pass

            results.append({
                "file": path.name,
                "path": str(path),
                "country": country,
                "hostname": path.stem,
                "ip": "",
                "engine": "WireGuard"
            })

        return results

    def server_changed(self, save=True):
        index = self.server_combo.current()

        if index < 0 or index >= len(self.filtered_servers):
            return

        item = self.filtered_servers[index]
        self.server_details.configure(
            text=(
                f'Pays : {item.get("country", "?")} | '
                f'Serveur : {item.get("hostname", "?")} | '
                f'IP : {item.get("ip", "?")} | '
                f'Ping : {item.get("ping", "?")} | '
                f'Débit : {item.get("speed", "?")} | '
                f'Score : {item.get("score", "?")} | '
                f'Sessions : {item.get("sessions", "?")}'
            )
        )
        if save:
            self.save_settings()
            self.log(
                f'Serveur sélectionné : {item.get("country", "?")} / '
                f'{item.get("hostname", "?")} / IP {item.get("ip", "non renseignée")}'
            )

    def engine_changed(self):
        self.filter_servers()
        self.save_settings()
        self.ensure_selected_engine_installed()

    def get_selected_profile(self):
        index = self.server_combo.current()

        if index < 0 or index >= len(self.filtered_servers):
            return None

        return Path(self.filtered_servers[index]["path"])

    # ========================================================
    # PROFILE IMPORT / DELETE
    # ========================================================

    def import_profile(self, extension):
        ensure_dirs()
        if extension == ".ovpn":
            filetypes = [("OpenVPN", "*.ovpn")]
        else:
            filetypes = [("WireGuard", "*.conf")]

        filename = filedialog.askopenfilename(
            title="Importer un profil VPN",
            filetypes=filetypes
        )

        if not filename:
            return

        source = Path(filename)
        destination = PROFILE_DIR / source.name

        try:
            if source.resolve() != destination.resolve():
                shutil.copy2(source, destination)

            self.log(f"Profil importé : {destination.name}")

            self.load_all_profiles()
            self.filter_servers()

        except Exception as error:
            messagebox.showerror("Importation", str(error))

    def load_all_profiles(self):
        ensure_dirs()
        if not hasattr(self, "profile_list"):
            return

        self.profile_list.delete(0, "end")

        for path in sorted(PROFILE_DIR.iterdir()):
            if path.suffix.lower() in (".ovpn", ".conf"):
                self.profile_list.insert(
                    "end",
                    f"{path.suffix.upper():7} {path.name}"
                )


    def delete_profile(self):
        ensure_dirs()

        # Empêcher la suppression d'un profil utilisé par le VPN.
        if self.connected or self.connecting:
            messagebox.showwarning(
                "VPN actif",
                "Déconnecte le VPN avant de supprimer un profil."
            )
            return

        selection = self.profile_list.curselection()

        if not selection:
            return

        line = self.profile_list.get(selection[0])
        filename = line.split(" ", 1)[1]
        path = PROFILE_DIR / filename

        if not path.exists():
            return

        if not messagebox.askyesno(
            "Suppression",
            f"Supprimer {filename} ?"
        ):
            return

        try:
            path.unlink()

            self.log(f"Profil supprimé : {filename}")

            self.load_all_profiles()
            self.load_server_index()
            self.filter_servers()

        except Exception as error:
            messagebox.showerror("Suppression", str(error))




    # ========================================================
    # PROFILE PREPARATION
    # ========================================================

    def prepare_openvpn_profile(self, source, community=None):
        ensure_dirs()
        if community is None:
            community = bool(self.openvpn_community_var.get())
        text = source.read_text(
            encoding="utf-8",
            errors="replace"
        )

        # Normalise les fins de ligne et retire les lignes vides dans les
        # blocs inline (<ca>, <cert>, <key>...) : sinon OpenSSL refuse le PEM
        # ("bad end line" / "Cannot load inline certificate file").
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        text = re.sub(
            r"(?is)<(ca|cert|key|tls-auth|tls-crypt|tls-crypt-v2|dh|extra-certs)>(.*?)</\1>",
            lambda m: "<%s>\n%s\n</%s>" % (
                m.group(1),
                "\n".join(l.strip() for l in m.group(2).split("\n") if l.strip()),
                m.group(1),
            ),
            text,
        )

        dns = self.dns_var.get().strip()

        if dns:
            text = re.sub(
                r"(?im)^\s*dhcp-option\s+DNS\s+.*$",
                "",
                text
            )
            text += f"\ndhcp-option DNS {dns}\n"

        # Le choix de la case change le moteur et son adaptateur :
        # Community utilise TAP (DCO désactivé); Connect garde son adaptateur DCO.
        text = re.sub(r"(?im)^[ \t]*disable-dco[ \t]*\r?\n?", "", text)
        if community:
            exe = find_openvpn_community()
            ver = (0, 0)
            try:
                out = run_command([str(exe), "--version"], timeout=10).stdout
                m = re.search(r"OpenVPN\s+(\d+)\.(\d+)", out)
                if m:
                    ver = (int(m.group(1)), int(m.group(2)))
            except Exception:
                pass
            if ver >= (2, 6):
                text += "\ndisable-dco\nwindows-driver tap-windows6\n"

        # Les profils viennent de volontaires : retire toute directive qui
        # pourrait lancer un programme ou ouvrir un port de gestion.
        text = re.sub(
            r"(?im)^[ \t]*(script-security|up|down|route-up|route-pre-down|tls-verify|"
            r"ipchange|client-connect|client-disconnect|learn-address|"
            r"auth-user-pass-verify|plugin|setenv|setenv-safe|management[\w-]*|"
            r"up-restart|up-delay)\b.*\r?\n?",
            "",
            text
        )

        # Verrouille le profil sur l'IP réellement sélectionnée dans la liste.
        selected = self.selected_server_identity()
        selected_ip = selected.get("ip", "").strip()
        if selected_ip:
            try:
                ipaddress.ip_address(selected_ip)
                remote_lines = re.compile(r"(?im)^(\s*remote\s+)\S+(.*)$")
                if remote_lines.search(text):
                    text = remote_lines.sub(lambda m: m.group(1) + selected_ip + m.group(2), text)
                else:
                    raise RuntimeError("Le profil ne contient aucune directive remote à associer à l'IP sélectionnée.")
            except ValueError:
                # Hôte DNS (profils GitHub) : on garde la ligne remote d'origine.
                pass

        # Empêche le profil de bloquer les routes reçues du serveur.
        text = re.sub(r"(?im)^[ \t]*route-nopull[ \t]*\r?\n?", "", text)
        text = re.sub(r"(?im)^\s*pull-filter\s+ignore\s+.*redirect-gateway.*\r?\n?", "", text)
        text = re.sub(r"(?im)^[ \t]*redirect-gateway\b.*$\r?\n?", "", text)
        text += "\nredirect-gateway def1\n"

        if self.block_ipv6_var.get():
            if not re.search(r"(?im)^\s*block-ipv6\s*$", text):
                text += "\nblock-ipv6\n"

        session_id = uuid.uuid4().hex

        auth_file = RUNTIME_DIR / f"openvpn_auth_{session_id}.txt"

        user_name, user_pass = self.credentials_for(source)
        auth_file.write_text(
            user_name + "\n" + user_pass + "\n",
            encoding="utf-8"
        )

        auth_file.chmod(0o600)

        if re.search(r"(?im)^[ \t]*auth-user-pass(?:[ \t]+.*)?$", text):
            text = re.sub(
                r"(?im)^[ \t]*auth-user-pass(?:[ \t]+.*)?$",
                f'auth-user-pass "{auth_file.as_posix()}"',
                text
            )
        else:
            text += f'\nauth-user-pass "{auth_file.as_posix()}"\n'

        runtime_profile = RUNTIME_DIR / (
    f"{safe_name(source.stem)}_{session_id}.ovpn"
)

        runtime_profile.write_text(
            text,
            encoding="utf-8",
            newline="\n"
        )

        return runtime_profile

    def prepare_wireguard_profile(self, source):
        ensure_dirs()
        text = source.read_text(
            encoding="utf-8",
            errors="replace"
        )

        # Normalise les fins de ligne et retire les lignes vides dans les
        # blocs inline (<ca>, <cert>, <key>...) : sinon OpenSSL refuse le PEM
        # ("bad end line" / "Cannot load inline certificate file").
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        text = re.sub(
            r"(?is)<(ca|cert|key|tls-auth|tls-crypt|tls-crypt-v2|dh|extra-certs)>(.*?)</\1>",
            lambda m: "<%s>\n%s\n</%s>" % (
                m.group(1),
                "\n".join(l.strip() for l in m.group(2).split("\n") if l.strip()),
                m.group(1),
            ),
            text,
        )

        dns = self.dns_var.get().strip()

        if dns:
            if re.search(r"(?im)^\s*DNS\s*=", text):
                text = re.sub(
                    r"(?im)^\s*DNS\s*=.*$",
                    f"DNS = {dns}",
                    text
                )
            else:
                text = re.sub(
                    r"(?im)^\s*\[Interface\]\s*$",
                    "[Interface]\nDNS = " + dns,
                    text,
                    count=1
                )

        if self.auto_reconnect_var.get():
            if re.search(r"(?im)^\s*PersistentKeepalive\s*=", text):
                text = re.sub(
                    r"(?im)^\s*PersistentKeepalive\s*=.*$",
                    "PersistentKeepalive = 25",
                    text
                )
            else:
                text = re.sub(
                    r"(?im)^\s*\[Peer\]\s*$",
                    "[Peer]\nPersistentKeepalive = 25",
                    text,
                    count=1
                )

        runtime_profile = RUNTIME_DIR / source.name

        runtime_profile.write_text(
            text,
            encoding="utf-8"
        )

        return runtime_profile

    # ========================================================
    # CONNECT
    # ========================================================

    def connect(self):
        ensure_dirs()
        if self.connected or self.connecting or self.installing:
            return

        if not is_admin():
            messagebox.showerror(
                "Administrateur requis",
                "Relance le gestionnaire en administrateur."
            )
            return

        source = self.get_selected_profile()
        if not source or not source.exists():
            if self.downloading:
                self.status_var.set("Téléchargement des profils en cours...")
                self.pending_after_download = True
                return
            self.log("Profil introuvable (dossier effacé ?) : réinstallation des profils puis connexion automatique.")
            self.status_var.set("Profils manquants : re-téléchargement...")
            self.pending_after_download = True
            self.download_profiles()
            return

        engine = self.engine_var.get()
        selected = self.selected_server_identity()
        self.save_all_settings()
        self.log(
            f"Connexion demandée vers le serveur sélectionné : "
            f"{selected.get('country') or 'Pays inconnu'} | "
            f"{selected.get('ip') or source.name} | {source.name}"
        )

        # Si le moteur demandé manque, l'installer puis reprendre automatiquement
        # la connexion demandée, sans demander à l'utilisateur de recliquer.
        missing = False
        if engine == "OpenVPN 3":
            missing = (not find_openvpn_community() if self.openvpn_community_var.get()
                       else not find_openvpn_app())
        elif engine == "WireGuard":
            missing = not find_wireguard()

        if missing:
            self.pending_connect = (engine, source)
            self.log("Moteur absent : installation automatique avant connexion...")
            self.status_var.set("Installation du moteur avant connexion...")
            self.install_components()
            return

        self.start_connection(engine, source)

    def start_connection(self, engine, source):
        ensure_dirs()
        if self.connected or self.connecting:
            return
        self.connecting = True
        self.status_var.set("Connexion en cours...")
        self.ip_var.set("IP public VPN : attente de confirmation...")
        self.real_ip_var.set("IP réelle (hors VPN) : lecture...")
        threading.Thread(
            target=self.connect_worker,
            args=(engine, source),
            daemon=True
        ).start()

    def connect_worker(self, engine, source):
        try:
            # Mesure l'adresse de sortie avant d'activer le tunnel.
            # Une panne temporaire d'un service IP ne doit jamais empêcher la connexion.
            try:
                real_ip = self.fetch_public_ip()
            except Exception as ip_error:
                real_ip = None
                self.events.put(("log", f"IP réelle non disponible avant connexion : {ip_error}"))
            self.real_public_ip = real_ip
            self.events.put(("real_ip", real_ip or "indisponible"))

            if engine == "OpenVPN 3":
                self.connect_openvpn(source)
            else:
                self.connect_wireguard(source)

            # Attend que les routes VPN soient réellement appliquées et teste
            # l'adresse de sortie Internet à travers la route active.
            vpn_ip = None
            last_error = None
            for attempt in range(6):
                try:
                    vpn_ip = self.fetch_public_ip()
                    if vpn_ip:
                        break
                except Exception as error:
                    last_error = error
                time.sleep(2)

            if vpn_ip:
                if real_ip and vpn_ip == real_ip:
                    self.events.put(("vpn_ip_warning", vpn_ip))
                else:
                    self.events.put(("vpn_ip", vpn_ip))
            else:
                self.events.put(("vpn_ip_error", str(last_error or "Aucun service IP n'a répondu.")))

        except Exception as error:
            self.events.put(("connection_error", str(error)))

    # ========================================================
    # OPENVPN 3 CONNECTION
    # ========================================================

    def connect_openvpn(self, source):
        if self.openvpn_community_var.get():
            return self.connect_openvpn_community(source)
        return self.connect_openvpn_connect(source)

    def connect_openvpn_community(self, source):
        ensure_dirs()
        executable = find_openvpn_community()
        if not executable:
            raise RuntimeError(
                "OpenVPN Community n'est pas installé. L'installation automatique doit se terminer avant la connexion."
            )

        # Ferme les anciens openvpn.exe restés ouverts (ils bloquent l'adaptateur TAP).
        try:
            killed = self.kill_openvpn_processes()
            if killed:
                self.events.put(("log", "Anciens processus fermés avant connexion : " + ", ".join(killed)))
                time.sleep(2)
        except Exception:
            pass

        runtime_profile = self.prepare_openvpn_profile(source, community=True)
        self.current_profile_runtime = runtime_profile
        log_path = LOG_DIR / "openvpn_community.log"
        try:
            log_path.unlink(missing_ok=True)
        except Exception:
            pass

        selected = self.selected_server_identity()
        self.events.put(("log", f"Démarrage OpenVPN Community via TAP vers le serveur {selected.get('ip') or source.name}"))
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.openvpn_community_process = subprocess.Popen(
            [str(executable), "--log", str(log_path), "--verb", "4", "--config", str(runtime_profile)],
            cwd=str(RUNTIME_DIR),
            stdout=subprocess.DEVNULL,
            stderr=open(LOG_DIR / "openvpn_community_stderr.log", "w", encoding="utf-8"),
            creationflags=creationflags
        )

        deadline = time.time() + 75
        last_size = 0
        while time.time() < deadline:
            process = self.openvpn_community_process
            if process is None:
                raise RuntimeError("Le processus OpenVPN Community a été interrompu.")
            code = process.poll()
            if code is not None:
                details = ""
                if log_path.exists():
                    details = log_path.read_text(encoding="utf-8", errors="replace")[-5000:]
                try:
                    err_text = (LOG_DIR / "openvpn_community_stderr.log").read_text(encoding="utf-8", errors="replace")
                    if err_text.strip():
                        details = err_text[-3000:] + "\n" + details
                except Exception:
                    pass
                if not details.strip():
                    details = "Le journal OpenVPN est vide. Vérifie le pilote TAP/DCO et le profil VPN."
                route_details = ""
                try:
                    route_result = run_command(["route.exe", "print", "-4"], timeout=15)
                    route_details = "\n\n--- ROUTES IPv4 WINDOWS ---\n" + (route_result.stdout or route_result.stderr)[-5000:]
                except Exception as route_error:
                    route_details = f"\nImpossible de lire la table de routage : {route_error}"
                raise RuntimeError(
                    f"OpenVPN Community s'est arrêté (code {code}).\n"
                    f"Journal : {log_path}\n\n{details}{route_details}"
                )
            if log_path.exists():
                try:
                    data = log_path.read_text(encoding="utf-8", errors="replace")
                    if len(data) != last_size:
                        last_size = len(data)
                    if "Initialization Sequence Completed" in data:
                        self.active_engine = "OpenVPN Community"
                        self.active_profile = source
                        self.events.put(("connected", "OpenVPN Community"))
                        return
                    if "AUTH_FAILED" in data or "Options error" in data or "Exiting" in data:
                        raise RuntimeError("Échec OpenVPN Community :\n" + data[-4000:])
                except UnicodeError:
                    pass
            time.sleep(1)

        process = self.openvpn_community_process
        if process and process.poll() is None:
            process.terminate()
        raise RuntimeError("Délai dépassé : OpenVPN Community n'a pas confirmé la connexion. Consulte logs/openvpn_community.log.")

    def connect_openvpn_connect(self, source):
        ensure_dirs()
        """OpenVPN Connect via sa vraie CLI (OpenVPNConnect.exe), pas ovpnconnector."""
        app = find_openvpn_app()
        if not app:
            raise RuntimeError(
                "OpenVPN Connect n'est pas installé (OpenVPNConnect.exe introuvable)."
            )

        runtime_profile = self.prepare_openvpn_profile(source, community=False)
        self.current_profile_runtime = runtime_profile

        # Connect gère lui-même les identifiants : on retire le chemin du fichier.
        text = runtime_profile.read_text(encoding="utf-8", errors="replace")
        text = re.sub(r'(?im)^[ \t]*auth-user-pass\b.*$', "auth-user-pass", text)
        runtime_profile.write_text(text, encoding="utf-8", newline="\n")

        selected = self.selected_server_identity()
        profile_name = "VPNMgr_" + safe_name(source.stem)[:60]
        self.events.put((
            "log",
            f"OpenVPN Connect : profil {profile_name} vers {selected.get('ip') or source.name}"
        ))

        base = [str(app), "--accept-gdpr", "--skip-startup-dialogs"]

        def cli(*args, timeout=60):
            result = run_command(base + list(args), timeout=timeout)
            out = ((result.stdout or "") + (result.stderr or "")).strip()
            self.events.put(("log", f"Connect {' '.join(a for a in args if not a.startswith('--password'))} -> {out[:400]}"))
            return out

        # Réglages
        cli("--set-setting=enable-dco", "--value=" + ("true" if self.dco_var.get() else "false"))
        cli("--set-setting=security-level", "--value=preferred")
        cli("--set-setting=block-ipv6", "--value=" + ("yes" if self.block_ipv6_var.get() else "no"))

        # Supprime l'ancienne version du profil, puis importe la nouvelle.
        cli("--remove-profile=" + profile_name)
        out = cli(
            "--import-profile=" + str(runtime_profile),
            "--name=" + profile_name,
            "--username=" + self.credentials_for(source)[0],
            "--password=" + self.credentials_for(source)[1],
        )
        if '"error"' in out:
            raise RuntimeError("Import du profil refusé par OpenVPN Connect :\n" + out)

        # Retrouve l'ID du profil.
        profile_id = None
        listing = cli("--list-profiles")
        try:
            start = listing.index("[")
            end = listing.rindex("]") + 1
            raw = re.sub(r'(?m)^(\s*)([A-Za-z_-]+)\s*:', r'\1"\2":', listing[start:end])
            for item in json.loads(raw):
                if item.get("name") == profile_name:
                    profile_id = item.get("id")
        except Exception:
            m = re.search(r'id"?\s*:\s*"?([^",\s]+)"?\s*,\s*"?name"?\s*:\s*"?' + re.escape(profile_name), listing)
            if m:
                profile_id = m.group(1)

        if not profile_id:
            raise RuntimeError(
                "Impossible de retrouver l'ID du profil dans OpenVPN Connect.\n"
                "Réponse de --list-profiles :\n" + listing[-1500:]
            )

        self.connect_profile_id = profile_id
        cli("--connect-shortcut=" + profile_id, timeout=90)

        # Laisse le temps au tunnel de monter avant la vérification d'IP.
        time.sleep(8)

        self.active_engine = "OpenVPN 3"
        self.active_profile = source
        self.events.put(("connected", "OpenVPN 3"))

    # ========================================================
    # WIREGUARD CONNECTION
    # ========================================================

    def connect_wireguard(self, source):
        ensure_dirs()
        wireguard = find_wireguard()

        if not wireguard:
            raise RuntimeError(
                "WireGuard n'est pas installé. Le gestionnaire tentera de l'installer automatiquement au démarrage si WireGuard est sélectionné."
            )

        runtime_profile = self.prepare_wireguard_profile(source)

        service_name = runtime_profile.stem

        self.events.put((
            "log",
            f"Installation du tunnel WireGuard : {service_name}"
        ))

        result = run_command(
            [
                str(wireguard),
                "/installtunnelservice",
                str(runtime_profile)
            ],
            timeout=90
        )

        if result.returncode != 0:
            output = (result.stdout + result.stderr).strip()

            # A service may already exist for this tunnel.
            if "already exists" not in output.lower():
                raise RuntimeError(
                    "Erreur WireGuard : " + output
                )

        self.active_engine = "WireGuard"
        self.active_profile = source
        self.active_wireguard_service = service_name

        self.events.put(("connected", "WireGuard"))

    # ========================================================
    # DISCONNECT
    # ========================================================

    OPENVPN_PROCESSES = ["openvpn.exe", "openvpn-gui.exe", "openvpnserv.exe",
                         "OpenVPNConnect.exe", "ovpnconnector.exe"]

    def kill_openvpn_processes(self):
        """taskkill /f /im sur tous les processus OpenVPN. Retourne les noms tués."""
        killed = []
        for name in self.OPENVPN_PROCESSES:
            result = run_command(["taskkill", "/f", "/im", name], timeout=20)
            if result.returncode == 0:
                killed.append(name)
        return killed

    def kill_all_clicked(self):
        if not messagebox.askyesno(
            "Tuer OpenVPN",
            "Cela ferme de force tous les processus OpenVPN (openvpn.exe, "
            "OpenVPN Connect, OpenVPN GUI), y compris ceux d'autres VPN qui "
            "utilisent OpenVPN. Continuer ?"
        ):
            return

        def worker():
            try:
                killed = self.kill_openvpn_processes()
                self.events.put(("log", "taskkill : " + (", ".join(killed) if killed else "aucun processus OpenVPN actif")))
            except Exception as error:
                self.events.put(("log", f"taskkill échoué : {error}"))
            self.events.put(("killed", None))

        threading.Thread(target=worker, daemon=True).start()

    def change_ip(self):
        """Bascule vers un autre serveur (top 10) en un clic, sans repasser par DÉCONNECTER."""
        if self.connecting:
            return
        import random
        pool = self.filtered_servers or []
        if len(pool) < 2:
            messagebox.showinfo("Changer IP", "Il faut au moins deux serveurs dans la liste.")
            return
        current_ip = self.selected_server_identity().get("ip", "")
        ranked = sorted(pool, key=self.server_speed_key)[:max(10, 1)]
        candidates = [x for x in ranked if x.get("ip") != current_ip] or \
                     [x for x in pool if x.get("ip") != current_ip]
        chosen = random.choice(candidates)
        self.server_combo.current(self.filtered_servers.index(chosen))
        self.server_changed()
        self.log(f"Changement d'IP : nouveau serveur {chosen.get('country')} | {chosen.get('ip')}")
        if not (self.connected or self.connecting):
            return  # pas connecté : le serveur est seulement sélectionné
        threading.Thread(target=self.change_ip_worker, daemon=True).start()

    def change_ip_worker(self):
        try:
            self.events.put(("log", "Bascule vers le nouveau serveur..."))
            self._stop_engine()
            self.events.put(("reconnect", None))
        except Exception as error:
            self.events.put(("connection_error", str(error)))

    def disconnect(self):
        threading.Thread(
            target=self.disconnect_worker,
            daemon=True
        ).start()

    def _stop_engine(self):
        engine = self.active_engine
        process = self.openvpn_community_process
        if engine is None and process and process.poll() is None:
            engine = "OpenVPN Community"

        if engine == "OpenVPN Community":
            process = self.openvpn_community_process
            if process and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
            self.openvpn_community_process = None

        elif engine == "OpenVPN 3":
            app = find_openvpn_app()

            if app:
                result = run_command(
                    [str(app), "--disconnect-shortcut"],
                    timeout=90
                )

                self.events.put((
                    "log",
                    "OpenVPN stop : "
                    + result.stdout
                    + result.stderr
                ))

        elif engine == "WireGuard":
            wireguard = find_wireguard()

            if wireguard and self.active_wireguard_service:
                run_command(
                    [
                        str(wireguard),
                        "/uninstalltunnelservice",
                        self.active_wireguard_service
                    ],
                    timeout=90
                )

    def disconnect_worker(self):
        try:
            self._stop_engine()

            self.events.put(("disconnected", None))

        except Exception as error:
            self.events.put((
                "disconnect_error",
                str(error)
            ))

    # ========================================================
    # PUBLIC IP
    # ========================================================

    def fetch_public_ip(self):
        """Retourne l'IP public de sortie de la route Windows courante."""
        urls = [
            "https://ipv4.icanhazip.com",
            "https://api.ipify.org",
            "https://checkip.amazonaws.com",
            "https://api64.ipify.org",
        ]
        errors = []
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for url in urls:
            try:
                request = urllib.request.Request(
                    url,
                    headers={"User-Agent": "VPNManager/2.0", "Cache-Control": "no-cache"}
                )
                with opener.open(request, timeout=5) as response:
                    raw_ip = response.read(256).decode("ascii", errors="ignore").strip()
                return str(ipaddress.ip_address(raw_ip))
            except Exception as error:
                errors.append(f"{url}: {error}")
        raise RuntimeError("Impossible de lire l'adresse IP public : " + " | ".join(errors[-3:]))

    def fetch_ip_family(self, urls):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for url in urls:
            try:
                request = urllib.request.Request(url, headers={"User-Agent": "VPNManager/2.0"})
                with opener.open(request, timeout=6) as response:
                    raw = response.read(256).decode("ascii", errors="ignore").strip()
                return str(ipaddress.ip_address(raw))
            except Exception:
                continue
        return None

    def check_ip_versions(self):
        self.ipv4_var.set("IPv4 : vérification...")
        self.ipv6_var.set("IPv6 : vérification...")
        threading.Thread(target=self.ip_versions_worker, daemon=True).start()

    def ip_versions_worker(self):
        v4 = self.fetch_ip_family(["https://api.ipify.org", "https://ipv4.icanhazip.com"]) or "indisponible"
        v6 = self.fetch_ip_family(["https://api6.ipify.org", "https://ipv6.icanhazip.com"]) or "aucune (bloquée ou non disponible)"
        self.events.put(("ip_versions", (v4, v6)))

    def check_ip(self):
        self.ip_var.set("IP public VPN : vérification...")
        threading.Thread(target=self.ip_worker, daemon=True).start()
        self.check_ip_versions()

    def ip_worker(self):
        try:
            current_ip = self.fetch_public_ip()
            if self.connected:
                self.events.put(("vpn_ip", current_ip))
            else:
                self.events.put(("real_ip", current_ip))
        except Exception as error:
            self.events.put(("ip_error", str(error)))

    # ========================================================
    # START WITH WINDOWS
    # ========================================================

    def apply_startup_setting(self):
        import winreg

        key_path = (
            r"Software\Microsoft\Windows\CurrentVersion\Run"
        )

        app_name = "VPNManager"

        command = (
            f'"{sys.executable}" "{Path(__file__).resolve()}"'
        )

        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                key_path,
                0,
                winreg.KEY_SET_VALUE
            ) as key:

                if self.startup_var.get():
                    winreg.SetValueEx(
                        key,
                        app_name,
                        0,
                        winreg.REG_SZ,
                        command
                    )
                else:
                    try:
                        winreg.DeleteValue(key, app_name)
                    except FileNotFoundError:
                        pass

            self.log("Démarrage Windows mis à jour.")

        except Exception as error:
            self.log(f"Erreur démarrage Windows : {error}")

    # ========================================================
    # SAVE / APPLY
    # ========================================================

    def save_all_settings(self):
        self.save_settings()
        self.apply_startup_setting()
        self.apply_openvpn_settings()

    def apply_openvpn_settings(self):
        app = find_openvpn_app()

        if not app:
            return

        settings = [
            (
                "block-ipv6",
                "yes" if self.block_ipv6_var.get() else "no"
            ),
            (
                "enable-dco",
                "true" if self.dco_var.get() else "false"
            ),
            (
                "seamless-tunnel",
                "true" if self.seamless_var.get() else "false"
            ),
            (
                "vpn-protocol",
                self.protocol_var.get()
            )
        ]

        for name, value in settings:
            try:
                result = run_command(
                    [
                        str(app),
                        f"--set-setting={name}",
                        f"--value={value}"
                    ],
                    timeout=30
                )

                self.log(
                    f"Réglage OpenVPN {name}={value} : "
                    f"{result.stdout.strip()} {result.stderr.strip()}"
                )

            except Exception as error:
                self.log(f"Réglage {name} : {error}")

    # ========================================================
    # FILES
    # ========================================================

    def open_folder(self, folder):
        ensure_dirs()
        try:
            Path(folder).mkdir(parents=True, exist_ok=True)
            os.startfile(str(folder))
        except Exception as error:
            messagebox.showerror("Dossier", str(error))

    # ========================================================
    # EVENT QUEUE
    # ========================================================

    def process_events(self):
        try:
            while True:
                event, data = self.events.get_nowait()

                if event == "log":
                    self.log_text.insert("end", data + "\n")
                    self.log_text.see("end")

                elif event == "install_done":
                    self.installing = False
                    self.status_var.set("Composants prêts")
                    self.log(data)
                    self.check_components()
                    if self.pending_connect:
                        pending = self.pending_connect
                        self.pending_connect = None
                        engine, source = pending
                        if source and source.exists():
                            self.log("Installation terminée : lancement automatique de la connexion demandée.")
                            self.start_connection(engine, source)
                        else:
                            self.status_var.set("Profil introuvable après installation")

                elif event == "install_error":
                    self.installing = False
                    self.pending_connect = None
                    self.status_var.set("Erreur installation")
                    self.log(data)
                    messagebox.showerror("Installation", data)

                elif event == "download_done":
                    self.downloading = False
                    self.log(
                        f"Téléchargement terminé : {data} profil(s)."
                    )
                    self.load_server_index()
                    self.load_all_profiles()
                    self.status_var.set("Profils prêts")
                    if self.pending_after_download:
                        self.pending_after_download = False
                        if self.get_selected_profile():
                            self.log("Profils réinstallés : connexion automatique.")
                            self.connect()

                elif event == "download_error":
                    self.downloading = False
                    self.pending_after_download = False
                    self.status_var.set("Erreur téléchargement")
                    self.log(f"VPN Gate : {data}")

                    messagebox.showerror(
                        "VPN Gate",
                        data
                    )

                elif event == "connected":
                    self.connecting = False
                    self.connected = True
                    self.status_var.set(f"Connecté - {data} (vérification IP)")
                    self.log(f"Tunnel démarré : {data}; vérification de la sortie Internet en cours.")

                elif event == "connection_error":
                    self.connecting = False
                    self.connected = False
                    self.status_var.set("Erreur de connexion")
                    self.log(f"Connexion : {data}")

                    messagebox.showerror(
                        "Connexion VPN",
                        data
                    )

                elif event == "killed":
                    self.connected = False
                    self.connecting = False
                    self.active_engine = None
                    self.active_profile = None
                    self.openvpn_community_process = None
                    self.status_var.set("Processus OpenVPN fermés")
                    self.ip_var.set("IP public VPN : non connecté")

                elif event == "cities_done":
                    self.filter_servers()

                elif event == "reconnect":
                    self.connected = False
                    self.connecting = False
                    self.active_engine = None
                    self.active_profile = None
                    self.openvpn_community_process = None
                    self.status_var.set("Changement d'IP en cours...")
                    self.connect()

                elif event == "ip_versions":
                    v4, v6 = data
                    self.ipv4_var.set(f"IPv4 : {v4}")
                    self.ipv6_var.set(f"IPv6 : {v6}")
                    self.log(f"IPv4 = {v4} | IPv6 = {v6}")

                elif event == "disconnected":
                    self.connected = False
                    self.connecting = False
                    self.active_engine = None
                    self.active_profile = None
                    self.active_wireguard_service = None
                    self.openvpn_community_process = None
                    self.status_var.set("Déconnecté")
                    self.log("VPN déconnecté.")

                elif event == "disconnect_error":
                    self.log(f"Déconnexion : {data}")

                    messagebox.showerror(
                        "Déconnexion",
                        data
                    )

                elif event == "real_ip":
                    self.real_ip_var.set(f"IP réelle (hors VPN) : {data}")
                    self.log(f"IP réelle / avant tunnel : {data}")

                elif event == "vpn_ip":
                    self.ip_var.set(f"IP public VPN : {data} (différente de l'IP réelle)")
                    self.status_var.set(f"Connecté - {self.active_engine or 'VPN'} | sortie VPN vérifiée")
                    self.log(f"IP public de sortie via VPN : {data}")

                elif event == "vpn_ip_warning":
                    self.ip_var.set(f"IP public actuelle : {data} | VPN non confirmé")
                    self.status_var.set("OpenVPN actif - IP inchangée, routage VPN non confirmé")
                    self.log("ATTENTION : l'IP public mesurée après connexion est identique à celle mesurée avant. Le tunnel n'achemine probablement pas le trafic Internet. Vérifie redirect-gateway et les routes Windows.")

                elif event == "vpn_ip_error":
                    self.ip_var.set("IP public VPN : impossible à confirmer")
                    self.status_var.set("Tunnel démarré - IP VPN non vérifiée")
                    self.log("IP VPN non vérifiée : " + str(data))

                elif event == "ip_error":
                    self.ip_var.set("IP public VPN : impossible à vérifier")
                    self.log("Vérification IP impossible : " + str(data))

        except queue.Empty:
            pass

        self.root.after(150, self.process_events)

    # ========================================================
    # CLOSE
    # ========================================================

    def close_app(self):
        self.save_settings()

        if self.connected or self.connecting:
            answer = messagebox.askyesno(
                "Quitter",
                "Une connexion VPN est active. "
                "Veux-tu la déconnecter avant de quitter ?"
            )

            if answer:
                self.disconnect()
                self.root.after(1200, self.root.destroy)
                return

        self.root.destroy()


# ============================================================
# MAIN
# ============================================================

def main():
    if not is_windows():
        print("VPN Manager fonctionne uniquement sous Windows.")
        return

    if not is_admin():
        if restart_as_admin():
            return

        root = tk.Tk()
        root.withdraw()

        messagebox.showerror(
            "Droits administrateur",
            "Le gestionnaire doit être lancé en administrateur."
        )

        root.destroy()
        return

    root = tk.Tk()
    app = VPNManager(root)
    root.mainloop()


if __name__ == "__main__":
    main()
