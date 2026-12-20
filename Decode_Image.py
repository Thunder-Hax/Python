import os
import sys
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import threading
import tempfile
import shutil
import time

try:
    import numpy as np
except ImportError:
    np = None

try:
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None
except ImportError:
    Image = None


def decoder_archive_stream(src, dst_archive, strip_rows=256, progress=None):
    """Reconstruit le fichier binaire original cache dans l'image (1 bit/pixel,
    luminosite < 128 -> bit 1, sinon 0) et l'ecrit directement dans le fichier
    de destination (.7z, .zip, ou tout autre format).
    Methode identique au HTML DecodeBmp. Ecriture bande par bande (memoire constante)."""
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
                somme = arr[:, :, 0].astype(np.uint32) + arr[:, :, 1].astype(np.uint32) + arr[:, :, 2].astype(np.uint32)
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

        shutil.copyfile(tmp_out, dst_archive)

        if progress:
            progress(100)
        return largeur, hauteur
    finally:
        if os.path.exists(tmp_out):
            os.remove(tmp_out)


def formater_taille(octets):
    for unite in ("o", "Ko", "Mo", "Go"):
        if octets < 1024:
            return f"{octets:.0f} {unite}" if unite == "o" else f"{octets:.1f} {unite}"
        octets /= 1024
    return f"{octets:.1f} To"


def duree(secondes):
    s = int(secondes)
    return f"{s // 60}:{s % 60:02d}"


class DecodeApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("DecodeBmp - Extraire l'archive depuis l'image")
        self.geometry("700x450")
        self.resizable(False, False)

        ttk.Label(self, text="DecodeBmp : Decoder une image et extraire l'archive cachee",
                  font=("Segoe UI", 13, "bold")).pack(pady=(20, 10))

        btn_frame = ttk.Frame(self)
        btn_frame.pack(pady=12)

        ttk.Button(btn_frame, text="Ouvrir une image", command=self.ouvrir_image).pack(side="left", padx=5)
        ttk.Button(btn_frame, text="Enregistrer l'archive", command=self.sauvegarder_archive).pack(side="left", padx=5)

        self.lbl_source = ttk.Label(self, text="Aucune image selectionnee", foreground="#555555")
        self.lbl_source.pack(pady=(10, 0))

        ttk.Label(self, text="Console / progression :").pack(anchor="w", padx=40, pady=(20, 0))
        self.console = tk.Text(self, height=8, width=70, bg="#1a1a1a", fg="#00ff00",
                               insertbackground="white", font=("Consolas", 9))
        self.console.pack(pady=4, padx=40, fill="x")

        self.prog = ttk.Progressbar(self, mode="determinate", maximum=100, length=500)
        self.prog.pack(pady=2)
        self.lbl_prog = ttk.Label(self, text="0%", font=("Segoe UI", 11, "bold"))
        self.lbl_prog.pack()

        self.status = ttk.Label(self, text="", font=("Segoe UI", 10, "bold"))
        self.status.pack(pady=6)

        self.chemin_source = None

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

    def ouvrir_image(self):
        f = filedialog.askopenfilename(
            filetypes=[("Images", "*.png *.jpg *.jpeg *.webp *.bmp *.gif *.tiff *.tif *.avif"), ("Tous les fichiers", "*.*")]
        )
        if not f:
            return
        self.chemin_source = f
        self.lbl_source.config(text=f, foreground="#000000")
        self.log(f"Image chargee : {f}")
        try:
            Image.MAX_IMAGE_PIXELS = None
            img = Image.open(f)
            self.log(f"Taille : {img.size[0]}x{img.size[1]}")
            del img
        except Exception as e:
            self.log(f"Erreur lecture taille : {e}")

    def sauvegarder_archive(self):
        if not self.chemin_source:
            messagebox.showwarning("Aucune image", "Selectionnez d'abord une image.")
            return

        dst = filedialog.asksaveasfilename(
            defaultextension=".7z",
            initialfile=os.path.basename(self.chemin_source) + ".7z",
            title="Enregistrer l'archive decodee",
            filetypes=[("Archive 7z", "*.7z"), ("Archive ZIP", "*.zip"), ("Tous les fichiers", "*.*")]
        )
        if not dst:
            return

        self.console.delete("1.0", "end")
        self.set_prog(0)
        self.log(f"Decodage de : {self.chemin_source}")
        self.log(f"Sortie : {dst}")

        def travailler():
            try:
                def prog(v):
                    self.after(0, lambda: self.set_prog(v, "Extraction bits en bandes..."))

                decoder_archive_stream(self.chemin_source, dst, strip_rows=256, progress=prog)

                fmt = "ZIP" if os.path.splitext(dst)[1].lower() == ".zip" else "7z"
                self.after(0, lambda: self.log(f"Archive {fmt} creee : {dst}"))
                self.after(0, lambda: self.set_prog(100, "Termine."))
                self.after(0, lambda: messagebox.showinfo("Succes",
                    f"Fichier reconstruit dans l'archive :\n{dst}"))
            except Exception as e:
                self.after(0, lambda: self.set_prog(0, "Erreur."))
                self.after(0, lambda: self.log(f"Erreur : {e}"))
                self.after(0, lambda: messagebox.showerror("Erreur", str(e)))

        threading.Thread(target=travailler, daemon=True).start()


if __name__ == "__main__":
    app = DecodeApp()
    app.mainloop()
