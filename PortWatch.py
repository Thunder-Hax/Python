#PortWatch.py
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from tkinter.scrolledtext import ScrolledText

from urllib.request import Request, urlopen
from urllib.error import URLError, HTTPError

from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

import threading
import subprocess
import webbrowser
import json
import re
import os
import sys
import shutil
import io
import zipfile
import time
import platform


# ============================================================
# PORTWATCH CONFIGURATION
# ============================================================

SITE = "https://portwatch-vi.xyz"

HEADERS = {
    "User-Agent": "PortWatch-GitHub-Launcher/2.0",
    "Accept": "application/vnd.github+json"
}


# ============================================================
# DIRECTORIES
# ============================================================

# Directory containing this script
BASE_DIR = Path(__file__).resolve().parent

# Download repositories beside the script
PROJECTS_DIR = BASE_DIR / "projects"

# Save launch configuration
CONFIG_FILE = BASE_DIR / "portwatch_projects.json"

# Save the launch playlist (one executable per project)
LAUNCH_FILE = BASE_DIR / "portwatch_launch.json"

PROJECTS_DIR.mkdir(
    parents=True,
    exist_ok=True
)


# ============================================================
# APPLICATION SETTINGS
# ============================================================

APP_TITLE = "PortWatch GitHub Launcher"

WINDOW_WIDTH = 1100
WINDOW_HEIGHT = 800

MAX_REPOSITORIES = 50

API_TIMEOUT = 30


# ============================================================
# HTTP FUNCTIONS
# ============================================================

def fetch(url, timeout=API_TIMEOUT):

    request = Request(
        url,
        headers=HEADERS
    )

    with urlopen(
        request,
        timeout=timeout
    ) as response:

        return response.read()


def fetch_json(url):

    data = fetch(url)

    return json.loads(
        data.decode(
            "utf-8",
            errors="replace"
        )
    )


def fetch_image(url):

    """Fetch an image (avatar) without the GitHub API Accept header."""

    request = Request(

        url,

        headers={

            "User-Agent": "PortWatch-GitHub-Launcher/2.0",

            "Accept": "image/*,*/*"

        }

    )

    with urlopen(

        request,

        timeout=API_TIMEOUT

    ) as response:

        return response.read()


# ============================================================
# GITHUB URL PARSER
# ============================================================

def parse_github_url(url):

    if not url:
        return None

    match = re.search(
        r"github\.com/([^/?#]+)/([^/?#]+)",
        url,
        re.IGNORECASE
    )

    if not match:
        return None

    owner = match.group(1)
    name = match.group(2).removesuffix(".git")

    ignored = {
        "features",
        "topics",
        "settings",
        "marketplace",
        "login",
        "signup",
        "orgs",
        "sponsors"
    }

    if owner.lower() in ignored:
        return None

    if name.lower() in {
        "issues",
        "pulls",
        "actions",
        "wiki",
        "discussions"
    }:
        return None

    return {
        "owner": owner,
        "name": name,
        "url": f"https://github.com/{owner}/{name}",
        "avatar": f"https://github.com/{owner}.png?size=128"
    }


# ============================================================
# ============================================================
# PORTWATCH LAB RANKING (data/community.json)
# ============================================================

# The leaderboard is no longer embedded in the HTML. PortWatch renders it from
# data/community.json (PortWatch Lab scores). Each build carries its repo, name,
# lab score and the furthest milestone reached (groundwork / loads / boots /
# menu / world / playable / complete).

LAB_MODES = ("off", "on")

def _best_lab_view(build):

    """Return the build's best scoring Lab view (ray-tracing mode), or None."""

    rt = build.get("rt") or "off"

    modes = build.get("modes") or {}

    candidates = []

    # The build's primary mode always counts.

    primary = modes.get(rt)

    if primary is not None:

        lab = primary.get("lab") or {}

        score = lab.get("score")

        if isinstance(score, (int, float)):

            candidates.append((

                score,

                primary.get("testers", build.get("testers", 0)),

                dict(build, rt=rt, lab=lab)

            ))

    # Other modes count only when they have testers and a score.

    for mode in LAB_MODES:

        if mode == rt:

            continue

        m = modes.get(mode)

        if not m:

            continue

        if not (m.get("testers") or 0) > 0:

            continue

        lab = m.get("lab")

        if lab is None:

            score = m.get("score")

            playable = isinstance(score, (int, float)) and score >= 50

            lab = {

                "score": score,

                "reached": "playable" if playable else None,

                "playable": playable

            }

        if not isinstance(lab.get("score"), (int, float)):

            continue

        candidates.append((

            lab["score"],

            m.get("testers", 0),

            dict(build, rt=mode, lab=lab)

        ))

    if not candidates:

        return None

    # Best score first, then most testers (mirrors the site's byLabScore).

    candidates.sort(key=lambda c: (c[0], c[1]), reverse=True)

    return candidates[0][2]


def _format_score(score):

    if not isinstance(score, (int, float)):

        return "N/A"

    if float(score).is_integer():

        return str(int(score))

    return f"{score:g}"


def select_release_asset(release_data):

    """Pick the Windows .zip asset from a GitHub release payload."""

    assets = [
        asset for asset in (release_data.get("assets") or [])
        if isinstance(asset, dict)
        and str(asset.get("name", "")).lower().endswith(".zip")
        and asset.get("browser_download_url")
    ]

    if not assets:
        return None

    def preference(asset):

        name = str(asset.get("name", "")).lower()

        if "win64" in name:
            return 0
        if "windows" in name:
            return 1
        if "win" in name:
            return 2
        return 3

    assets.sort(key=preference)

    return assets[0]


def find_extracted_exe(folder, repo_name=""):

    """Find the main executable at the top level of an extracted release."""

    folder = Path(folder)

    if not folder.is_dir():
        return None

    exes = sorted(
        (
            item for item in folder.iterdir()
            if item.is_file()
            and item.suffix.lower() == ".exe"
        ),
        key=lambda item: item.name.lower()
    )

    if not exes:
        return None

    for exe in exes:
        if "launcher" in exe.stem.lower():
            return exe

    if repo_name:
        for exe in exes:
            if exe.stem.lower() == repo_name.lower():
                return exe

    for exe in exes:
        if exe.stem.lower() in {"vodka", "larp"}:
            return exe

    return exes[0] if len(exes) == 1 else None


# ============================================================
# PROJECT DISCOVERY (data/community.json)
# ============================================================

def _save_debug(name, data):

    try:

        folder = BASE_DIR / "portwatch_debug"

        folder.mkdir(exist_ok=True)

        (folder / name).write_bytes(data)

    except Exception:

        pass


def discover_projects(log):

    """Return projects from PortWatch Lab (data/community.json)."""

    url = SITE + "/data/community.json"

    try:

        log(f"Trying {url} ...")

        raw = fetch(url)

        _save_debug("community.json", raw)

    except Exception as error:

        log(f"{url} unavailable: {error}")

        return []

    try:

        data = json.loads(

            raw.decode("utf-8", errors="replace")

        )

    except Exception as error:

        log(f"community.json parse error: {error}")

        return []

    builds = data.get("builds") or {}

    if not isinstance(builds, dict):

        log("community.json: no builds found.")

        return []

    nuked = set()

    for entry in data.get("nukedBuilds") or []:

        if isinstance(entry, dict):

            lab_id = entry.get("lab")

            if lab_id:

                nuked.add(lab_id)

    repositories = []

    for build_id, build in builds.items():

        if not isinstance(build, dict):

            continue

        if (build.get("status") or "testing") != "testing":

            continue

        if build_id in nuked:

            continue

        view = _best_lab_view(build)

        if view is None:

            continue

        lab = view.get("lab") or {}

        score = lab.get("score")

        reached = lab.get("reached")

        repo = build.get("repo") or ""

        if not repo or "/" not in repo:

            continue

        owner, _, name = repo.partition("/")

        status = (reached or "playable").capitalize() if reached else "Playable"

        repositories.append({

            "rank": 0,

            "url": f"https://github.com/{repo}",

            "owner": owner,

            "name": name,

            "title": build.get("name") or name,

            "avatar": f"https://github.com/{owner}.png?size=128",

            "score": _format_score(score),

            "status": status,

            "_score_num": score if isinstance(score, (int, float)) else -1.0,

            "_testers": build.get("testers") or 0,

        })

    # Best score first, then most testers (mirrors the site's race).

    repositories.sort(

        key=lambda item: (item["_score_num"], item["_testers"]),

        reverse=True

    )

    for index, item in enumerate(repositories):

        item["rank"] = index + 1

    for item in repositories:

        item.pop("_score_num", None)

        item.pop("_testers", None)

    log(f"community.json: {len(repositories)} builds.")

    return repositories

# PROJECT DIRECTORY
# ============================================================

def get_project_directory(owner, name):

    safe_owner = re.sub(
        r"[^a-zA-Z0-9_.-]",
        "_",
        owner
    )

    safe_name = re.sub(
        r"[^a-zA-Z0-9_.-]",
        "_",
        name
    )

    return PROJECTS_DIR / (
        safe_owner + "_" + safe_name
    )


# ============================================================
# OPERATING SYSTEM
# ============================================================

IS_WINDOWS = os.name == "nt"

IS_MACOS = sys.platform == "darwin"

IS_LINUX = sys.platform.startswith("linux")


# ============================================================
# STARTUP
# ============================================================

print("=" * 60)
print(APP_TITLE)
print("=" * 60)

print("Script:", BASE_DIR)
print("Projects:", PROJECTS_DIR)
print("JSON:", CONFIG_FILE)

print("Operating system:", platform.system())

