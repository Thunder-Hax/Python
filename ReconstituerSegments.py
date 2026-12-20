# -*- coding: utf-8 -*-
"""Reconstitution d'un fichier à partir de segments
segment_0000_<début>_<fin>.part  (format de TorProxyManager.py)
"""
import os
import re
import shutil
import threading
import queue
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path

SEGMENT_RE = re.compile(r"^segment_(\d{4})_(\d{12})_(\d{12})\.part$", re.IGNORECASE)
CHUNK_SIZE = 4 * 1024 * 1024


def fmt_bytes(n):
    n = float(n)
    for unit in ("o", "Kio", "Mio", "Gio", "Tio"):
        if n < 1024 or unit == "Tio":
            return f"{n:.0f} {unit}" if unit == "o" else f"{n:.2f} {unit}"
        n /= 1024


def scan_segments(folder: Path):
    """Retourne la liste triée des segments et vérifie leur cohérence."""
    segments = []
    for f in folder.iterdir():
        m = SEGMENT_RE.match(f.name)
        if m and f.is_file():
            segments.append({
                "index": int(m.group(1)),
                "start": int(m.group(2)),
                "end": int(m.group(3)),
                "path": f,
            })
    segments.sort(key=lambda s: s["index"])
    if not segments:
        raise ValueError("Aucun fichier segment_XXXX_..._....part trouvé dans ce dossier.")

    expected_pos = 0
    for i, s in enumerate(segments):
        if s["index"] != i:
            raise ValueError(f"Segment manquant : index {i:04d} introuvable.")
        if s["start"] != expected_pos:
            raise ValueError(
                f"Trou ou chevauchement avant le segment {i:04d} "
                f"(attendu début {expected_pos}, trouvé {s['start']}).")
        expected = s["end"] - s["start"] + 1
        actual = s["path"].stat().st_size
        if actual != expected:
            raise ValueError(
                f"Segment {i:04d} incomplet : {actual}/{expected} octets.")
        expected_pos = s["end"] + 1
    return segments, expected_pos


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Reconstitution de fichier à partir de segments")
        self.geometry("720x470")
        self.minsize(640, 430)
        self.msgs = queue.Queue()
        self.worker = None
        self.cancel = threading.Event()

        self.folder_var = tk.StringVar()
        self.name_var = tk.StringVar()
        self.delete_var = tk.BooleanVar(value=False)
        self.info_var = tk.StringVar(value="Aucun dossier sélectionné.")
        self.status_var = tk.StringVar(value="En attente.")
        self.percent_var = tk.StringVar(value="0 %")

        self.build_ui()
        self.after(100, self.poll)

    # ---------- interface ----------
    def build_ui(self):
        pad = {"padx": 10, "pady": 5}
        main = ttk.Frame(self, padding=10)
        main.pack(fill="both", expand=True)

        ttk.Label(main, text="Dossier des segments (.parts) :").pack(anchor="w", **pad)
        row = ttk.Frame(main)
        row.pack(fill="x", **pad)
        ttk.Entry(row, textvariable=self.folder_var, state="readonly").pack(
            side="left", fill="x", expand=True)
        self.btn_folder = ttk.Button(row, text="Sélectionner un dossier…",
                                     command=self.choose_folder)
        self.btn_folder.pack(side="left", padx=(8, 0))

        ttk.Label(main, textvariable=self.info_var, foreground="#555").pack(anchor="w", **pad)

        ttk.Label(main, text="Nom du fichier final (avec extension) :").pack(anchor="w", **pad)
        ttk.Entry(main, textvariable=self.name_var).pack(fill="x", **pad)

        ttk.Checkbutton(main, text="Supprimer les segments après une reconstitution réussie",
                        variable=self.delete_var).pack(anchor="w", **pad)

        btns = ttk.Frame(main)
        btns.pack(fill="x", **pad)
        self.btn_start = ttk.Button(btns, text="Reconstituer", command=self.start)
        self.btn_start.pack(side="left")
        self.btn_cancel = ttk.Button(btns, text="Annuler", command=self.cancel.set,
                                     state="disabled")
        self.btn_cancel.pack(side="left", padx=8)

        prog = ttk.Frame(main)
        prog.pack(fill="x", **pad)
        self.bar = ttk.Progressbar(prog, maximum=100)
        self.bar.pack(side="left", fill="x", expand=True)
        ttk.Label(prog, textvariable=self.percent_var, width=7, anchor="e").pack(side="left", padx=(8, 0))

        ttk.Label(main, textvariable=self.status_var).pack(anchor="w", **pad)

        self.log = tk.Text(main, height=8, state="disabled", wrap="word")
        self.log.pack(fill="both", expand=True, **pad)

    def write_log(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    # ---------- actions ----------
    def choose_folder(self):
        initial = self.folder_var.get() or os.getcwd()
        folder = filedialog.askdirectory(title="Dossier contenant les segments",
                                         initialdir=initial)
        if not folder:
            return
        folder = Path(folder)
        self.folder_var.set(str(folder))
        # Suggère le nom : "<nom>.parts" -> "<nom>"
        if folder.parent.name.lower().endswith(".parts") and not self.name_var.get():
            self.name_var.set(folder.parent.name[:-len(".parts")])
        try:
            segments, total = scan_segments(folder)
            self.info_var.set(f"{len(segments)} segments valides — taille totale : {fmt_bytes(total)}")
        except Exception as exc:
            self.info_var.set(f"⚠ {exc}")

    def start(self):
        folder = self.folder_var.get().strip()
        name = self.name_var.get().strip()
        if not folder:
            messagebox.showwarning("Dossier manquant", "Sélectionne d'abord le dossier des segments.")
            return
        if not name or any(c in name for c in '\\/:*?"<>|'):
            messagebox.showwarning("Nom invalide", "Entre un nom de fichier valide avec son extension.")
            return

        folder = Path(folder)
        # Le fichier final est créé à côté du dossier .parts (comme le script principal)
        out_dir = folder.parent.parent if folder.parent.name.lower().endswith(".parts") else folder.parent
        destination = out_dir / name
        if destination.exists() and not messagebox.askyesno(
                "Remplacer ?", f"{destination}\nexiste déjà. Le remplacer ?"):
            return

        self.cancel.clear()
        self.btn_start.configure(state="disabled")
        self.btn_folder.configure(state="disabled")
        self.btn_cancel.configure(state="normal")
        self.bar["value"] = 0
        self.percent_var.set("0 %")
        self.write_log(f"Destination : {destination}")
        self.worker = threading.Thread(
            target=self.run, args=(folder, destination, self.delete_var.get()), daemon=True)
        self.worker.start()

    def run(self, folder, destination, delete_after):
        assembling = destination.with_name(destination.name + ".assembling")
        try:
            self.msgs.put(("status", "Vérification des segments…"))
            segments, total = scan_segments(folder)
            self.msgs.put(("log", f"{len(segments)} segments, {fmt_bytes(total)} au total."))

            copied = 0
            with assembling.open("wb") as out:
                for seg in segments:
                    self.msgs.put(("log", f"Segment {seg['index'] + 1}/{len(segments)} : {seg['path'].name}"))
                    with seg["path"].open("rb") as part:
                        while True:
                            if self.cancel.is_set():
                                raise InterruptedError("Annulé par l'utilisateur.")
                            data = part.read(CHUNK_SIZE)
                            if not data:
                                break
                            out.write(data)
                            copied += len(data)
                            self.msgs.put(("progress", copied, total, seg["index"] + 1, len(segments)))
                out.flush()
                os.fsync(out.fileno())

            if assembling.stat().st_size != total:
                raise RuntimeError("Taille du fichier assemblé incorrecte.")
            os.replace(assembling, destination)

            if delete_after:
                shutil.rmtree(folder, ignore_errors=True)
                try:
                    folder.parent.rmdir()  # seulement si vide
                except OSError:
                    pass
                self.msgs.put(("log", "Segments supprimés."))
            self.msgs.put(("done", f"Terminé : {destination} ({fmt_bytes(total)})"))
        except Exception as exc:
            try:
                if assembling.exists():
                    assembling.unlink()
            except OSError:
                pass
            self.msgs.put(("error", f"{type(exc).__name__}: {exc}"))

    # ---------- file de messages (thread -> UI) ----------
    def poll(self):
        try:
            while True:
                msg = self.msgs.get_nowait()
                kind = msg[0]
                if kind == "log":
                    self.write_log(msg[1])
                elif kind == "status":
                    self.status_var.set(msg[1])
                elif kind == "progress":
                    _, done, total, idx, count = msg
                    pct = done * 100 / total if total else 0
                    self.bar["value"] = pct
                    self.percent_var.set(f"{pct:.1f} %")
                    self.status_var.set(
                        f"Segment {idx}/{count} — {fmt_bytes(done)} / {fmt_bytes(total)}")
                elif kind == "done":
                    self.bar["value"] = 100
                    self.percent_var.set("100 %")
                    self.status_var.set(msg[1])
                    self.write_log(msg[1])
                    self.finish()
                    messagebox.showinfo("Terminé", msg[1])
                elif kind == "error":
                    self.status_var.set("Échec : " + msg[1])
                    self.write_log("ERREUR — " + msg[1])
                    self.finish()
                    messagebox.showerror("Erreur", msg[1])
        except queue.Empty:
            pass
        self.after(100, self.poll)

    def finish(self):
        self.btn_start.configure(state="normal")
        self.btn_folder.configure(state="normal")
        self.btn_cancel.configure(state="disabled")


if __name__ == "__main__":
    App().mainloop()
