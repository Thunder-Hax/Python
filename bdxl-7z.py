
import os
import re
import shutil
import subprocess
import threading
import queue
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from datetime import datetime


def find_7zip():
    paths = [
        shutil.which("7z"),
        r"C:\Program Files\7-Zip\7z.exe",
        r"C:\Program Files (x86)\7-Zip\7z.exe"
    ]

    for path in paths:
        if path and os.path.isfile(path):
            return path
    return None


class BluRayArchiver:

    def __init__(self, root):
        self.root = root
        self.root.title("Blu-ray 7-Zip Compressor")
        self.root.geometry("650x530")
        self.root.resizable(False, False)

        self.messages = queue.Queue()
        self.running = False
        self.sevenzip = find_7zip()

        self.create_interface()
        self.root.after(100, self.process_messages)

    def create_interface(self):

        main = ttk.Frame(self.root, padding=15)
        main.pack(fill="both", expand=True)

        ttk.Label(
            main,
            text="COMPRESSEUR BLU-RAY 7-ZIP",
            font=("Segoe UI", 16, "bold")
        ).pack(pady=10)

        ttk.Label(main, text="Dossier à compresser :").pack(anchor="w")

        folder_frame = ttk.Frame(main)
        folder_frame.pack(fill="x", pady=5)

        self.folder_entry = ttk.Entry(folder_frame)
        self.folder_entry.pack(side="left", fill="x", expand=True)

        ttk.Button(
            folder_frame,
            text="Parcourir...",
            command=self.select_folder
        ).pack(side="right", padx=5)

        ttk.Label(
            main,
            text="Capacité du Blu-ray :"
        ).pack(anchor="w", pady=(15, 5))

        self.capacity = tk.StringVar(value="50 Go - 46000M")

        self.combo = ttk.Combobox(
            main,
            textvariable=self.capacity,
            values=[
                "50 Go - 46000M",
                "100 Go - 92000M"
            ],
            state="readonly",
            width=30
        )
        self.combo.pack(anchor="w")

        settings = (
            "Format : 7z | Niveau : 9 Ultra\n"
            "Méthode : LZMA2 | Dictionnaire : 256 MB\n"
            "Taille des mots : 64 | Bloc solide : 16 GB\n"
            "Threads CPU : 16 | Chemins : Relatifs\n"
            "Chiffrement : AES-256 (sans mot de passe)"
        )

        ttk.Label(
            main,
            text=settings,
            justify="left",
            font=("Consolas", 9)
        ).pack(anchor="w", pady=15)

        self.start_button = ttk.Button(
            main,
            text="LANCER LA COMPRESSION",
            command=self.start_compression
        )
        self.start_button.pack(fill="x", pady=8)

        # Progression réelle
        progress_frame = ttk.Frame(main)
        progress_frame.pack(fill="x", pady=8)

        self.percent_label = ttk.Label(
            progress_frame,
            text="0 %",
            font=("Segoe UI", 14, "bold")
        )
        self.percent_label.pack(side="right")

        self.progress = ttk.Progressbar(
            main,
            mode="determinate",
            maximum=100,
            value=0
        )
        self.progress.pack(fill="x", pady=5)

        self.current_file = ttk.Label(
            main,
            text="En attente...",
            foreground="gray"
        )
        self.current_file.pack(anchor="w", pady=5)

        ttk.Label(main, text="Journal :").pack(anchor="w")

        self.log = tk.Text(main, height=8, state="disabled")
        self.log.pack(fill="both", expand=True)

        if not self.sevenzip:
            self.write_log("7-Zip introuvable.")

    def select_folder(self):

        folder = filedialog.askdirectory(
            title="Sélectionner le dossier"
        )

        if folder:
            self.folder_entry.delete(0, tk.END)
            self.folder_entry.insert(0, folder)

    def write_log(self, text):

        self.log.config(state="normal")
        self.log.insert(tk.END, text + "\n")
        self.log.see(tk.END)
        self.log.config(state="disabled")

    def start_compression(self):

        if self.running:
            return

        if not self.sevenzip:
            messagebox.showerror(
                "Erreur",
                "Installez 7-Zip avant de continuer."
            )
            return

        folder = self.folder_entry.get().strip()

        if not os.path.isdir(folder):
            messagebox.showerror(
                "Erreur",
                "Sélectionnez un dossier valide."
            )
            return

        folder = os.path.abspath(folder)
        parent = os.path.dirname(folder)
        folder_name = os.path.basename(folder)

        if self.capacity.get().startswith("50"):
            volume = "46000m"
            label = "BD50"
        else:
            volume = "92000m"
            label = "BD100"

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

        archive = os.path.join(
            parent,
            f"{folder_name}_{label}_{timestamp}.7z"
        )

        command = [
            self.sevenzip,
            "a",
            "-t7z",
            archive,
            folder_name,
            "-mx=9",
            "-m0=LZMA2:d=256m:fb=64",
            "-ms=16g",
            "-mmt=16",
            f"-v{volume}",
            "-bb1",
            "-bsp1"
        ]

        self.running = True
        self.start_button.config(state="disabled")
        self.progress["value"] = 0
        self.percent_label.config(text="0 %")
        self.current_file.config(text="Préparation...")

        self.write_log("Démarrage de 7-Zip...")
        self.write_log(f"Archive : {archive}")
        self.write_log(f"Volume : {volume}")

        threading.Thread(
            target=self.run_7zip,
            args=(command, parent),
            daemon=True
        ).start()

    def run_7zip(self, command, working_directory):

        try:
            process = subprocess.Popen(
                command,
                cwd=working_directory,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=getattr(
                    subprocess,
                    "CREATE_NO_WINDOW",
                    0
                )
            )

            pending = ""

            # Lecture caractère par caractère :
            # permet de récupérer les progressions séparées par \r
            while True:
                char = process.stdout.read(1)

                if not char:
                    break

                if char in ("\r", "\n"):
                    if pending.strip():
                        self.parse_output(pending.strip())
                    pending = ""
                else:
                    pending += char

                    if len(pending) > 10000:
                        pending = pending[-10000:]

            if pending.strip():
                self.parse_output(pending.strip())

            return_code = process.wait()

            if return_code == 0:
                self.messages.put(
                    ("done", "Compression terminée avec succès !")
                )
            else:
                self.messages.put(
                    ("error", f"Erreur 7-Zip : code {return_code}")
                )

        except Exception as error:
            self.messages.put(("error", str(error)))

    def parse_output(self, line):

        # Récupération du véritable pourcentage 7-Zip
        match = re.search(r"(\d{1,3})%", line)

        if match:
            percent = min(100, int(match.group(1)))
            self.messages.put(("progress", percent))

        # Affichage des fichiers traités
        elif line.startswith("+"):
            filename = line[1:].strip()
            self.messages.put(("file", filename))

        else:
            self.messages.put(("log", line))

    def process_messages(self):

        try:
            while True:
                kind, message = self.messages.get_nowait()

                if kind == "progress":
                    self.progress["value"] = message
                    self.percent_label.config(
                        text=f"{message} %"
                    )

                elif kind == "file":
                    self.current_file.config(
                        text=f"Fichier : {message}"
                    )

                elif kind == "log":
                    self.write_log(message)

                elif kind == "done":
                    self.progress["value"] = 100
                    self.percent_label.config(text="100 %")
                    self.write_log(message)
                    self.finish()
                    messagebox.showinfo("Terminé", message)

                elif kind == "error":
                    self.write_log(message)
                    self.finish()
                    messagebox.showerror("Erreur", message)

        except queue.Empty:
            pass

        self.root.after(100, self.process_messages)

    def finish(self):
        self.running = False
        self.start_button.config(state="normal")


if __name__ == "__main__":
    root = tk.Tk()
    app = BluRayArchiver(root)
    root.mainloop()