print("Python:", sys.version.split()[0])

print("Ranking: PortWatch Playable")

print("=" * 60)


# ============================================================
# GITHUB EXPLORER INTERFACE
# ============================================================

class GitHubExplorer:


    # ========================================================
    # LAUNCH PROJECT
    # ========================================================

    def launch(self):

        repo = self.get_selected()

        if not repo:
            messagebox.showwarning(
                "Launch",
                "Select a project first."
            )
            return

        configuration = self.configurations.get(
            repo["key"]
        )

        if not configuration:
            messagebox.showwarning(
                "Launch",
                "Download the project first."
            )
            return

        project_path = Path(
            configuration["path"]
        )

        if not project_path.exists():
            messagebox.showerror(
                "Launch",
                "Project directory does not exist."
            )
            return

        command = configuration.get(
            "launch_command",
            []
        )

        if not command:
            messagebox.showwarning(
                "Launch",
                "No launch command configured."
            )
            return

        threading.Thread(
            target=self.launch_worker,
            args=(repo,),
            daemon=True
        ).start()


    def __init__(self, root):

        self.root = root

        self.root.title(APP_TITLE)

        self.root.geometry(
            f"{WINDOW_WIDTH}x{WINDOW_HEIGHT}"
        )

        self.root.minsize(850, 600)

        self.repositories = {}

        self.images = {}

        self.configurations = {}

        self.launch_playlist = {}

        self.selected_repository = None

        self.loading = False

        self.load_config()

        self.load_launch_playlist()

        self.build_interface()

        self.log("PortWatch Launcher started.")

        self.log(
            f"Projects directory: {PROJECTS_DIR}"
        )

        self.log(
            f"Configuration: {CONFIG_FILE}"
        )

        self.refresh()

    # ========================================================
    # INTERFACE
    # ========================================================

    def build_interface(self):

        # HEADER
        header = tk.Frame(
            self.root,
            bg="#171717"
        )

        header.pack(
            fill="x"
        )

        tk.Label(
            header,
            text="PORTWATCH",
            bg="#171717",
            fg="#00df8b",
            font=("Arial", 22, "bold")
        ).pack(
            side="left",
            padx=18,
            pady=15
        )

        tk.Label(
            header,
            text="GitHub Project Launcher",
            bg="#171717",
            fg="white",
            font=("Arial", 11)
        ).pack(
            side="left"
        )

        ttk.Button(
            header,
            text="Refresh Ranking",
            command=self.refresh
        ).pack(
            side="right",
            padx=15
        )

        # MAIN AREA (Notebook: Playable Ranking + Launch Playlist tabs)
        self.notebook = ttk.Notebook(
            self.root
        )

        self.notebook.pack(
            fill="both",
            expand=True,
            padx=15,
            pady=12
        )

        main = tk.Frame(
            self.notebook
        )

        self.notebook.add(
            main,
            text="Playable Ranking"
        )

        # REPOSITORY TABLE
        table_frame = tk.LabelFrame(
            main,
            text="Playable Ranking",
            font=("Arial", 11, "bold")
        )

        table_frame.pack(
            fill="both",
            expand=True
        )

        columns = (
            "e-rank",
            "title",
            "e-score"
        )

        self.tree = ttk.Treeview(
            table_frame,
            columns=columns,
            show="tree headings",
            height=16,
            selectmode="browse"
        )

        self.tree.heading(
            "#0",
            text="Avatar"
        )

        self.tree.heading(
            "e-rank",
            text="E-Rank"
        )

        self.tree.heading(
            "title",
            text="Project"
        )

        self.tree.heading(
            "e-score",
            text="E-Score"
        )

        self.tree.column(
            "#0",
            width=76,
            anchor="center",
            stretch=False
        )

        self.tree.column(
            "e-rank",
            width=70,
            anchor="center"
        )

        self.tree.column(
            "title",
            width=340
        )

        self.tree.column(
            "e-score",
            width=160,
            anchor="center"
        )

        scrollbar = ttk.Scrollbar(
            table_frame,
            orient="vertical",
            command=self.tree.yview
        )

        self.tree.configure(
            yscrollcommand=scrollbar.set
        )

        self.tree.pack(
            side="left",
            fill="both",
            expand=True
        )

        scrollbar.pack(
            side="right",
            fill="y"
        )

        self.tree.bind(
            "<<TreeviewSelect>>",
            self.on_select
        )

        # DOUBLE CLICK
        self.tree.bind(
            "<Double-1>",
            lambda event: self.launch()
        )

        # SELECTED PROJECT
        selection_frame = tk.LabelFrame(
            main,
            text="Selected Project"
        )

        selection_frame.pack(
            fill="x",
            pady=10
        )

        self.info = tk.Label(
            selection_frame,
            text="Select a repository",
            font=("Arial", 12, "bold"),
            anchor="w"
        )

        self.info.pack(
            fill="x",
            padx=10,
            pady=8
        )

        self.project_details = tk.Label(
            selection_frame,
            text="No project selected",
            anchor="w",
            fg="#666666"
        )

        self.project_details.pack(
            fill="x",
            padx=10,
            pady=(0, 8)
        )

        # BUTTONS
        buttons = tk.Frame(
            main
        )

        buttons.pack(
            fill="x",
            pady=5
        )

        ttk.Button(
            buttons,
            text="Launch",
            command=self.launch
        ).pack(
            side="left",
            padx=5
        )
        ttk.Button(
            buttons,
            text="Build",
            command=self.build_project
        ).pack(
            side="left",
            padx=5
        )
        ttk.Button(
            buttons,
            text="Download / Install",
            command=self.install
        ).pack(
            side="left",
            padx=5
        )
        ttk.Button(
            buttons,
            text="Release",
            command=self.download_release
        ).pack(
            side="left",
            padx=5
        )

        ttk.Button(
            buttons,
            text="Open Projects Folder",
            command=self.open_folder
        ).pack(
            side="left",
            padx=5
        )

        ttk.Button(
            buttons,
            text="Open GitHub",
            command=self.open_github
        ).pack(
            side="left",
            padx=5
        )

        # CONSOLE
        console_frame = tk.LabelFrame(
            main,
            text="PortWatch Console"
        )

        console_frame.pack(
            fill="both",
            expand=True,
            pady=10
        )

        self.console = ScrolledText(
            console_frame,
            height=10,
            bg="#101010",
            fg="#00ff88",
            insertbackground="white",
            font=("Consolas", 9),
            wrap="word"
        )

        self.console.pack(
            fill="both",
            expand=True,
            padx=5,
            pady=5
        )

        self.console.configure(
            state="disabled"
        )

        # LAUNCH PLAYLIST TAB
        playlist_page = tk.Frame(
            self.notebook
        )

        self.notebook.add(
            playlist_page,
            text="Launch Playlist"
        )

        playlist_frame = tk.LabelFrame(
            playlist_page,
            text=f"Launch Playlist ({LAUNCH_FILE.name})",
            font=("Arial", 11, "bold")
        )

        playlist_frame.pack(
            fill="both",
            expand=True,
            padx=5,
            pady=5
        )

        self.playlist_tree = ttk.Treeview(
            playlist_frame,
            columns=(
                "project",
                "file",
                "args"
            ),
            show="headings",
            height=14,
            selectmode="browse"
        )

        self.playlist_tree.heading(
            "project",
            text="Project"
        )

        self.playlist_tree.heading(
            "file",
            text="Launch file (.exe)"
        )

        self.playlist_tree.heading(
            "args",
            text="Arguments"
        )

        self.playlist_tree.column(
            "project",
            width=240
        )

        self.playlist_tree.column(
            "file",
            width=420
        )

        self.playlist_tree.column(
            "args",
            width=300
        )

        playlist_scrollbar = ttk.Scrollbar(
            playlist_frame,
            orient="vertical",
            command=self.playlist_tree.yview
        )

        self.playlist_tree.configure(
            yscrollcommand=playlist_scrollbar.set
        )

        self.playlist_tree.pack(
            side="left",
            fill="both",
            expand=True
        )

        playlist_scrollbar.pack(
            side="right",
            fill="y"
        )

        self.playlist_tree.bind(
            "<<TreeviewSelect>>",
            self.on_playlist_select
        )

        self.playlist_tree.bind(
            "<Double-1>",
            lambda event: self.playlist_launch_selected()
        )

        self.playlist_details = tk.Label(
            playlist_page,
            text="No launch selected",
            anchor="w",
            fg="#666666"
        )

        self.playlist_details.pack(
            fill="x",
            padx=10,
            pady=4
        )

        playlist_buttons = tk.Frame(
            playlist_page
        )

        playlist_buttons.pack(
            fill="x",
            pady=5
        )

        ttk.Button(
            playlist_buttons,
            text="Open File...",
            command=self.playlist_open_file
        ).pack(
            side="left",
            padx=5
        )

        ttk.Button(
            playlist_buttons,
            text="Edit Arguments...",
            command=self.playlist_edit_args
        ).pack(
            side="left",
            padx=5
        )

        ttk.Button(
            playlist_buttons,
            text="Remove",
            command=self.playlist_remove
        ).pack(
            side="left",
            padx=5
        )

        ttk.Button(
            playlist_buttons,
            text="Launch",
            command=self.playlist_launch_selected
        ).pack(
            side="left",
            padx=5
        )

        ttk.Button(
            playlist_buttons,
            text="Rescan target/release",
            command=self.playlist_rescan
        ).pack(
            side="left",
            padx=5
        )

        ttk.Button(
            playlist_buttons,
            text="Release",
            command=self.download_release_for_playlist
        ).pack(
            side="left",
            padx=5
        )

        self.refresh_launch_playlist_tree()

        # STATUS BAR
        self.status = tk.Label(
            self.root,
            text="Ready",
            anchor="w",
            bg="#222222",
            fg="#00df8b",
            padx=10
        )

        self.status.pack(
            fill="x",
            side="bottom"
        )

    # ========================================================
    # CONSOLE
    # ========================================================

    def log(self, text):

        timestamp = time.strftime(
            "%H:%M:%S"
        )

        self.root.after(
            0,
            lambda: self._write_log(
                f"[{timestamp}] [PortWatch] {text}"
            )
        )

    def _write_log(self, text):

        self.console.configure(
            state="normal"
        )

        self.console.insert(
            tk.END,
            text + "\n"
        )

        self.console.see(
            tk.END
        )

        self.console.configure(
            state="disabled"
        )

    def set_status(self, text):

        self.root.after(
            0,
            lambda: self.status.config(
                text=text
            )
        )

    # ========================================================
    # JSON CONFIGURATION
    # ========================================================

    def load_config(self):

        if not CONFIG_FILE.exists():

            self.configurations = {}

            self.log_startup_message(
                "No previous configuration found."
            )

            return

        try:

            with open(
                CONFIG_FILE,
                "r",
                encoding="utf-8"
            ) as file:

                data = json.load(file)

            if isinstance(data, dict):

                self.configurations = data

            else:

                self.configurations = {}

        except Exception as error:

            self.configurations = {}

            print(
                "Configuration loading error:",
                error
            )

    def log_startup_message(self, message):

        print(
            "[PortWatch]",
            message
        )

    def save_config(self):

        temporary = CONFIG_FILE.with_suffix(
            ".tmp"
        )

        with open(
            temporary,
            "w",
            encoding="utf-8"
        ) as file:

            json.dump(
                self.configurations,
                file,
                indent=4,
                ensure_ascii=False
            )

        temporary.replace(
            CONFIG_FILE
        )

    # ========================================================
    # LAUNCH PLAYLIST (portwatch_launch.json)
    # ========================================================

    def load_launch_playlist(self):

        self.launch_playlist = {}

        if not LAUNCH_FILE.exists():
            return

        try:

            with open(
                LAUNCH_FILE,
                "r",
                encoding="utf-8"
            ) as file:

                data = json.load(file)

            if isinstance(data, dict):

                self.launch_playlist = data

        except Exception as error:

            self.launch_playlist = {}
            print(f"Launch playlist loading error: {error}")

    def save_launch_playlist(self):

        temporary = LAUNCH_FILE.with_suffix(
            ".tmp"
        )

        with open(
            temporary,
            "w",
            encoding="utf-8"
        ) as file:

            json.dump(
                self.launch_playlist,
                file,
                indent=4,
                ensure_ascii=False
            )

        temporary.replace(
            LAUNCH_FILE
        )

    def find_release_exes(self, project_path):

        release = Path(project_path) / "target" / "release"

        if not release.is_dir():
            return []

        exes = []

        for item in sorted(
            release.iterdir(),
            key=lambda p: p.name.lower()
        ):

            if not item.is_file():
                continue

            if os.name == "nt":

                if item.suffix.lower() == ".exe":
                    exes.append(item)

            else:

                if item.suffix.lower() in {
                    ".d", ".pdb", ".rlib", ".rmeta",
                    ".exp", ".lib", ".dll", ".so", ".a"
                }:
                    continue

                if os.access(item, os.X_OK):
                    exes.append(item)

        return exes

    def register_launch(self, key, title, project_path, exe_path, source="manual"):

        existing = self.launch_playlist.get(key) or {}

        new_entry = {

            "key": key,

            "title": title or key,

            "path": str(exe_path),

            "project_path": str(
                project_path or Path(exe_path).parent
            ),

            "source": source

        }

        if existing.get("args"):
            new_entry["args"] = existing["args"]

        self.launch_playlist[key] = new_entry

        try:
            self.save_launch_playlist()
        except Exception as error:
            self.log(f"Cannot save launch playlist: {error}")

        if hasattr(self, "playlist_tree"):
            self.refresh_launch_playlist_tree(
                select_key=key
            )

        self.log(f"Launch playlist: {key} -> {exe_path}")

    def _parse_args_text(self, text):

        tokens = []

        for match in re.finditer(
            r'"([^"]+)"|(\S+)',
            text or ""
        ):

            tokens.append(
                match.group(1)
                if match.group(1) is not None
                else match.group(2)
            )

        return tokens

    def _entry_args(self, entry):

        args = (entry or {}).get("args")

        if isinstance(args, list):
            return [
                str(arg) for arg in args if str(arg)
            ]

        if args:
            return self._parse_args_text(str(args))

        return []

    def _is_cli_launcher(self, exe_path):

        return Path(
            exe_path or ""
        ).stem.lower() in {
            "vodka",
            "larp"
        }

    def _split_stored_args(self, args):

        for index, arg in enumerate(args):

            if arg.lower().endswith(".exe"):
                return args[:index], arg, args[index + 1:]

        return list(args), "", []

    def ensure_launch_args(self, key):

        entry = self.launch_playlist.get(key)

        if not entry:
            return None

        args = self._entry_args(entry)

        if args:
            return args

        if not self._is_cli_launcher(entry.get("path", "")):
            return []

        if not self.edit_launch_args_dialog(key):
            return None

        return self._entry_args(
            self.launch_playlist.get(key)
        )

    def edit_launch_args_dialog(self, key):

        entry = self.launch_playlist.get(key)

        if not entry:
            return False

        exe = entry.get("path", "")

        is_cli = self._is_cli_launcher(exe)

        prefix, game, extra = self._split_stored_args(
            self._entry_args(entry)
        )

        if is_cli and not prefix:
            prefix = ["run"]

        if is_cli and not extra:
            extra = [
                "--execute",
                "--console",
                "series-s"
            ]

        if not game and is_cli:

            env_dir = os.environ.get(
                "LARP_GAME_DIR", ""
            )

            if env_dir:

                candidate = (
                    Path(env_dir)
                    / "game_scarlett_master.exe"
                )

                if candidate.is_file():
                    game = str(candidate)

        dialog = tk.Toplevel(self.root)

        dialog.title("Edit launch arguments")
        dialog.transient(self.root)
        dialog.grab_set()

        tk.Label(
            dialog,
            text=(
                f"{key}\n{exe}\n\n"
                + (
                    "vodka/larp needs a subcommand, e.g.:\n"
                    "run <game>.exe --execute --console series-s"
                    if is_cli
                    else
                    "Optional arguments passed to the executable."
                )
            ),
            anchor="w",
            justify="left"
        ).pack(
            padx=12,
            pady=(10, 8)
        )

        frame = ttk.Frame(dialog)
        frame.pack(
            fill="x",
            padx=12
        )

        tk.Label(
            frame,
            text="Prefix:"
        ).grid(
            row=0, column=0, sticky="w", pady=3
        )

        prefix_var = tk.StringVar(
            value=" ".join(prefix)
        )

        ttk.Entry(
            frame,
            textvariable=prefix_var,
            width=72
        ).grid(
            row=0, column=1, sticky="we", pady=3
        )

        tk.Label(
            frame,
            text="Game / title file:"
        ).grid(
            row=1, column=0, sticky="w", pady=3
        )

        game_var = tk.StringVar(value=game)

        ttk.Entry(
            frame,
            textvariable=game_var,
            width=72
        ).grid(
            row=1, column=1, sticky="we", pady=3
        )

        def browse_game():

            current = game_var.get().strip()

            if current and Path(current).parent.is_dir():
                initialdir = str(Path(current).parent)
            else:
                initialdir = os.environ.get(
                    "LARP_GAME_DIR"
                ) or None

            chosen = filedialog.askopenfilename(
                parent=dialog,
                title="Select game executable",
                initialdir=initialdir,
                filetypes=[
                    ("Executable", "*.exe"),
                    ("All files", "*.*")
                ]
            )

            if chosen:
                game_var.set(chosen)

        ttk.Button(
            frame,
            text="Browse...",
            command=browse_game
        ).grid(
            row=1, column=2, padx=(6, 0)
        )

        tk.Label(
            frame,
            text="Extra arguments:"
        ).grid(
            row=2, column=0, sticky="w", pady=3
        )

        extra_var = tk.StringVar(
            value=" ".join(extra)
        )

        ttk.Entry(
            frame,
            textvariable=extra_var,
            width=72
        ).grid(
            row=2, column=1, sticky="we", pady=3
        )

        frame.columnconfigure(1, weight=1)

        if is_cli:

            def apply_preset():
                prefix_var.set("run")
                extra_var.set(
                    "--execute --console series-s"
                )

            ttk.Button(
                frame,
                text=(
                    "Vodka preset: run <game> "
                    "--execute --console series-s"
                ),
                command=apply_preset
            ).grid(
                row=3, column=1, sticky="w", pady=(6, 0)
            )

        result = {"saved": False}

        def save(clear=False):

            current = self.launch_playlist.get(key)

            if current is None:
                dialog.destroy()
                return

            if clear:

                current.pop("args", None)

            else:

                new_args = self._parse_args_text(
                    prefix_var.get()
                )

                if game_var.get().strip():
                    new_args.append(
                        game_var.get().strip()
                    )

                new_args += self._parse_args_text(
                    extra_var.get()
                )

                if new_args:
                    current["args"] = new_args
                else:
                    current.pop("args", None)

            try:
                self.save_launch_playlist()
            except Exception as error:
                self.log(
                    f"Cannot save launch playlist: {error}"
                )

            if hasattr(self, "playlist_tree"):
                self.refresh_launch_playlist_tree(
                    select_key=key
                )

            self.log(
                f"Launch arguments saved for {key}: "
                f"{current.get('args', [])}"
            )

            result["saved"] = True
            dialog.destroy()

        buttons = tk.Frame(dialog)
        buttons.pack(
            fill="x",
            padx=12,
            pady=(10, 12)
        )

        ttk.Button(
            buttons,
            text="Save",
            command=lambda: save(False)
        ).pack(
            side="left",
            padx=5
        )

        ttk.Button(
            buttons,
            text="Clear",
            command=lambda: save(True)
        ).pack(
            side="left",
            padx=5
        )

        ttk.Button(
            buttons,
            text="Cancel",
            command=dialog.destroy
        ).pack(
            side="left",
            padx=5
        )

        dialog.wait_window()

        return result["saved"]

    def playlist_edit_args(self):

        key = self.get_selected_playlist_key()

        if not key or key not in self.launch_playlist:

            messagebox.showwarning(
                "Launch Playlist",
                "Select a launch first."
            )
            return

        self.edit_launch_args_dialog(key)

        self.on_playlist_select()

    def refresh_launch_playlist_tree(self, select_key=None):

        tree = getattr(self, "playlist_tree", None)

        if tree is None:
            return

        tree.delete(
            *tree.get_children()
        )

        for key in sorted(self.launch_playlist):

            entry = self.launch_playlist.get(key) or {}

            exe = entry.get("path", "")

            exists = bool(exe) and Path(exe).is_file()

            shown = exe if exists else f"{exe} (missing)"

            args_text = " ".join(
                self._entry_args(entry)
            )

            tree.insert(
                "",
                "end",
                iid=key,
                values=(
                    key,
                    shown,
                    args_text
                )
            )

        if select_key and tree.exists(select_key):

            tree.selection_set(select_key)
            tree.see(select_key)

    def get_selected_playlist_key(self):

        tree = getattr(self, "playlist_tree", None)

        if tree is None:
            return None

        selection = tree.selection()

        return selection[0] if selection else None

    def on_playlist_select(self, event=None):

        key = self.get_selected_playlist_key()

        if not key or key not in self.launch_playlist:

            self.playlist_details.config(
                text="No launch selected"
            )
            return

        entry = self.launch_playlist[key]

        exe = entry.get("path", "")

        status = "OK" if exe and Path(exe).is_file() else "missing file"

        self.playlist_details.config(
            text=(
                f"{key}  |  {exe}  |  {status}  |  "
                f"args: {' '.join(self._entry_args(entry))}  |  "
                f"source: {entry.get('source', '')}"
            )
        )

    def download_release(self, key=None, title=None):

        if not key:

            repo = self.get_selected()

            if not repo:

                messagebox.showwarning(
                    "Release",
                    "Select a project first."
                )
                return

            key = repo["key"]
            title = repo.get("title") or key
            owner = repo.get("owner", "")
            name = repo.get("name", "")

        else:

            if "/" in key:
                owner, _, name = key.partition("/")
            else:
                owner, name = "", key

            title = title or key

        if not owner or not name:

            messagebox.showwarning(
                "Release",
                f"Invalid repository key: {key}"
            )
            return

        configuration = self.configurations.get(
            key, {}
        )

        project_dir = configuration.get("path") or str(
            PROJECTS_DIR / f"{owner}_{name}"
        )

        threading.Thread(
            target=self._fetch_release_worker,
            args=(
                key,
                title,
                owner,
                name,
                project_dir
            ),
            daemon=True
        ).start()

    def download_release_for_playlist(self):

        key = self.get_selected_playlist_key()

        if not key or key not in self.launch_playlist:

            messagebox.showwarning(
                "Release",
                "Select a launch in this tab first."
            )
            return

        entry = self.launch_playlist[key]

        self.download_release(
            key,
            entry.get("title") or key
        )

    def _fetch_release_worker(
        self, key, title, owner, name, project_dir
    ):

        try:

            self.log(
                f"Checking latest release for {key}..."
            )

            data = fetch_json(
                f"https://api.github.com/repos/"
                f"{owner}/{name}/releases/latest"
            )

            asset = select_release_asset(data)

            if not asset:

                names = ", ".join(
                    str(item.get("name", ""))
                    for item in (data.get("assets") or [])
                    if isinstance(item, dict)
                ) or "none"

                self.log(
                    f"No Windows .zip asset in the latest "
                    f"release of {key}. Assets: {names}"
                )

                self.root.after(
                    0,
                    lambda: messagebox.showwarning(
                        "Release",
                        f"No Windows .zip asset found in the "
                        f"latest release of {key}.\n\n"
                        f"Assets: {names}"
                    )
                )
                return

            tag = data.get("tag_name") or ""

            def confirm():

                size_mb = (
                    asset.get("size") or 0
                ) / 1_000_000

                answer = messagebox.askyesno(
                    "Release",
                    f"Latest release of {key}: {tag}\n\n"
                    f"{asset.get('name')} ({size_mb:.1f} MB)\n\n"
                    f"Download and extract to:\n"
                    f"{Path(project_dir) / 'release'} ?"
                )

                if not answer:

                    self.log(
                        f"Release download cancelled for {key}."
                    )
                    return

                threading.Thread(
                    target=self.download_release_worker,
                    args=(
                        key,
                        title,
                        owner,
                        name,
                        project_dir,
                        asset
                    ),
                    daemon=True
                ).start()

            self.root.after(0, confirm)

        except Exception as error:

            self.log(f"RELEASE ERROR for {key}: {error}")

            self.root.after(
                0,
                lambda: messagebox.showerror(
                    "Release",
                    f"Could not fetch the latest release "
                    f"of {key}:\n{error}"
                )
            )

    def download_release_worker(
        self, key, title, owner, name, project_dir, asset
    ):

        try:

            project_dir = Path(project_dir)
            dest_dir = project_dir / "release"
            download_dir = project_dir / "downloads"

            download_dir.mkdir(
                parents=True,
                exist_ok=True
            )

            zip_path = download_dir / asset.get(
                "name", "release.zip"
            )
            url = asset.get("browser_download_url")
            expected = asset.get("size") or 0

            if (
                zip_path.is_file()
                and expected
                and zip_path.stat().st_size == expected
            ):

                self.log(
                    f"Release zip already downloaded: {zip_path}"
                )

            else:

                self.log(
                    f"Downloading {asset.get('name')}..."
                )

                self.set_status(
                    f"Downloading release {key}..."
                )

                request = Request(
                    url,
                    headers={
                        "User-Agent": (
                            "PortWatch-GitHub-Launcher/2.0"
                        ),
                        "Accept": "application/octet-stream"
                    }
                )

                downloaded = 0
                last_percent = -1

                with urlopen(
                    request, timeout=120
                ) as response:

                    total = expected or int(
                        response.headers.get(
                            "Content-Length"
                        ) or 0
                    )

                    with open(zip_path, "wb") as file:

                        while True:

                            chunk = response.read(262144)

                            if not chunk:
                                break

                            file.write(chunk)
                            downloaded += len(chunk)

                            if total:

                                percent = int(
                                    downloaded * 100 / total
                                )

                                if percent >= last_percent + 10:
                                    last_percent = percent
                                    self.log(
                                        f"Downloading "
                                        f"{asset.get('name')}: "
                                        f"{percent}%"
                                    )

                self.log(
                    f"Downloaded {zip_path} "
                    f"({downloaded / 1_000_000:.1f} MB)"
                )

            dest_dir.mkdir(
                parents=True,
                exist_ok=True
            )

            self.log(
                f"Extracting release to {dest_dir}..."
            )

            self.set_status(
                f"Extracting release {key}..."
            )

            dest_resolved = dest_dir.resolve()
            count = 0

            with zipfile.ZipFile(zip_path) as archive:

                for info in archive.infolist():

                    target = dest_dir / info.filename

                    try:
                        target.resolve().relative_to(
                            dest_resolved
                        )
                    except ValueError:

                        self.log(
                            "Skipped unsafe zip entry: "
                            f"{info.filename}"
                        )
                        continue

                    archive.extract(info, dest_dir)
                    count += 1

            self.log(
                f"Extracted {count} files to {dest_dir}"
            )

            exe = find_extracted_exe(dest_dir, name)

            self.root.after(
                0,
                lambda: self.finish_release_download(
                    key,
                    title,
                    dest_dir,
                    exe
                )
            )

        except Exception as error:

            self.log(f"RELEASE ERROR for {key}: {error}")

            self.root.after(
                0,
                lambda: messagebox.showerror(
                    "Release",
                    f"Release download failed for {key}:\n{error}"
                )
            )

    def finish_release_download(
        self, key, title, dest_dir, exe
    ):

        self.set_status(f"Release ready: {key}")

        if exe:

            if "launcher" in Path(exe).stem.lower():

                entry = self.launch_playlist.get(key)

                if entry:
                    entry.pop("args", None)

            self.register_launch(
                key,
                title,
                dest_dir,
                exe,
                source="release-zip"
            )

            if self._is_cli_launcher(exe):
                self.ensure_launch_args(key)

            messagebox.showinfo(
                "Release",
                f"Release downloaded and extracted to:\n"
                f"{dest_dir}\n\n"
                f"Launch file registered in the playlist:\n{exe}"
            )

        else:

            messagebox.showinfo(
                "Release",
                f"Release extracted to:\n{dest_dir}\n\n"
                "No main .exe found at the top level.\n"
                "Use the Launch Playlist tab > "
                "Open File... to select it."
            )

    def playlist_rescan(self):

        found = 0

        for key, configuration in list(
            self.configurations.items()
        ):

            project_path = Path(
                configuration.get("path", "")
            )

            exes = self.find_release_exes(project_path)

            if len(exes) == 1:

                current = (
                    self.launch_playlist.get(key) or {}
                ).get("path")

                if current != str(exes[0]):

                    self.register_launch(
                        key,
                        configuration.get("title") or key,
                        project_path,
                        exes[0],
                        source="target/release"
                    )
                    found += 1

            elif len(exes) > 1:

                self.log(
                    f"{key}: {len(exes)} executables in "
                    "target/release — use Launch or Open File "
                    "to choose one."
                )

        try:
            self.save_launch_playlist()
        except Exception as error:
            self.log(f"Cannot save launch playlist: {error}")

        self.refresh_launch_playlist_tree()

        self.log(
            f"Launch playlist rescan: {found} added/updated, "
            f"{len(self.launch_playlist)} total."
        )

        self.set_status(
            f"Launch playlist: {len(self.launch_playlist)} entries."
        )

    def playlist_open_file(self):

        key = self.get_selected_playlist_key()

        if key and key in self.launch_playlist:

            entry = self.launch_playlist[key]

            title = entry.get("title") or key

            project_path = entry.get("project_path") or ""

            initialdir = str(
                Path(entry.get("path", "")).parent
            ) if entry.get("path") else project_path

        else:

            repo = self.get_selected()

            if not repo:

                messagebox.showwarning(
                    "Launch Playlist",
                    "Select a launch in this tab, or a project "
                    "in Playable Ranking first."
                )
                return

            key = repo["key"]
            title = repo.get("title") or key

            configuration = self.configurations.get(
                key, {}
            )

            project_path = configuration.get("path", "")

            initialdir = project_path

            if project_path:

                release_dir = (
                    Path(project_path) / "target" / "release"
                )

                if release_dir.is_dir():
                    initialdir = str(release_dir)

        chosen = filedialog.askopenfilename(
            title="Select launch file",
            initialdir=initialdir or None,
            filetypes=[
                ("Executable", "*.exe"),
                ("All files", "*.*")
            ]
        )

        if not chosen:
            return

        self.register_launch(
            key,
            title,
            project_path or Path(chosen).parent,
            Path(chosen),
            source="manual"
        )

        self.playlist_details.config(
            text=f"{key}  |  {chosen}  |  OK  |  source: manual"
        )

    def playlist_remove(self):

        key = self.get_selected_playlist_key()

        if not key or key not in self.launch_playlist:

            messagebox.showwarning(
                "Launch Playlist",
                "Select a launch to remove."
            )
            return

        answer = messagebox.askyesno(
            "Remove launch",
            f"Remove {key} from the launch playlist?"
        )

        if not answer:
            return

        del self.launch_playlist[key]

        try:
            self.save_launch_playlist()
        except Exception as error:
            self.log(f"Cannot save launch playlist: {error}")

        self.refresh_launch_playlist_tree()

        self.playlist_details.config(
            text="No launch selected"
        )

        self.log(f"Launch removed from playlist: {key}")
        self.set_status("Launch removed from playlist.")

    def choose_exe_dialog(self, exes):

        dialog = tk.Toplevel(self.root)

        dialog.title("Choose launch executable")
        dialog.transient(self.root)
        dialog.grab_set()

        tk.Label(
            dialog,
            text=(
                "Several executables were found in "
                "target/release.\nCheck the one to launch:"
            ),
            anchor="w",
            justify="left"
        ).pack(
            padx=12,
            pady=(10, 6)
        )

        variables = []

        def on_toggle(changed):

            if changed.get():
                for variable in variables:
                    if variable is not changed:
                        variable.set(False)

        for index, exe in enumerate(exes):

            variable = tk.BooleanVar(
                value=(index == 0)
            )
            variables.append(variable)

            ttk.Checkbutton(
                dialog,
                text=f"{exe.name}  —  {exe}",
                variable=variable,
                command=lambda v=variable: on_toggle(v)
            ).pack(
                anchor="w",
                padx=12,
                pady=3
            )

        result = {"choice": None}

        def confirm():

            chosen = [
                exes[index]
                for index, variable in enumerate(variables)
                if variable.get()
            ]

            if len(chosen) != 1:

                messagebox.showwarning(
                    "Launch",
                    "Check exactly one executable.",
                    parent=dialog
                )
                return

            result["choice"] = chosen[0]
            dialog.destroy()

        buttons = tk.Frame(dialog)
        buttons.pack(
            fill="x",
            padx=12,
            pady=(8, 12)
        )

        ttk.Button(
            buttons,
            text="OK",
            command=confirm
        ).pack(
            side="left",
            padx=5
        )

        ttk.Button(
            buttons,
            text="Cancel",
            command=dialog.destroy
        ).pack(
            side="left",
            padx=5
        )

        dialog.wait_window()

        return result["choice"]

    def resolve_launch_command(self, repo, configuration):

        """Return (command, cwd) for Launch. UI thread only."""

        key = repo["key"]

        project_path = (
            Path(configuration.get("path"))
            if configuration and configuration.get("path")
            else None
        )

        entry = self.launch_playlist.get(key)

        if entry and entry.get("path") and Path(
            entry["path"]
        ).is_file():

            cwd = Path(
                entry.get("project_path")
                or (
                    project_path
                    or Path(entry["path"]).parent
                )
            )

            args = self.ensure_launch_args(key)

            if args is None:
                return None, None

            return [entry["path"]] + args, cwd

        if entry:
            self.log(
                f"Playlist file missing for {key}: "
                f"{entry.get('path')} — rescanning target/release..."
            )

        if project_path:

            exes = self.find_release_exes(project_path)

            if len(exes) == 1:

                self.register_launch(
                    key,
                    repo.get("title")
                    or configuration.get("title")
                    or key,
                    project_path,
                    exes[0],
                    source="target/release"
                )

                args = self.ensure_launch_args(key)

                if args is None:
                    return None, None

                return [str(exes[0])] + args, project_path

            if len(exes) > 1:

                chosen = self.choose_exe_dialog(exes)

                if not chosen:
                    return None, None

                self.register_launch(
                    key,
                    repo.get("title")
                    or configuration.get("title")
                    or key,
                    project_path,
                    chosen,
                    source="target/release"
                )

                args = self.ensure_launch_args(key)

                if args is None:
                    return None, None

                return [str(chosen)] + args, project_path

        command = (
            configuration.get("launch_command", [])
            if configuration else []
        )

        return (
            list(command) if command else None
        ), project_path

    def scan_and_register_build_exes(self, repo, project_path):

        """UI thread helper called after a successful build."""

        exes = self.find_release_exes(project_path)

        if len(exes) == 1:

            self.register_launch(
                repo["key"],
                repo.get("title") or repo["key"],
                project_path,
                exes[0],
                source="target/release"
            )
            return

        if len(exes) > 1:

            self.log(
                f"{repo['key']}: {len(exes)} executables in "
                "target/release — choose the launch executable."
            )

            chosen = self.choose_exe_dialog(exes)

            if chosen:
                self.register_launch(
                    repo["key"],
                    repo.get("title") or repo["key"],
                    project_path,
                    chosen,
                    source="target/release"
                )
            return

        self.log(
            f"No executable found in target/release for {repo['key']}."
        )

    def playlist_launch_selected(self):

        key = self.get_selected_playlist_key()

        if not key or key not in self.launch_playlist:

            messagebox.showwarning(
                "Launch Playlist",
                "Select a launch first."
            )
            return

        entry = self.launch_playlist[key]

        exe = entry.get("path", "")

        if not exe or not Path(exe).is_file():

            messagebox.showwarning(
                "Launch Playlist",
                f"Launch file not found:\n{exe}\n\n"
                "Use Open File... to select it again."
            )
            return

        cwd = Path(
            entry.get("project_path") or Path(exe).parent
        )

        args = self.ensure_launch_args(key)

        if args is None:
            return

        threading.Thread(
            target=self.launch_worker,
            args=(
                {
                    "key": key,
                    "title": entry.get("title") or key
                },
                [exe] + args,
                cwd
            ),
            daemon=True
        ).start()

    # ========================================================
    # REFRESH RANKING
    # ========================================================

    def refresh(self):

        if self.loading:
            return

        self.loading = True

        self.tree.delete(
            *self.tree.get_children()
        )

        self.repositories.clear()

        self.images.clear()

        self.selected_repository = None

        self.info.config(
            text="Loading PortWatch ranking..."
        )

        self.project_details.config(
            text="Please wait..."
        )

        self.log(
            "Refreshing Playable ranking..."
        )

        self.set_status(
            "Loading ranking..."
        )

        threading.Thread(
            target=self.fetch_repositories,
            daemon=True
        ).start()

    # ========================================================
    # REPOSITORY SELECTION
    # ========================================================

    def get_selected(self):

        selection = self.tree.selection()

        if not selection:
            return None

        return self.repositories.get(
            selection[0]
        )

    def on_select(self, event=None):

        repo = self.get_selected()

        if not repo:
            return

        self.selected_repository = repo

        self.info.config(
            text=(
                f'{repo["rank"]}. '
                f'{repo["title"]}'
            )
        )

        self.project_details.config(
            text=(
                f'{repo["owner"]}/{repo["name"]}  |  '
                f'Playable: {repo.get("score", "N/A")}% {repo.get("status", "Playable")}  |  '
                f'GitHub: {repo["url"]}'
            )
        )

        self.log(
            "Selected: "
            + repo["owner"]
            + "/"
            + repo["name"]
        )

    # ========================================================
    # OPEN GITHUB
    # ========================================================

    def open_github(self):

        repo = self.get_selected()

        if not repo:

            messagebox.showwarning(
                "GitHub",
                "Select a repository first."
            )

            return

        webbrowser.open_new_tab(
            repo["url"]
        )

        self.log(
            "Opening GitHub: " + repo["url"]
        )

    # ========================================================
    # AVATAR DISPLAY
    # ========================================================

    # ========================================================
    # AVATAR DISPLAY
    # ========================================================

    def _ensure_pillow(self):

        """Vérifie que Pillow est disponible, essaie de l'installer sinon."""

        try:

            from PIL import Image  # noqa: F401

            return True

        except Exception:

            pass

        self.log("Pillow manquant, tentative d'installation automatique...")

        try:

            import subprocess

            import sys

            subprocess.run(

                [sys.executable, "-m", "pip", "install", "--quiet", "Pillow"],

                check=False,

                timeout=120

            )

        except Exception as error:

            self.log(f"Impossible d'installer Pillow: {error}")

            return False

        try:

            from PIL import Image  # noqa: F401

            self.log("Pillow installé avec succès.")

            return True

        except Exception:

            self.log("Pillow toujours indisponible après installation.")

            return False

    def load_avatar(self, key, url):

        try:

            data = fetch_image(url)

            if not self._ensure_pillow():

                self.log(f"Avatar ignoré pour {key} (Pillow requis).")

                return

            from PIL import Image

            import io

            import base64

            img = Image.open(io.BytesIO(data))

            if img.mode not in ("RGB", "RGBA"):

                img = img.convert("RGBA")

            w, h = img.size

            if w > 64 or h > 64:

                img.thumbnail((64, 64))

            buf = io.BytesIO()

            img.save(buf, format="PNG")

            encoded = base64.b64encode(
                buf.getvalue()
            ).decode("ascii")

            self.root.after(
                0,
                lambda: self.show_avatar(
                    key,
                    encoded
                )
            )

        except Exception as error:

            self.log(
                f"Avatar unavailable for {key}: {error}"
            )

    def show_avatar(self, key, encoded):

        try:

            from PIL import Image, ImageTk

            import io

            import base64

            data = base64.b64decode(encoded)

            img = Image.open(io.BytesIO(data))

            photo = ImageTk.PhotoImage(img)

            self.images[key] = photo

            if self.tree.exists(key):

                self.tree.item(
                    key,
                    image=photo
                )

        except Exception as error:

            self.log(
                f"Avatar display failed for {key}: {error}"
            )

    # ========================================================
    # E-RANK COLORS
    # ========================================================

    def rank_color(self, rank):

        colors = {
            1: "#ffd700",
            2: "#c0c0c0",
            3: "#cd7f32",
            4: "#ff6b6b",
            5: "#ff8c42",
            6: "#ffa500",
            7: "#ffd740",
            8: "#00df8b",
            9: "#00e676",
            10: "#69f0ae",
            11: "#a7ffeb",
            12: "#b39ddb",
            13: "#9575cd",
            14: "#7e57c2",
            15: "#5e35b1",
        }

        return colors.get(rank, "#ffffff")


# ============================================================
# PORTWATCH PLAYABLE RANKING
# ============================================================

    def fetch_repositories(self):

        try:

            self.log("Discovering PortWatch projects...")

            discovered = discover_projects(self.log)

            self.log(
                f"Found {len(discovered)} Playable entries."
            )

            results = []

            seen = set()

            # IMPORTANT:
            # Keep the exact order found on PortWatch.
            # Do not sort by GitHub stars.

            for item in discovered:

                owner = item["owner"]

                name = item["name"]

                key = f"{owner}/{name}"

                if key.lower() in seen:
                    continue

                seen.add(key.lower())

                results.append({

                    "key": key,

                    "owner": owner,

                    "name": name,

                    "title": item.get(
                        "title",
                        name
                    ),

                    "url": (
                        f"https://github.com/{owner}/{name}"
                    ),

                    "avatar": (
                        f"https://github.com/{owner}.png?size=128"
                    ),

                    "score": re.sub(
                        r"[^\d.]",
                        "",
                        item.get("score", "N/A")
                    ) or "N/A",

                    "status": item.get(
                        "status",
                        "Playable"
                    ),

                    "stars": 0,

                    "branch": "main",

                    "description": "",

                    "project_type": "unknown"

                })

            # Sort by e-score descending: max playable % first.
            def _score_value(item):

                score = item.get("score", "N/A")

                if not score or score == "N/A":

                    return -1.0

                try:

                    return float(str(score).replace("%", "").strip())

                except (ValueError, TypeError):

                    return -1.0

            results.sort(
                key=_score_value,
                reverse=True
            )

            # Assign e-rank after sorting (max score = rank 1).

            for index, item in enumerate(results):

                item["rank"] = index + 1

            results = [

                {

                    "key": item["key"],

                    "owner": item["owner"],

                    "name": item["name"],

                    "title": item["title"],

                    "url": item["url"],

                    "avatar": item["avatar"],

                    "rank": item["rank"],

                    "score": item["score"],

                    "status": item["status"],

                    "stars": item["stars"],

                    "branch": item["branch"],

                    "description": item["description"],

                    "project_type": item["project_type"]

                }

                for item in results

            ]

            self.repositories = {

                repo["key"]: repo

                for repo in results

            }

            self.root.after(
                0,
                lambda: self.populate_repositories(
                    results
                )
            )

        except Exception as error:

            self.log(
                f"RANKING ERROR: {error}"
            )

            self.root.after(
                0,
                lambda: self.finish_loading_error()
            )


    # ============================================================
    # POPULATE TREEVIEW
    # ============================================================

    def populate_repositories(self, repositories):

        self.tree.delete(
            *self.tree.get_children()
        )

        for repo in repositories:

            key = repo["key"]

            rank = repo["rank"]

            score = repo.get("score", "N/A")

            status = repo.get("status", "Playable")

            if score and score != "N/A":
                playable_text = f"{score}% {status}"
            else:
                playable_text = "N/A"

            self.tree.insert(

                "",

                "end",

                iid=key,

                text="",

                values=(

                    str(rank),

                    repo["title"],

                    playable_text

                )

            )

            # Color e-rank like the PortWatch ladder.

            try:
                rank_num = int(rank)
            except (ValueError, TypeError):
                rank_num = 0

            if 1 <= rank_num <= 15:
                self.tree.tag_configure(f"erank-{rank_num}", foreground=self.rank_color(rank_num))
                self.tree.item(key, tags=(f"erank-{rank_num}",))

            # Load owner avatar asynchronously.

            threading.Thread(

                target=self.load_avatar,

                args=(
                    key,
                    repo["avatar"]
                ),

                daemon=True

            ).start()

        self.loading = False

        self.log(
            f"{len(repositories)} Playable projects loaded."
        )

        self.set_status(
            f"{len(repositories)} Playable repositories available."
        )


    # ============================================================
    # LOADING ERROR
    # ============================================================

    def finish_loading_error(self):

        self.loading = False

        self.info.config(
            text="Unable to load PortWatch ranking."
        )

        self.project_details.config(
            text="Check your internet connection or website availability."
        )

        self.set_status(
            "Ranking loading failed."
        )


    # ============================================================
    # DOWNLOAD / INSTALL
    # ============================================================

    def install(self):

        repo = self.get_selected()

        if not repo:

            messagebox.showwarning(
                "Download / Install",
                "Select a repository first."
            )

            return

        destination = (
            PROJECTS_DIR /
            f'{repo["owner"]}_{repo["name"]}'
        )

        if destination.exists():

            answer = messagebox.askyesno(
                "Project already exists",
                "This repository is already downloaded.\n\n"
                "Do you want to update it?"
            )

            if not answer:
                return

        else:

            answer = messagebox.askyesno(
                "Download / Install",
                f'Download {repo["key"]}?\n\n'
                f"Destination:\n{destination}\n\n"
                "Git clone --recursive will be used."
            )

            if not answer:
                return

        threading.Thread(

            target=self.download_repository,

            args=(repo,),

            daemon=True

        ).start()


    # ============================================================
    # DOWNLOAD REPOSITORY
    # ============================================================

    def download_repository(self, repo):

        import subprocess

        owner = repo["owner"]

        name = repo["name"]

        key = repo["key"]

        destination = (
            PROJECTS_DIR /
            f"{owner}_{name}"
        )

        try:

            self.log("=" * 55)

            self.log(
                f"Starting download: {key}"
            )

            self.set_status(
                f"Downloading {key}..."
            )

            PROJECTS_DIR.mkdir(
                parents=True,
                exist_ok=True
            )

            git = self.find_git()

            if not git:

                raise RuntimeError(
                    "Git was not found. "
                    "Install Git for Windows and restart the application."
                )

            repository_url = repo["url"] + ".git"

            # Existing Git repository: update it.

            if (
                destination.exists()
                and (destination / ".git").exists()
            ):

                self.log(
                    "Existing repository detected."
                )

                self.log(
                    "Fetching latest changes..."
                )

                subprocess.run(

                    [
                        git,
                        "-C",
                        str(destination),
                        "fetch",
                        "--all",
                        "--prune"
                    ],

                    check=True,

                    timeout=600

                )

                subprocess.run(

                    [
                        git,
                        "-C",
                        str(destination),
                        "submodule",
                        "update",
                        "--init",
                        "--recursive"
                    ],

                    check=True,

                    timeout=600

                )

            else:

                if destination.exists():

                    raise RuntimeError(
                        "Destination exists but is not a Git repository. "
                        "Rename or remove the directory before cloning."
                    )

                self.log(
                    "Executing git clone --recursive..."
                )

                subprocess.run(

                    [
                        git,
                        "clone",
                        "--recursive",
                        repository_url,
                        str(destination)
                    ],

                    check=True,

                    timeout=1800

                )

            self.log(
                "Git download completed."
            )

            self.log(
                f"Repository location: {destination}"
            )

            # Detect project type.

            project_type = self.detect_project_type(
                destination
            )

            self.log(
                f"Project type: {project_type}"
            )

            # Get branch.

            branch = self.get_git_branch(
                destination,
                git
            )

            self.log(
                f"Git branch: {branch}"
            )

            # Generate configuration.

            configuration = {

                "url": repo["url"],

                "owner": owner,

                "name": name,

                "title": repo["title"],

                "path": str(destination.resolve()),

                "project_type": project_type,

                "build_steps": [],

                "launch_command": [],

                "branch": branch,

                "recursive_submodules": True

            }

            # Save configuration.

            self.configurations[key] = configuration

            self.save_config()

            self.log(
                "launch_config.json saved."
            )

            self.log(
                "Download and configuration completed."
            )

            self.root.after(

                0,

                lambda: messagebox.showinfo(

                    "Download complete",

                    f"Repository downloaded successfully.\n\n"
                    f"{destination}\n\n"
                    f"Project type: {project_type}\n\n"
                    "Next: configure and build the project."

                )

            )

            self.set_status(
                f"Downloaded: {key}"
            )

        except subprocess.CalledProcessError as error:

            self.log(
                f"GIT ERROR: {error}"
            )

            self.set_status(
                "Git operation failed."
            )

        except Exception as error:

            self.log(
                f"DOWNLOAD ERROR: {error}"
            )

            self.set_status(
                "Download failed."
            )


    # ============================================================
    # FIND GIT
    # ============================================================

    def find_git(self):

        import shutil

        candidates = [

            shutil.which("git"),

            r"C:\Program Files\Git\cmd\git.exe",

            r"C:\Program Files\Git\bin\git.exe",

            r"C:\Program Files (x86)\Git\cmd\git.exe"

        ]

        for candidate in candidates:

            if candidate and Path(candidate).is_file():

                self.log(
                    f"Git found: {candidate}"
                )

                return str(candidate)

        return None


    # ============================================================
    # GET CURRENT GIT BRANCH
    # ============================================================

    def get_git_branch(self, destination, git):

        import subprocess

        try:

            result = subprocess.run(

                [
                    git,
                    "-C",
                    str(destination),
                    "branch",
                    "--show-current"
                ],

                capture_output=True,

                text=True,

                check=True

            )

            branch = result.stdout.strip()

            return branch or "default"

        except Exception:

            return "default"


    # ============================================================
    # DETECT PROJECT TYPE
    # ============================================================

    def detect_project_type(self, path):

        path = Path(path)

        files = {

            item.name.lower()

            for item in path.iterdir()

            if item.is_file()

        }

        if "cargo.toml" in files:
            return "rust"

        if "package.json" in files:
            return "node"

        if "cmakelists.txt" in files:
            return "cmake"

        if "meson.build" in files:
            return "meson"

        if (
            "build.gradle" in files
            or "build.gradle.kts" in files
        ):
            return "gradle"

        if "pom.xml" in files:
            return "maven"

        if (
            "requirements.txt" in files
            or "pyproject.toml" in files
            or "setup.py" in files
        ):
            return "python"

        if "makefile" in files:
            return "make"

        if "go.mod" in files:
            return "go"

        if "dockerfile" in files:
            return "docker"

        if "visual studio" in files:
            return "visual_studio"

        return "unknown"


    # ============================================================
    # TOOL DETECTION
    # ============================================================

    def find_tool(self, tool):

        import shutil

        executable = shutil.which(tool)

        if executable:
            return executable

        if os.name == "nt":

            locations = {

                "git": [
                    r"C:\Program Files\Git\cmd\git.exe"
                ],

                "npm": [
                    r"C:\Program Files\nodejs\npm.cmd"
                ],

                "node": [
                    r"C:\Program Files\nodejs\node.exe"
                ],

                "cargo": [
                    str(Path.home() / ".cargo" / "bin" / "cargo.exe")
                ],

                "rustc": [
                    str(Path.home() / ".cargo" / "bin" / "rustc.exe")
                ],

                "python": [
                    sys.executable
                ]

            }

            for location in locations.get(tool, []):

                if Path(location).is_file():
                    return location

        return None


    # ============================================================
    # DETECT BUILD COMMANDS
    # ============================================================

    def configure_build(self, repo):

        path = Path(repo["path"])

        project_type = repo["project_type"]

        build_steps = []

        launch_command = []

        if project_type == "rust":

            if (path / "Cargo.toml").exists():

                build_steps = [
                    ["cargo", "build", "--release"]
                ]

                launch_command = [
                    "cargo", "run", "--release"
                ]

        elif project_type == "node":

            package_file = path / "package.json"

            if package_file.exists():

                try:

                    with open(
                        package_file,
                        "r",
                        encoding="utf-8"
                    ) as file:

                        package = json.load(file)

                    scripts = package.get(
                        "scripts",
                        {}
                    )

                    if "build" in scripts:

                        build_steps = [
                            ["npm", "run", "build"]
                        ]

                    elif "compile" in scripts:

                        build_steps = [
                            ["npm", "run", "compile"]
                        ]

                    if "start" in scripts:

                        launch_command = [
                            "npm", "run", "start"
                        ]

                    elif "dev" in scripts:

                        launch_command = [
                            "npm", "run", "dev"
                        ]

                except Exception as error:

                    self.log(
                        f"package.json error: {error}"
                    )

        elif project_type == "python":

            if (path / "requirements.txt").exists():

                build_steps = [
                    [
                        sys.executable,
                        "-m",
                        "pip",
                        "install",
                        "-r",
                        "requirements.txt"
                    ]
                ]

            if (path / "main.py").exists():

                launch_command = [
                    sys.executable,
                    "main.py"
                ]

            elif (path / "app.py").exists():

                launch_command = [
                    sys.executable,
                    "app.py"
                ]

        elif project_type == "cmake":

            build_steps = [
                [
                    "cmake",
                    "-S",
                    ".",
                    "-B",
                    "build"
                ],
                [
                    "cmake",
                    "--build",
                    "build",
                    "--config",
                    "Release"
                ]
            ]

        elif project_type == "go":

            build_steps = [
                ["go", "build", "./..."]
            ]

        elif project_type == "make":

            build_steps = [
                ["make"]
            ]

        elif project_type == "gradle":

            if os.name == "nt" and (path / "gradlew.bat").exists():

                build_steps = [
                    ["cmd", "/c", "gradlew.bat", "build"]
                ]

            elif (path / "gradlew").exists():

                build_steps = [
                    ["./gradlew", "build"]
                ]

        elif project_type == "maven":

            if os.name == "nt" and (path / "mvnw.cmd").exists():

                build_steps = [
                    ["cmd", "/c", "mvnw.cmd", "package"]
                ]

            else:

                build_steps = [
                    ["mvn", "package"]
                ]

        configuration = self.configurations.get(
            repo["key"],
            {}
        )

        configuration["build_steps"] = build_steps

        configuration["launch_command"] = launch_command

        self.configurations[repo["key"]] = configuration

        self.save_config()

        return configuration


    # ============================================================
    # BUILD SELECTED PROJECT
    # ============================================================

    def build_project(self):

        repo = self.get_selected()

        if not repo:

            messagebox.showwarning(
                "Build",
                "Select a project first."
            )

            return

        threading.Thread(

            target=self.build_worker,

            args=(repo,),

            daemon=True

        ).start()


    def build_worker(self, repo):

        import subprocess

        try:

            key = repo["key"]

            self.log("=" * 55)

            self.log(
                f"BUILD STARTED: {key}"
            )

            configuration = self.configurations.get(
                key
            )

            if not configuration:

                raise RuntimeError(
                    "Project configuration not found. "
                    "Download the repository first."
                )

            project_path = Path(
                configuration["path"]
            )

            if not project_path.exists():

                raise RuntimeError(
                    "Project directory does not exist."
                )

            configuration = self.configure_build(
                {
                    **repo,
                    **configuration
                }
            )

            steps = configuration.get(
                "build_steps",
                []
            )

            if not steps:

                self.log(
                    "No recognized build command."
                )

                self.log(
                    "Review the repository README before building."
                )

                return

            self.set_status(
                f"Building {key}..."
            )

            for command in steps:

                executable = self.find_tool(
                    command[0]
                )

                if not executable:

                    raise RuntimeError(
                        f"Required tool not found: {command[0]}"
                    )

                actual_command = [
                    executable
                ] + command[1:]

                self.log(
                    "Executing: "
                    + " ".join(command)
                )

                result = subprocess.run(

                    actual_command,

                    cwd=str(project_path),

                    stdout=subprocess.PIPE,

                    stderr=subprocess.STDOUT,

                    text=True,

                    errors="replace",

                    timeout=3600

                )

                if result.stdout:

                    for line in result.stdout.splitlines():

                        self.log(line)

                if result.returncode != 0:

                    raise RuntimeError(
                        f"BUILD ERROR: exit code {result.returncode}"
                    )

            self.log(
                "BUILD COMPLETED SUCCESSFULLY."
            )

            self.set_status(
                f"Build completed: {key}"
            )

            self.root.after(
                0,
                lambda: self.scan_and_register_build_exes(
                    repo,
                    project_path
                )
            )

            self.root.after(

                0,

                lambda: messagebox.showinfo(
                    "Build",
                    f"Build completed successfully:\n{key}"
                )

            )

        except subprocess.TimeoutExpired:

            self.log(
                "BUILD ERROR: timeout."
            )

        except Exception as error:

            self.log(
                f"BUILD ERROR: {error}"
            )

            self.set_status(
                "Build failed."
            )


    # ============================================================
    # LAUNCH PROJECT
    # ============================================================

    def launch(self):

        repo = self.get_selected()

        if not repo:

            messagebox.showwarning(
                "Launch",
                "Select a project first."
            )

            return

        configuration = self.configurations.get(
            repo["key"]
        )

        if not configuration:

            entry = self.launch_playlist.get(
                repo["key"]
            )

            if entry and entry.get("path") and Path(
                entry["path"]
            ).is_file():

                cwd = Path(
                    entry.get("project_path")
                    or Path(entry["path"]).parent
                )

                args = self.ensure_launch_args(
                    repo["key"]
                )

                if args is None:
                    return

                threading.Thread(
                    target=self.launch_worker,
                    args=(
                        repo,
                        [entry["path"]] + args,
                        cwd
                    ),
                    daemon=True
                ).start()

                return

            webbrowser.open_new_tab(
                repo["url"]
            )

            self.log(
                "Project not installed. Opening GitHub instead."
            )

            return

        project_path = Path(
            configuration["path"]
        )

        if not project_path.exists():

            messagebox.showerror(
                "Launch",
                "Project directory not found."
            )

            return

        command, cwd = self.resolve_launch_command(
            repo,
            configuration
        )

        if not command:

            messagebox.showwarning(
                "Launch",
                "No executable found in target/release "
                "and no launch command is configured "
                "(or the launch was cancelled).\n\n"
                "Build the project first, or use the "
                "Launch Playlist tab > Open File... to "
                "select a file manually."
            )

            return

        answer = messagebox.askyesno(
            "Launch project",
            f"Launch {repo['key']}?\n\n"
            f"{' '.join(command)}"
        )

        if not answer:
            return

        threading.Thread(

            target=self.launch_worker,

            args=(
                repo,
                command,
                cwd
            ),

            daemon=True

        ).start()


    def ensure_vodka_d3d12(self, exe_path, project_path):

        """Download the D3D12 Agility SDK beside vodka.exe if missing."""

        if os.name != "nt" or not self._is_cli_launcher(exe_path):
            return True

        exe_dir = Path(exe_path).resolve().parent

        candidates = [
            exe_dir / "D3D12" / "D3D12Core.dll",
            exe_dir / "D3D12Core.dll"
        ]

        if any(path.is_file() for path in candidates):
            return True

        script = None

        for base in (project_path, exe_dir):

            if not base:
                continue

            candidate = (
                Path(base) / "scripts" / "get-runtimes.ps1"
            )

            if candidate.is_file():
                script = candidate
                break

        if script is None:

            self.log(
                "D3D12 Agility SDK missing beside vodka.exe "
                "and scripts/get-runtimes.ps1 not found."
            )
            return False

        self.log(
            "D3D12 Agility SDK missing beside vodka.exe — "
            "downloading D3D12 runtime via get-runtimes.ps1..."
        )

        self.set_status(
            "Downloading D3D12 runtime..."
        )

        try:

            script_ps = str(script).replace(
                "'", "''"
            )
            dest_ps = str(exe_dir).replace(
                "'", "''"
            )

            command_ps = (
                f"& '{script_ps}'"
                f" -Destination '{dest_ps}'"
                " -Components D3D12"
                " -Confirm:$false"
            )

            result = subprocess.run(

                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy", "Bypass",
                    "-Command", command_ps
                ],

                cwd=str(script.parent.parent),

                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
                timeout=600

            )

            if result.stdout:

                for line in result.stdout.splitlines():
                    self.log(line)

            if result.returncode != 0:

                self.log(
                    f"D3D12 download failed (exit {result.returncode})."
                )
                return False

        except Exception as error:

            self.log(f"D3D12 download failed: {error}")
            return False

        ok = any(path.is_file() for path in candidates)

        if ok:
            self.log(
                f"D3D12 runtime OK: {exe_dir / 'D3D12'}"
            )
        else:
            self.log(
                "D3D12Core.dll still missing after download."
            )

        return ok

    def launch_worker(self, repo, command=None, project_path=None):

        import subprocess

        try:

            key = repo["key"]

            if command is None:

                configuration = self.configurations[key]

                project_path = Path(
                    configuration["path"]
                )

                command = configuration.get(
                    "launch_command",
                    []
                )

            if project_path is None:

                configuration = self.configurations.get(key, {})

                project_path = Path(
                    configuration.get(
                        "path",
                        Path(command[0]).parent
                    )
                )

            else:

                project_path = Path(project_path)

            if not command:
                raise RuntimeError(
                    "Launch command is empty."
                )

            if Path(command[0]).is_file():

                executable = str(Path(command[0]).resolve())
                direct_file = True

            else:

                executable = self.find_tool(
                    command[0]
                )
                direct_file = False

                if not executable:

                    raise RuntimeError(
                        f"Required tool not found: {command[0]}"
                    )

            actual_command = [
                executable
            ] + list(command[1:])

            self.log(
                f"Launching {key}..."
            )

            self.log(
                "Command: " + subprocess.list2cmdline(
                    actual_command
                )
            )

            env = dict(os.environ)
            cwd_path = project_path

            for arg in command[1:]:

                if not (
                    isinstance(arg, str)
                    and arg.lower().endswith(".exe")
                ):
                    continue

                game_path = Path(arg)

                if not game_path.is_file():
                    continue

                if str(game_path).lower() == str(
                    command[0]
                ).lower():
                    continue

                cwd_path = game_path.parent
                env.setdefault(
                    "LARP_GAME_DIR",
                    str(game_path.parent)
                )
                break

            if direct_file and self._is_cli_launcher(
                executable
            ):

                if not self.ensure_vodka_d3d12(
                    executable,
                    project_path
                ):

                    raise RuntimeError(
                        "D3D12 Agility SDK is missing beside "
                        "vodka.exe. Run scripts\\get-runtimes.ps1 "
                        "-Components D3D12 in the project folder, "
                        "then launch again."
                    )

                exe_dir = Path(executable).parent

                for folder, variable in (
                    ("dlss", "LARP_DLSS_PATH"),
                    ("streamline", "LARP_STREAMLINE_DIR"),
                    ("fsr", "LARP_FSR_PATH")
                ):

                    if (exe_dir / folder).is_dir():
                        env.setdefault(
                            variable,
                            str(exe_dir / folder)
                        )

                mfg_unlocker = (
                    exe_dir / "mfg" / "MFGUnlocker.dll"
                )

                if mfg_unlocker.is_file():
                    env.setdefault(
                        "LARP_MFG_UNLOCKER",
                        str(mfg_unlocker)
                    )

            subprocess.Popen(

                actual_command,

                cwd=str(cwd_path),

                env=env,

                creationflags=(
                    subprocess.CREATE_NEW_CONSOLE
                    if os.name == "nt" and not direct_file
                    else 0
                )

            )

            self.log(
                "Project process started."
            )

            self.set_status(
                f"Running: {key}"
            )

        except Exception as error:

            self.log(
                f"LAUNCH ERROR: {error}"
            )

            self.set_status(
                "Launch failed."
            )


    # ============================================================
    # OPEN PROJECTS FOLDER
    # ============================================================

    def open_folder(self):

        try:

            PROJECTS_DIR.mkdir(
                parents=True,
                exist_ok=True
            )

            if os.name == "nt":

                os.startfile(
                    str(PROJECTS_DIR)
                )

            elif sys.platform == "darwin":

                subprocess.Popen(
                    ["open", str(PROJECTS_DIR)]
                )

            else:

                subprocess.Popen(
                    ["xdg-open", str(PROJECTS_DIR)]
                )

            self.log(
                f"Opening projects folder: {PROJECTS_DIR}"
            )

        except Exception as error:

            self.log(
                f"FOLDER ERROR: {error}"
            )


    # ============================================================
    # APPLICATION CLOSE
    # ============================================================

    def close_application(self):

        answer = messagebox.askyesno(
            "Exit",
            "Close PortWatch Launcher?"
        )

        if answer:

            self.log(
                "Closing PortWatch Launcher."
            )

            self.root.destroy()


    # ============================================================
    # ADDITIONAL BUTTONS
    # ============================================================

    def add_build_button(self):

        ttk.Button(
            self.root,
            text="Build",
            command=self.build_project
        ).pack(
            pady=5
        )


# ============================================================
# MAIN APPLICATION
# ============================================================

def main():

    print("=" * 50)

    print("PORTWATCH GITHUB LAUNCHER")

    print("=" * 50)

    # Check Python version.

    if sys.version_info < (3, 9):

        print(
            "Python 3.9 or newer is required."
        )

        return

    # Create directories.

    PROJECTS_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    # Create Tkinter window.

    root = tk.Tk()

    # Initialize application.

    app = GitHubExplorer(root)

    # Add Build button.

    ttk.Button(
        root,
        text="Build Selected Project",
        command=app.build_project
    ).pack(
        pady=5
    )

    # Window close event.

    root.protocol(
        "WM_DELETE_WINDOW",
        app.close_application
    )

    # Start interface.

    root.mainloop()


# ============================================================
# ENTRY POINT
# ============================================================

if __name__ == "__main__":

    try:

        main()

    except KeyboardInterrupt:

        print(
            "Application interrupted."
        )

    except Exception as error:

        print(
            f"FATAL ERROR: {error}"
        )

        import traceback

        traceback.print_exc()

        input(
            "Press Enter to exit..."
        )