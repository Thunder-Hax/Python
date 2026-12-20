import os
import sys
import re
import json
import shutil
import zipfile
import urllib.request
import importlib
import importlib.util
import subprocess
import struct
import threading
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, colorchooser
from pathlib import Path
import tempfile

CHUNK_SIZE = 1024 * 1024
LARGE_FILE_THRESHOLD = 25 * 1024 * 1024
CONFIG_FILE = "form_config.json"

ROOT = Path(__file__).resolve().parent
FFMPEG_DIR = ROOT / "ffmpeg"
FFMPEG_DIR.mkdir(parents=True, exist_ok=True)

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def formater_taille(octets):
	for unite in ("o", "Ko", "Mo", "Go", "To"):
		if octets < 1024:
			return f"{octets:.0f} {unite}" if unite == "o" else f"{octets:.1f} {unite}"
		octets /= 1024
	return f"{octets:.1f} Po"


def est_gros_fichier(path):
	try:
		return os.path.getsize(path) > LARGE_FILE_THRESHOLD
	except OSError:
		return False


def copier_fichier_blocs(src, dst, taille_bloc=CHUNK_SIZE, callback=None):
	"""Copie un fichier par blocs avec callback de progression (0-100)."""
	total = os.path.getsize(src)
	fait = 0
	with open(src, "rb") as fsrc, open(dst, "wb") as fdst:
		while True:
			bloc = fsrc.read(taille_bloc)
			if not bloc:
				break
			fdst.write(bloc)
			fait += len(bloc)
			if callback:
				callback(fait / total * 100 if total else 100)
	return fait


def verifier_module(nom_module, nom_paquet=None, obligatoire=True):
	paquet = nom_paquet or nom_module
	if importlib.util.find_spec(nom_module) is not None:
		return True
	muet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
	ok = subprocess.call([sys.executable, "-m", "pip", "install", paquet], **muet) == 0
	if not ok:
		ok = subprocess.call([sys.executable, "-m", "pip", "install", "--user", "--break-system-packages", paquet], **muet) == 0
	if not ok and obligatoire:
		print(f"Impossible d'installer {paquet}")
		return False
	importlib.invalidate_caches()
	return ok


def installer_vlc():
	if importlib.util.find_spec("vlc") is not None:
		return True
	try:
		subprocess.run([sys.executable, "-m", "pip", "install", "python-vlc"], check=True,
					   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
		importlib.invalidate_caches()
		return importlib.util.find_spec("vlc") is not None
	except Exception:
		return False


# ============================================================
# FFMPEG (téléchargement depuis BtbN GitHub releases)
# ============================================================

def log_ffmpeg(message):
    print(f"[FFmpeg] {message}", flush=True)


def download_file(url, destination, progress=None):
    """Télécharge url -> destination avec callback de progression (0-100)."""
    destination = Path(destination)
    temporary = destination.with_suffix(destination.suffix + ".part")

    request = urllib.request.Request(url, headers={"User-Agent": "Compress_IMG"})

    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            total = int(response.headers.get("Content-Length") or 0)
            done = 0
            with open(temporary, "wb") as output:
                while True:
                    chunk = response.read(1024 * 256)
                    if not chunk:
                        break
                    output.write(chunk)
                    done += len(chunk)
                    if progress and total:
                        progress(done / total * 100)
        temporary.replace(destination)
    finally:
        if temporary.exists():
            temporary.unlink()


def find_ffmpeg():
    candidates = [
        FFMPEG_DIR / "ffmpeg.exe",
        FFMPEG_DIR / "bin" / "ffmpeg.exe",
    ]
    for path in candidates:
        if path.exists():
            return path
    found = shutil.which("ffmpeg")
    return Path(found) if found else None


def list_ffmpeg_urls():
    """Même logique que Y4M-FFMPEG.py :
    - toutes les releases BtbN
    - zip 'ffmpeg-n...win64-gpl...'
    - sans 'shared' ni 'dev'
    """
    api = "https://api.github.com/repos/BtbN/FFmpeg-Builds/releases"
    request = urllib.request.Request(api, headers={"User-Agent": "Compress_IMG"})
    with urllib.request.urlopen(request, timeout=30) as response:
        releases = json.loads(response.read().decode("utf-8"))

    strict = []
    loose = []
    for release in releases:
        for asset in release.get("assets", []):
            name = asset["name"]
            low = name.lower()
            url = asset["browser_download_url"]
            if not low.endswith(".zip"):
                continue
            if "win64-gpl" not in low:
                continue
            if "shared" in low or "dev" in low:
                continue
            if re.match(r"ffmpeg-n.*win64-gpl.*\.zip$", low):
                strict.append((name, url))
            else:
                loose.append((name, url))
    return strict or loose


def installer_ffmpeg(report=None):
    def say(text, percent=None):
        log_ffmpeg(text)
        if report:
            report(text, percent)

    if find_ffmpeg():
        say("FFmpeg déjà présent.")
        return True

    say("Recherche de FFmpeg (GitHub BtbN)...")
    try:
        urls = list_ffmpeg_urls()
        if not urls:
            raise RuntimeError("Aucune version FFmpeg compatible trouvée.")
        name, url = urls[1] if len(urls) >= 2 else urls[0]
        archive = ROOT / name
        say(f"Téléchargement de {name}...", 0)
        download_file(url, archive, lambda p: say(f"Téléchargement de {name}... {p:.0f}%", p))
        say("Extraction de FFmpeg dans le dossier ffmpeg...", None)
        with zipfile.ZipFile(archive, "r") as zip_file:
            for item in zip_file.namelist():
                normalized = item.replace("\\", "/")
                if item.endswith("/"):
                    continue
                if "/bin/" in normalized:
                    destination = FFMPEG_DIR / Path(normalized).name
                    with zip_file.open(item) as source:
                        with open(destination, "wb") as output:
                            shutil.copyfileobj(source, output)
        archive.unlink(missing_ok=True)
        if not find_ffmpeg():
            raise RuntimeError("L'extraction de FFmpeg a échoué.")
        say("FFmpeg installé.", 100)
        return True
    except Exception as error:
        log_ffmpeg(f"FFmpeg error: {error}")
        return False


EXTENSIONS = {
	".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tiff", ".tif",
	".ico", ".avif", ".heic", ".heif", ".jfif", ".pjpeg", ".pjp", ".apng",
	".pcx", ".ppm", ".pgm", ".pbm", ".pnm", ".ras", ".xbm", ".xpm",
	".rgb", ".rgba", ".sgi", ".bw", ".exr", ".hdr"
}
EXT_FILTER_STR = " ".join(f"*{e}" for e in sorted(EXTENSIONS))


def charger_config():
	cfg = {"geometrie": "950x800", "maximise": False, "theme": "clam",
		   "couleur_texte": "#000000", "taille_texte": 10}
	if os.path.exists(CONFIG_FILE):
		try:
			with open(CONFIG_FILE, "r", encoding="utf-8") as f:
				cfg.update(json.load(f))
		except Exception:
			pass
	return cfg


def sauver_config(cfg):
	try:
		with open(CONFIG_FILE, "w", encoding="utf-8") as f:
			json.dump(cfg, f, ensure_ascii=False, indent=2)
	except Exception:
		pass


def generer_motif_carre_stream(largeur, hauteur, taille_carre=20, couleur1=(255, 255, 255), couleur2=(0, 0, 0)):
	"""Génère un motif en damier en mémoire constante (numpy, pas de liste de pixels)."""
	import numpy as np
	from PIL import Image
	Image.MAX_IMAGE_PIXELS = None
	xs = (np.arange(largeur) // taille_carre)
	ys = (np.arange(hauteur) // taille_carre)
	parity = (xs[None, :] + ys[:, None]) % 2  # hauteur x largeur
	arr = np.empty((hauteur, largeur, 3), dtype=np.uint8)
	c1 = np.array(couleur1, dtype=np.uint8)
	c2 = np.array(couleur2, dtype=np.uint8)
	for ch in range(3):
		arr[:, :, ch] = np.where(parity == 0, c1[ch], c2[ch])
	return Image.fromarray(arr, "RGB")


def encoder_fichier_stream(src, dst, progress=None):
	"""Encode un fichier binaire en image 1 bit/pixel en flux (mémoire constante).
	Lit par blocs, convertit en bits, écrit directement dans l'image (comme DecodeBmp)."""
	import numpy as np
	from PIL import Image
	Image.MAX_IMAGE_PIXELS = None

	taille_fichier = os.path.getsize(src)
	nb_bits = taille_fichier * 8
	image_size = int(nb_bits ** 0.5) + 1
	total_pixels = image_size * image_size

	arr = np.full((image_size, image_size, 3), 255, dtype=np.uint8)
	flat = arr.reshape(-1, 3)
	fait_bits = 0

	with open(src, "rb") as f:
		while True:
			bloc = f.read(CHUNK_SIZE)
			if not bloc:
				break
			# bits MSB first (identique au HTML)
			bits = np.unpackbits(np.frombuffer(bloc, dtype=np.uint8))
			# 1 -> noir, 0 -> blanc
			colors = np.where(bits == 1, 0, 255).astype(np.uint8)
			rgb = np.repeat(colors, 3).reshape(-1, 3)
			end = fait_bits + len(rgb)
			if end > total_pixels:
				rgb = rgb[:total_pixels - fait_bits]
				end = total_pixels
			flat[fait_bits:end] = rgb
			fait_bits = end
			if progress:
				octets_lus = fait_bits // 8
				progress(min(100, octets_lus * 100 // max(1, taille_fichier)))

	Image.fromarray(arr, "RGB").save(dst)
	if progress:
		progress(100)
	return image_size


def generer_motif_carre(largeur, hauteur, taille_carre=20, couleur1=(255, 255, 255), couleur2=(0, 0, 0)):
	pixels = []
	for y in range(hauteur):
		for x in range(largeur):
			cx = x // taille_carre
			cy = y // taille_carre
			couleur = couleur1 if (cx + cy) % 2 == 0 else couleur2
			pixels.append(couleur + (255,))
	return largeur, hauteur, pixels


def decoder_archive_stream(src, dst_archive, strip_rows=256, progress=None):
	"""Reconstruit le fichier binaire original caché dans l'image (1 bit/pixel,
	origine : luminosité < 128 → bit 1, sinon 0) et l'écrit directement dans
	le fichier de destination (.7z, .zip, ou tout autre format).
	Méthode identique au HTML DecodeBmp. Écriture bande par bande (mémoire constante)."""
	import os
	import tempfile
	import numpy as np
	from PIL import Image
	Image.MAX_IMAGE_PIXELS = None

	try:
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

			# Sauvegarde directe des octets reconstruits dans le fichier de destination
			shutil.copyfile(tmp_out, dst_archive)

			if progress:
				progress(100)
			return largeur, hauteur
		finally:
			if os.path.exists(tmp_out):
				os.remove(tmp_out)
	except Exception as error:
		raise ValueError(f"Impossible de décoder le fichier : {error}")


def sauver_png_pixels(largeur, hauteur, pixels, path):
	from PIL import Image
	Image.MAX_IMAGE_PIXELS = None
	img = Image.new("RGBA", (largeur, hauteur))
	flat = bytearray()
	for p in pixels:
		flat.extend(p[:4])
	try:
		img.put_flattened_data(bytes(flat))
	except Exception:
		img.putdata([tuple(p[:4]) for p in pixels])
	img.save(path, format="PNG")


def comparer_images(path1, path2, transparence=40, utiliser_couleur=False, couleur=(0, 0, 0), progress=None):
    """Compare deux images avec transparence, traitement par bandes (streaming, mémoire constante)."""
    from PIL import Image
    import numpy as np
    Image.MAX_IMAGE_PIXELS = None

    img1 = Image.open(path1)
    img2 = Image.open(path2)
    if img1.size != img2.size:
        img2 = img2.resize(img1.size, Image.LANCZOS)

    alpha = transparence / 100.0
    width, height = img1.size
    total_pixels = width * height

    # Create output image (empty canvas, pas d'octets pixels alloues)
    img_out = Image.new("RGBA", (width, height))
    strip_rows = 256

    for y in range(0, height, strip_rows):
        h = min(strip_rows, height - y)

        # Charge seulement une bande de chaque image (mémoire constante)
        strip1 = img1.crop((0, y, width, y + h)).convert("RGBA")
        strip2 = img2.crop((0, y, width, y + h)).convert("RGBA")

        arr1 = np.asarray(strip1, dtype=np.uint32)  # shape (h, w, 4)
        arr2 = np.asarray(strip2, dtype=np.uint32)

        r1, g1, b1, a1 = arr1[:, :, 0], arr1[:, :, 1], arr1[:, :, 2], arr1[:, :, 3]
        r2, g2, b2, a2 = arr2[:, :, 0], arr2[:, :, 1], arr2[:, :, 2], arr2[:, :, 3]

        # Luminance
        luminance = (0.299 * r1 + 0.587 * g1 + 0.114 * b1).astype(np.uint16)
        is_black = luminance < 128
        is_white = (luminance >= 128) & (luminance < 256)
        is_vivid = np.maximum(r1, np.maximum(g1, b1)) > 128

        mask_black_or_white = is_black | (is_white & ~is_vivid)

        # Blend
        new_r = (r2 * alpha + r1 * (1 - alpha)).astype(np.uint8)
        new_g = (g2 * alpha + g1 * (1 - alpha)).astype(np.uint8)
        new_b = (b2 * alpha + b1 * (1 - alpha)).astype(np.uint8)

        # Apply couleur opaque if enabled (remplace le post-traitement plein image)
        if utiliser_couleur:
            non_white = (r1 != 255) | (g1 != 255) | (b1 != 255)
            min_opacity = np.minimum(r1, np.minimum(g1, b1)) / 255.0
            adj_alpha = alpha + (1 - alpha) * min_opacity
            # Ne pas recolorer les pixels vifs (texte coloré, etc.)
            cible = non_white & ~is_vivid
            new_r = np.where(cible, (new_r * adj_alpha + r1 * (1 - adj_alpha)).astype(np.uint8), new_r)
            new_g = np.where(cible, (new_g * adj_alpha + g1 * (1 - adj_alpha)).astype(np.uint8), new_g)
            new_b = np.where(cible, (new_b * adj_alpha + b1 * (1 - adj_alpha)).astype(np.uint8), new_b)

        # Apply black mask: remplace par couleur (si utiliser_couleur) ou noir.
        # Conserver les pixels vifs (texte rouge, bleu, etc.) intacts.
        masque_couleur = mask_black_or_white & ~is_vivid
        if utiliser_couleur:
            new_r = np.where(masque_couleur, couleur[0], new_r)
            new_g = np.where(masque_couleur, couleur[1], new_g)
            new_b = np.where(masque_couleur, couleur[2], new_b)
        else:
            new_r = np.where(masque_couleur, 0, new_r)
            new_g = np.where(masque_couleur, 0, new_g)
            new_b = np.where(masque_couleur, 0, new_b)

        # Write strip to output
        strip_out = np.stack([new_r, new_g, new_b, a1], axis=2).astype(np.uint8)
        img_out.paste(Image.fromarray(strip_out, "RGBA"), (0, y))

        del strip1, strip2, arr1, arr2, strip_out

        if progress:
            pixels_done = width * (y + h)
            progress(min(100, int(pixels_done / total_pixels * 100)))

    return img_out


def compresser_fichier(src, dst, methode="zip", progress=None):
	"""Compresse un fichier par blocs avec callback de progression."""
	import zipfile
	import shutil
	if methode == "zip":
		total = os.path.getsize(src)
		fait = 0
		with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zf:
			if est_gros_fichier(src):
				info = zipfile.ZipInfo(os.path.basename(src))
				with zf.open(info, "w") as zf_out:
					with open(src, "rb") as f:
						while True:
							bloc = f.read(CHUNK_SIZE)
							if not bloc:
								break
							zf_out.write(bloc)
							fait += len(bloc)
							if progress:
								progress(fait / total * 100 if total else 100)
			else:
				zf.write(src, arcname=os.path.basename(src))
	elif methode == "store":
		copier_fichier_blocs(src, dst, progress=progress)
	else:
		raise ValueError(f"Méthode inconnue : {methode}")
	return os.path.getsize(dst)


def decompresser_fichier(src, dst, methode="zip", progress=None):
	"""Décompresse un fichier par blocs avec callback de progression."""
	import zipfile
	import shutil
	if methode == "zip" and zipfile.is_zipfile(src):
		total = os.path.getsize(src)
		fait = 0
		with zipfile.ZipFile(src, "r") as zf:
			for nom in zf.namelist():
				if est_gros_fichier(src):
					with zf.open(nom) as zf_in, open(dst, "wb") as f_out:
						while True:
							bloc = zf_in.read(CHUNK_SIZE)
							if not bloc:
								break
							f_out.write(bloc)
							fait += len(bloc)
							if progress:
								progress(fait / total * 100 if total else 100)
				else:
					zf.extract(nom, os.path.dirname(dst) or ".")
	else:
		shutil.copyfile(src, dst)
	return os.path.getsize(dst)


def taille(octets):
	return formater_taille(octets)


def duree(secondes):
	s = int(secondes)
	return f"{s // 60}:{s % 60:02d}"


def _png(src, dst, couleurs, progress=None):
	"""Compresse une image en PNG. Charge l'image en memoire, compresse, sauvegarde."""
	from PIL import Image, features
	Image.MAX_IMAGE_PIXELS = None
	img = Image.open(src)
	img.load()
	transparent = img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info
	img = img.convert("RGBA" if transparent else "RGB")
	if features.check_feature("libimagequant"):
		methode = Image.Quantize.LIBIMAGEQUANT
	else:
		methode = Image.Quantize.FASTOCTREE if transparent else Image.Quantize.MEDIANCUT
	if progress:
		progress(10)
	img.quantize(colors=couleurs, method=methode).save(dst, format="PNG", optimize=True)
	if progress:
		progress(60)
	try:
		import oxipng
		oxipng.optimize(dst, level=4)
	except Exception:
		pass
	if progress:
		progress(100)


def _jpg(src, dst, qualite, progress=None):
	"""Compresse une image en JPG. Charge l'image en memoire, compresse, sauvegarde."""
	from PIL import Image, ImageOps
	Image.MAX_IMAGE_PIXELS = None
	img = Image.open(src)
	img.load()
	img = ImageOps.exif_transpose(img)
	if img.mode not in ("RGB", "L"):
		img = img.convert("RGB")
	if progress:
		progress(10)
	img.save(dst, format="JPEG", quality=qualite, optimize=True, progressive=True,
			 icc_profile=img.info.get("icc_profile"))
	if progress:
		progress(100)


def _webp(src, dst, qualite, progress=None):
	"""Compresse une image en WEBP. Charge l'image en memoire, compresse, sauvegarde."""
	from PIL import Image
	Image.MAX_IMAGE_PIXELS = None
	img = Image.open(src)
	img.load()
	if progress:
		progress(10)
	img.save(dst, format="WEBP", quality=qualite, method=6)
	if progress:
		progress(100)


def compresser(src, dst, couleurs=256, qualite=80, progress=None):
	"""Compresse une image en streaming avec progression (style DecodeBmp).
	Fichier final dst garde la meme extension choisie."""
	_prog = lambda v: progress(v) if progress else None
	_prog(10)

	avant = os.path.getsize(src)
	ext_dst = os.path.splitext(dst)[1].lower()
	os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)

	if ext_dst == ".png":
		_png(src, dst, couleurs, progress=_prog)
	elif ext_dst in (".jpg", ".jpeg"):
		_jpg(src, dst, qualite, progress=_prog)
	elif ext_dst == ".webp":
		_webp(src, dst, qualite, progress=_prog)
	else:
		_png(src, dst, couleurs, progress=_prog)

	_apres = os.path.getsize(dst) if os.path.exists(dst) else 0

	# Fallback : si la compresse est plus grosse, on garde l'original
	if _apres >= avant:
		try:
			os.remove(dst)
		except Exception:
			pass
		import shutil
		shutil.copyfile(src, dst)
		_apres = avant

	if progress:
		progress(100)
	return avant, _apres


class OngletBase(ttk.Frame):
	def __init__(self, parent, app, titre):
		super().__init__(parent)
		self.app = app
		self.titre = titre
		self.pack(fill="both", expand=True)
		self.construire()

	def construire(self):
		raise NotImplementedError

	def animer_progression(self, progres_bar, valeur, label, texte):
		"""Anime une barre de progression vers une valeur cible."""
		def etape(v=0):
			if v <= valeur:
				progres_bar["value"] = v
				if label:
					label.config(text=texte.format(v))
				self.after(10, lambda: etape(v + 2))
			else:
				progres_bar["value"] = valeur
		etape(0)

	def set_prog(self, valeur):
		"""Met à jour la barre de progression et affiche le pourcentage."""
		if hasattr(self, 'prog'):
			self.prog["value"] = valeur
		if hasattr(self, 'lbl_prog'):
			self.lbl_prog.config(text=f"{int(valeur)}%")
		self.update_idletasks()


class OngletCompression(OngletBase):
	def __init__(self, parent, app):
		super().__init__(parent, app, "Compression d'images")
		self.entrees = []
		self.annule = threading.Event()
		self.en_cours = False
		self.stats = {"avant": 0, "apres": 0, "ok": 0, "erreurs": 0}
		self.debut = 0.0
		self.dernier_dossier = None
		self.courant = ""
		self.recursif = tk.BooleanVar(value=True)

	def construire(self):
		verifier_module("PIL", "pillow")
		self.couleurs = tk.IntVar(value=256)
		self.qualite = tk.IntVar(value=80)
		self.sortie = tk.StringVar()
		cadre = ttk.Frame(self, padding=20)
		cadre.pack(fill="both", expand=True)

		ttk.Label(cadre, text="Compression d'images (PNG, JPG, WebP, BMP, GIF, TIFF...)",
				  font=("Segoe UI", 13, "bold")).pack(pady=(0, 10))

		# Barre d'outils
		haut = ttk.Frame(cadre)
		haut.pack(fill="x", pady=(0, 8))
		ttk.Button(haut, text="Ajouter des images", command=self.ajouter_fichiers).pack(side="left")
		ttk.Button(haut, text="Retirer la sélection", command=self.retirer).pack(side="left", padx=6)
		ttk.Button(haut, text="Vider", command=self.vider).pack(side="right")

		# Tableau
		cadre_table = ttk.Frame(cadre)
		cadre_table.pack(fill="both", expand=True, pady=(0, 8))
		colonnes = (("f", "Fichier", 300, "w"), ("a", "Avant", 90, "e"), ("b", "Après", 90, "e"),
					("g", "Gain", 70, "e"), ("e", "État", 120, "w"))
		self.tableau = ttk.Treeview(cadre_table, columns=[c[0] for c in colonnes], show="headings", height=10)
		for col, titre, larg, ancre in colonnes:
			self.tableau.heading(col, text=titre)
			self.tableau.column(col, width=larg, anchor=ancre, stretch=(col == "f"))
		defil = ttk.Scrollbar(cadre_table, orient="vertical", command=self.tableau.yview)
		self.tableau.configure(yscrollcommand=defil.set)
		self.tableau.pack(side="left", fill="both", expand=True)
		defil.pack(side="right", fill="y")

		# Options
		opts = ttk.LabelFrame(cadre, text="Options", padding=10)
		opts.pack(fill="x", pady=(0, 8))
		opts.columnconfigure(1, weight=1)
		ttk.Label(opts, text="PNG - couleurs (moins = plus léger) :").grid(row=0, column=0, sticky="w", pady=2)
		self.s_couleurs = ttk.Scale(opts, from_=16, to=256, variable=self.couleurs, orient="horizontal",
									 command=self.maj_etiquettes)
		self.s_couleurs.grid(row=0, column=1, sticky="ew", padx=8)
		self.e_couleurs = ttk.Label(opts, text="256", width=5)
		self.e_couleurs.grid(row=0, column=2)
		ttk.Label(opts, text="JPG / WebP - qualité :").grid(row=1, column=0, sticky="w", pady=2)
		self.s_qualite = ttk.Scale(opts, from_=30, to=100, variable=self.qualite, orient="horizontal",
									 command=self.maj_etiquettes)
		self.s_qualite.grid(row=1, column=1, sticky="ew", padx=8)
		self.e_qualite = ttk.Label(opts, text="80", width=5)
		self.e_qualite.grid(row=1, column=2)
		ttk.Label(opts, text="Dossier de sortie :").grid(row=2, column=0, sticky="w", pady=2)
		ttk.Entry(opts, textvariable=self.sortie).grid(row=2, column=1, sticky="ew", padx=8)
		ttk.Button(opts, text="Parcourir…", command=self.choisir_sortie).grid(row=2, column=2)
		ttk.Label(opts, text="Vide = dossier « compressees » à côté de chaque image.",
				  foreground="gray").grid(row=3, column=1, sticky="w", padx=8)

		# Progression
		prog = ttk.Frame(cadre)
		prog.pack(fill="x", pady=(0, 8))
		self.barre = ttk.Progressbar(prog, mode="determinate", maximum=100, length=500)
		self.barre.pack(fill="x")
		self.detail = ttk.Label(prog, text="Ajoutez des images pour commencer.")
		self.detail.pack(anchor="w", pady=(4, 0))
		self.bilan = ttk.Label(prog, text="", font=("Segoe UI", 10, "bold"))
		self.bilan.pack(anchor="w")

		# Actions
		actions = ttk.Frame(cadre)
		actions.pack(fill="x", pady=(6, 0))
		self.b_go = ttk.Button(actions, text="Compresser", command=self.lancer)
		self.b_go.pack(side="left", padx=4)
		self.b_stop = ttk.Button(actions, text="Annuler", command=self.annuler, state="disabled")
		self.b_stop.pack(side="left", padx=6)
		self.b_ouvrir = ttk.Button(actions, text="Ouvrir le dossier", command=self.ouvrir_dossier, state="disabled")
		self.b_ouvrir.pack(side="right")

		# Console / log (comme DecodeBmp)
		ttk.Label(cadre, text="Console / log :").pack(anchor="w", pady=(8, 0))
		self.console = tk.Text(cadre, height=8, width=70, bg="#1a1a1a", fg="#00ff00",
							   insertbackground="white", font=("Consolas", 9))
		self.console.pack(pady=4, fill="x")

	def log(self, texte):
		self.console.insert("end", texte + "\n")
		self.console.see("end")
		self.update_idletasks()

	def set_prog_safe(self, valeur, texte=""):
		"""Mise à jour thread-safe de la progression."""
		self.after(0, lambda: self._set_prog(valeur, texte))

	def _set_prog(self, valeur, texte=""):
		if hasattr(self, 'barre'):
			self.barre["value"] = valeur
		if hasattr(self, 'detail'):
			if texte:
				self.detail.config(text=texte)
		self.update_idletasks()

	def maj_etiquettes(self, _=None):
		self.e_couleurs.config(text=str(int(float(self.couleurs.get()))))
		self.e_qualite.config(text=str(int(float(self.qualite.get()))))

	def ajouter(self, chemins, base=None):
		connus = {e["chemin"] for e in self.entrees}
		for c in chemins:
			c = os.path.abspath(c)
			if c in connus:
				continue
			e = {"chemin": c, "base": base or os.path.dirname(c), "taille": os.path.getsize(c)}
			self.entrees.append(e)
			connus.add(c)
			self.tableau.insert("", "end", iid=str(len(self.entrees) - 1), values=(
				os.path.relpath(c, e["base"]), formater_taille(e["taille"]), "", "", "En attente"))
		total = sum(e["taille"] for e in self.entrees)
		self.detail.config(text=f"{len(self.entrees)} image(s) - {formater_taille(total)}")

	def ajouter_fichiers(self):
		fichiers = filedialog.askopenfilenames(
			title="Choisir des images",
			filetypes=[("Images", EXT_FILTER_STR), ("Tous les fichiers", "*.*")])
		if fichiers:
			self.ajouter(fichiers)

	def ajouter_dossier(self):
		dossier = filedialog.askdirectory(title="Choisir un dossier")
		if not dossier:
			return
		trouves = []
		for racine, sous, fichiers in os.walk(dossier):
			sous[:] = [d for d in sous if d != "compressees"]
			for nom in sorted(fichiers):
				if os.path.splitext(nom)[1].lower() in EXTENSIONS:
					trouves.append(os.path.join(racine, nom))
			if not self.recursif.get():
				break
		if not trouves:
			messagebox.showinfo("Aucune image", "Aucune image trouvée dans ce dossier.")
			return
		self.ajouter(trouves, base=os.path.abspath(dossier))

	def retirer(self):
		if self.en_cours:
			return
		selection = self.tableau.selection()
		gardes = [e for i, e in enumerate(self.entrees) if str(i) not in selection]
		self.recharger(gardes)

	def vider(self):
		if not self.en_cours:
			self.recharger([])
			self.barre["value"] = 0
			self.bilan.config(text="")
			self.detail.config(text="Ajoutez des images pour commencer.")
			self.b_ouvrir.config(state="disabled")

	def recharger(self, entrees):
		self.tableau.delete(*self.tableau.get_children())
		self.entrees = []
		bases = {e["chemin"]: e["base"] for e in entrees}
		for c, b in bases.items():
			self.ajouter([c], base=b)
		if not entrees:
			self.detail.config(text="Ajoutez des images pour commencer.")

	def choisir_sortie(self):
		d = filedialog.askdirectory()
		if d:
			self.sortie.set(d)

	def verrouiller(self, actif):
		self.en_cours = actif
		for b in (self.b_go,):
			b.config(state="disabled" if actif else "normal")
		self.b_stop.config(state="normal" if actif else "disabled")

	def lancer(self):
		if not self.entrees:
			messagebox.showwarning("Aucune image", "Ajoutez d'abord des images.")
			return
		sortie = self.sortie.get().strip()
		if sortie:
			os.makedirs(sortie, exist_ok=True)
		for i in range(len(self.entrees)):
			vals = self.tableau.item(str(i), "values")
			nom = vals[0] if vals else os.path.basename(self.entrees[i]["chemin"])
			self.tableau.item(str(i), values=(nom,
				formater_taille(self.entrees[i]["taille"]), "", "", "En attente"))
		self.annule.clear()
		self.barre["value"] = 0
		self.bilan.config(text="")
		self.b_ouvrir.config(state="disabled")
		self.console.delete("1.0", "end")
		self.log(f"Démarrage de la compression de {len(self.entrees)} image(s)")
		self.log(f"Dossier de sortie : {sortie or '<défaut: compressees>'}")
		self.verrouiller(True)
		self.debut = time.time()
		self.stats = {"avant": 0, "apres": 0, "ok": 0, "erreurs": 0}
		self.dernier_dossier = sortie or None
		reglages = (list(self.entrees), sortie or None, int(float(self.couleurs.get())),
					int(float(self.qualite.get())))
		try:
			threading.Thread(target=self.travailler, args=reglages, daemon=True).start()
		except Exception as e:
			self.verrouiller(False)
			self.log(f"Erreur lancement : {e}")
			messagebox.showerror("Erreur", f"Impossible de démarrer la compression : {e}")
			return
		self.tic()

	def travailler(self, entrees, sortie, couleurs, qualite):
		try:
			def rappel(i, evenement, donnees):
				self.after(0, self.evenement, i, evenement, donnees)
			traiter_compression(entrees, sortie, couleurs, qualite, rappel, self.annule)
		except Exception as e:
			self.after(0, lambda: self.log(f"Erreur : {e}"))
			self.after(0, lambda: messagebox.showerror("Erreur compression", str(e)))
		finally:
			self.after(0, self.fin)

	def tic(self):
		if self.en_cours:
			if not self.annule.is_set() and self.courant:
				ecoule = time.time() - self.debut
				self.detail.config(text=f"{self.courant} - {duree(ecoule)} écoulées")
			self.after(500, self.tic)

	def evenement(self, i, evenement, donnees):
		iid = str(i)
		valeurs = self.tableau.item(iid, "values")
		nom = valeurs[0] if valeurs else ""
		avant = valeurs[1] if len(valeurs) > 1 else ""
		ecoule = time.time() - self.debut
		if evenement == "debut":
			self.tableau.item(iid, values=(nom, avant, "", "", "En cours..."))
			self.tableau.see(iid)
			self.barre["value"] = donnees * 100
			self.courant = f"{i + 1}/{len(self.entrees)} - {nom}"
			self.detail.config(text=f"{self.courant} - {duree(ecoule)} écoulées")
			self.log(f"{self.courant} - début")
		elif evenement == "progression":
			self.barre["value"] = donnees * 100
			self.detail.config(text=f"{self.courant} - bande en cours ({int(donnees * 100)}%)")
		elif evenement == "ok":
			av, ap, part, dst = donnees
			gain = f"-{(1 - ap / av) * 100:.0f} %" if ap < av and av else "0 %"
			self.tableau.item(iid, values=(nom, formater_taille(av), formater_taille(ap), gain, "Terminé"))
			self.barre["value"] = part * 100
			self.stats["avant"] += av
			self.stats["apres"] += ap
			self.stats["ok"] += 1
			if not self.dernier_dossier:
				self.dernier_dossier = os.path.dirname(dst)
			self.bilan.config(text=self.resume())
			self.log(f"{nom} : {formater_taille(av)} -> {formater_taille(ap)} [{gain}] -> {dst}")
		elif evenement == "erreur":
			message_err, part = donnees
			self.tableau.item(iid, values=(nom, avant, "", "", f"Erreur : {message_err}"))
			self.barre["value"] = part * 100
			self.stats["erreurs"] += 1
			self.log(f"{nom} : ERREUR - {message_err}")
		elif evenement == "annule":
			for j in range(i, len(self.entrees)):
				v = self.tableau.item(str(j), "values")
				self.tableau.item(str(j), values=(v[0], v[1], "", "", "Annulé"))

	def resume(self):
		s = self.stats
		if not s["avant"]:
			return ""
		return (f"{s['ok']} image(s) : {formater_taille(s['avant'])} -> {formater_taille(s['apres'])} "
				f"(-{(1 - s['apres'] / s['avant']) * 100:.0f} %, {formater_taille(s['avant'] - s['apres'])} économisés)")

	def fin(self):
		self.verrouiller(False)
		ecoule = duree(time.time() - self.debut)
		if self.annule.is_set():
			self.detail.config(text=f"Annulé après {ecoule}.")
			self.log(f"Annulé après {ecoule}.")
		else:
			self.barre["value"] = 100
			self.detail.config(text=f"Terminé en {ecoule}" + (
				f" - {self.stats['erreurs']} erreur(s)" if self.stats["erreurs"] else "."))
			self.log(f"Terminé en {ecoule} - {self.stats['ok']}/{len(self.entrees)} image(s) compressée(s)")
		self.bilan.config(text=self.resume())
		if self.dernier_dossier and os.path.isdir(self.dernier_dossier):
			self.b_ouvrir.config(state="normal")

	def annuler(self):
		self.annule.set()
		self.b_stop.config(state="disabled")
		self.detail.config(text="Annulation après l'image en cours...")

	def ouvrir_dossier(self):
		d = self.dernier_dossier
		if not d or not os.path.isdir(d):
			return
		if sys.platform.startswith("win"):
			os.startfile(d)
		elif sys.platform == "darwin":
			subprocess.Popen(["open", d])
		else:
			subprocess.Popen(["xdg-open", d])


def traiter_compression(entrees, sortie, couleurs, qualite, rappel, annule):
	"""Compresse toutes les entrées avec progression par octets."""
	import traceback
	total = sum(e["taille"] for e in entrees) or 1
	fait, utilises = 0, set()
	for i, e in enumerate(entrees):
		if annule.is_set():
			rappel(i, "annule", None)
			break
		rappel(i, "debut", fait / total)
		try:
			dst = _chemin_sortie(e, sortie, utilises)

			def prog(v, i=i, total=total, fait=fait, taille=e["taille"]):
				# Map per-strip progress (0-100) to overall byte progress
				part = fait / total + (v / 100.0) * (taille / total)
				rappel(i, "progression", part)

			avant, apres = compresser_image(e["chemin"], dst, couleurs, qualite, progress=prog)
			fait += e["taille"]
			rappel(i, "ok", (avant, apres, fait / total, dst))
		except Exception as err:
			fait += e["taille"]
			msg = str(err) or traceback.format_exc()[-60:]
			rappel(i, "erreur", (msg, fait / total))


def _chemin_sortie(entree, sortie, deja_utilises):
	"""Chemin de destination sans écraser l'original ni un autre résultat."""
	relatif = os.path.relpath(entree["chemin"], entree["base"])
	dossier = sortie or os.path.join(entree["base"], "compressees")
	dst = os.path.join(dossier, relatif)
	racine, ext = os.path.splitext(dst)
	n = 2
	while dst in deja_utilises or os.path.abspath(dst) == os.path.abspath(entree["chemin"]):
		dst = f"{racine}_{n}{ext}"
		n += 1
	deja_utilises.add(dst)
	return dst


def compresser_image(src, dst, couleurs=256, qualite=80, progress=None):
	"""Compresse src vers dst en streaming bande par bande (memoire constante, pas de resize)."""
	from PIL import Image
	Image.MAX_IMAGE_PIXELS = None
	return compresser(src, dst, couleurs, qualite, progress=progress)


class OngletPakPixel(OngletBase):
	def __init__(self, parent, app):
		super().__init__(parent, app, "PakPixel - Compression")

	def construire(self):
		cadre = ttk.Frame(self, padding=20)
		cadre.pack(fill="both", expand=True)

		ttk.Label(cadre, text="PakPixel : Encoder / Décoder par blocs (>25 Mo)",
				  font=("Segoe UI", 13, "bold")).pack(pady=(0, 10))

		ttk.Label(cadre, text="Fichier :").pack(anchor="w")
		self.var_fichier = tk.StringVar()
		ttk.Entry(cadre, textvariable=self.var_fichier, width=70).pack(fill="x", pady=6)
		ttk.Button(cadre, text="Parcourir", command=self.choisir).pack(anchor="w", pady=4)

		self.var_methode = tk.StringVar(value="zip")
		ttk.Radiobutton(cadre, text="ZIP (déflate)", variable=self.var_methode, value="zip").pack(anchor="w")
		ttk.Radiobutton(cadre, text="Stockage simple", variable=self.var_methode, value="store").pack(anchor="w")

		btn_frame = ttk.Frame(cadre)
		btn_frame.pack(pady=16)
		ttk.Button(btn_frame, text="Compresser / Encoder", command=self.compresser).pack(side="left", padx=8)
		ttk.Button(btn_frame, text="Décompresser / Décoder", command=self.decompresser).pack(side="left", padx=8)

		self.status = ttk.Label(cadre, text="", font=("Segoe UI", 10, "bold"))
		self.status.pack(pady=10)
		self.prog = ttk.Progressbar(cadre, mode="determinate", maximum=100, length=500)
		self.prog.pack(pady=6)
		self.lbl_prog = ttk.Label(cadre, text="0%", font=("Segoe UI", 11, "bold"))
		self.lbl_prog.pack()

	def choisir(self):
		f = filedialog.askopenfilename(filetypes=[("Tous les fichiers", "*.*")])
		if f:
			self.var_fichier.set(f)

	def _prog(self, v):
		self.set_prog(v)
		self.update_idletasks()

	def compresser(self):
		src = self.var_fichier.get()
		if not src:
			messagebox.showwarning("Aucun fichier", "Sélectionnez un fichier.")
			return
		dst = filedialog.asksaveasfilename(defaultextension=".zip")
		if not dst:
			return
		self.set_prog(0)
		try:
			t0 = time.time()
			taille_out = compresser_fichier(src, dst, self.var_methode.get(), progress=self._prog)
			self.set_prog(100)
			ecoule = time.time() - t0
			self.status.config(text=f"Compressé : {formater_taille(taille_out)}  [{duree(ecoule)}]")
		except Exception as e:
			messagebox.showerror("Erreur", str(e))

	def decompresser(self):
		src = self.var_fichier.get()
		if not src:
			messagebox.showwarning("Aucun fichier", "Sélectionnez un fichier.")
			return
		dst = filedialog.asksaveasfilename()
		if not dst:
			return
		self.set_prog(0)
		try:
			t0 = time.time()
			taille_out = decompresser_fichier(src, dst, self.var_methode.get(), progress=self._prog)
			self.set_prog(100)
			ecoule = time.time() - t0
			self.status.config(text=f"Décompressé : {formater_taille(taille_out)}  [{duree(ecoule)}]")
		except Exception as e:
			messagebox.showerror("Erreur", str(e))


class OngletBMP(OngletBase):
	def __init__(self, parent, app):
		super().__init__(parent, app, "DecodeBmp")
		self.chemin_source = None

	def construire(self):
		cadre = ttk.Frame(self, padding=20)
		cadre.pack(fill="both", expand=True)

		ttk.Label(cadre, text="DecodeBmp : Décoder une image et générer un motif binaire",
				  font=("Segoe UI", 13, "bold")).pack(pady=(0, 10))

		btn_frame = ttk.Frame(cadre)
		btn_frame.pack(pady=12)
		ttk.Button(btn_frame, text="Charger une image", command=self.charger_image).pack(side="left", padx=5)
		ttk.Button(btn_frame, text="Décoder", command=self.decoder).pack(side="left", padx=5)
		ttk.Button(btn_frame, text="Encoder fichier → image", command=self.encoder_fichier).pack(side="left", padx=5)

		# Options texte coloré (comme PakPixel.html)
		cadre_texte = ttk.LabelFrame(cadre, text="Ajouter un texte coloré sur l'image", padding=10)
		cadre_texte.pack(fill="x", pady=(8, 0))

		self.var_texte = tk.BooleanVar(value=False)
		ttk.Checkbutton(cadre_texte, text="Inclure un texte coloré", variable=self.var_texte,
						command=self.toggle_options_texte).pack(anchor="w")

		self.options_texte = ttk.Frame(cadre_texte)
		self.options_texte.pack(fill="x", pady=(5, 0))
		self.options_texte.pack_forget()
		self.options_texte.columnconfigure(1, weight=1)

		ttk.Label(self.options_texte, text="Texte :").grid(row=0, column=0, sticky="w", pady=2)
		self.ent_texte = tk.Text(self.options_texte, width=40, height=3)
		self.ent_texte.grid(row=0, column=1, sticky="ew", padx=5, pady=2)

		ttk.Label(self.options_texte, text="Taille du texte :").grid(row=1, column=0, sticky="w", pady=2)
		self.sp_taille = ttk.Spinbox(self.options_texte, from_=8, to=200, width=6)
		self.sp_taille.set(80)
		self.sp_taille.grid(row=1, column=1, sticky="w", padx=5, pady=2)

		ttk.Label(self.options_texte, text="Position verticale :").grid(row=2, column=0, sticky="w", pady=2)
		self.combo_pos_v = ttk.Combobox(self.options_texte, values=["up", "down", "center"],
										state="readonly", width=10)
		self.combo_pos_v.set("center")
		self.combo_pos_v.grid(row=2, column=1, sticky="w", padx=5, pady=2)

		ttk.Label(self.options_texte, text="Position horizontale :").grid(row=3, column=0, sticky="w", pady=2)
		self.combo_pos_h = ttk.Combobox(self.options_texte, values=["left", "right", "center"],
										state="readonly", width=10)
		self.combo_pos_h.set("center")
		self.combo_pos_h.grid(row=3, column=1, sticky="w", padx=5, pady=2)

		ttk.Label(self.options_texte, text="Couleur :").grid(row=4, column=0, sticky="w", pady=2)
		frame_couleur = ttk.Frame(self.options_texte)
		frame_couleur.grid(row=4, column=1, sticky="w", padx=5, pady=2)
		self.couleur_texte = "#FF0000"
		self.lbl_couleur_box = tk.Label(frame_couleur, bg=self.couleur_texte, width=3,
										relief="solid", borderwidth=1)
		self.lbl_couleur_box.pack(side="left")
		ttk.Button(frame_couleur, text="Choisir…", command=self.choisir_couleur_texte).pack(side="left", padx=5)

		# Aperçu de l'image chargée (comme dans l'onglet comparaison)
		cadre_aperçu = ttk.LabelFrame(cadre, text="Aperçu image", padding=5)
		cadre_aperçu.pack(pady=8)
		self.canvas_apercu_bmp = tk.Canvas(cadre_aperçu, width=210, height=210, bg="#1a1a1a", highlightthickness=0)
		self.canvas_apercu_bmp.pack()
		self.lbl_apercu = ttk.Label(cadre_aperçu, text="Aucune image chargée", foreground="#555555")
		self.lbl_apercu.pack(pady=(4, 0))
		self.lbl_taille = ttk.Label(cadre_aperçu, text="Taille : --", foreground="#555555")
		self.lbl_taille.pack(pady=(2, 0))

		self.status = ttk.Label(cadre, text="", font=("Segoe UI", 10, "bold"))
		self.status.pack(pady=6)

		# Console / suivi de progression
		ttk.Label(cadre, text="Console / progression :").pack(anchor="w")
		self.console = tk.Text(cadre, height=8, width=70, bg="#1a1a1a", fg="#00ff00",
							   insertbackground="white", font=("Consolas", 9))
		self.console.pack(pady=4, fill="x")

		self.prog = ttk.Progressbar(cadre, mode="determinate", maximum=100, length=500)
		self.prog.pack(pady=2)
		self.lbl_prog = ttk.Label(cadre, text="0%", font=("Segoe UI", 11, "bold"))
		self.lbl_prog.pack()

	def log(self, texte):
		self.console.insert("end", texte + "\n")
		self.console.see("end")
		self.update_idletasks()

	def set_prog_safe(self, valeur, texte=""):
		"""Mise à jour thread-safe de la progression."""
		self.after(0, lambda: self._set_prog(valeur, texte))

	def _set_prog(self, valeur, texte=""):
		if hasattr(self, 'prog'):
			self.prog["value"] = valeur
		if hasattr(self, 'lbl_prog'):
			self.lbl_prog.config(text=f"{int(valeur)}%")
		if texte:
			self.status.config(text=texte)
		self.update_idletasks()

	def charger_image(self):
		f = filedialog.askopenfilename(filetypes=[("Images", EXT_FILTER_STR), ("Tous les fichiers", "*.*")])
		if not f:
			return
		self.chemin_source = f
		try:
			from PIL import Image, ImageTk
			Image.MAX_IMAGE_PIXELS = None
			img = Image.open(f)
			img.thumbnail((200, 200))
			photo = ImageTk.PhotoImage(img)
			self.canvas_apercu_bmp.delete("all")
			self.canvas_apercu_bmp.create_image(105, 105, image=photo)
			self.canvas_apercu_bmp.image = photo
			del img
			self.lbl_apercu.config(text=os.path.basename(f), foreground="#000000")
			from PIL import Image
			Image.MAX_IMAGE_PIXELS = None
			img_size = Image.open(f)
			self.lbl_taille.config(text=f"Taille : {img_size.width}x{img_size.height}")
			del img_size
			self.log(f"Image chargée : {f}")
		except Exception as e:
			self.log(f"Erreur chargement : {e}")
			messagebox.showerror("Erreur", str(e))

	def toggle_options_texte(self):
		if self.var_texte.get():
			self.options_texte.pack(fill="x", pady=(5, 0))
		else:
			self.options_texte.pack_forget()

	def choisir_couleur_texte(self):
		couleur = colorchooser.askcolor(title="Choisir la couleur du texte",
										initialcolor=self.couleur_texte)
		if couleur and couleur[1]:
			self.couleur_texte = couleur[1]
			self.lbl_couleur_box.config(bg=self.couleur_texte)

	def appliquer_texte(self, path, texte, taille, pos_v, pos_h, couleur_hex):
		"""Dessine le texte sur l'image et restaure les pixels blancs d'origine (comme le HTML)."""
		from PIL import Image, ImageDraw, ImageFont
		import numpy as np
		Image.MAX_IMAGE_PIXELS = None

		img = Image.open(path).convert("RGB")
		largeur, hauteur = img.size
		arr = np.array(img, dtype=np.uint8)

		# Mémoriser les pixels blancs (le HTML les met en transparence puis les restaure)
		masque_blanc = (arr[:, :, 0] == 255) & (arr[:, :, 1] == 255) & (arr[:, :, 2] == 255)

		draw = ImageDraw.Draw(img)
		font = None
		for candidate in ("arial.ttf", "C:/Windows/Fonts/arial.ttf",
						  "C:/Windows/Fonts/calibri.ttf", "C:/Windows/Fonts/tahoma.ttf"):
			try:
				font = ImageFont.truetype(candidate, taille)
				break
			except Exception:
				continue
		if font is None:
			try:
				font = ImageFont.load_default(size=taille)
			except TypeError:
				font = ImageFont.load_default()
			except Exception:
				font = ImageFont.load_default()

		bbox = draw.textbbox((0, 0), texte, font=font)
		texte_w = bbox[2] - bbox[0]
		texte_h = bbox[3] - bbox[1]

		if pos_h == "left":
			x = taille
		elif pos_h == "right":
			x = largeur - texte_w - taille
		else:
			x = max(0, (largeur - texte_w) // 2)

		if pos_v == "up":
			y = taille
		elif pos_v == "down":
			y = hauteur - texte_h - taille
		else:
			y = max(0, (hauteur - texte_h) // 2)

		r = int(couleur_hex[1:3], 16)
		g = int(couleur_hex[3:5], 16)
		b = int(couleur_hex[5:7], 16)

		draw.text((x, y), texte, font=font, fill=(r, g, b))

		# Restaurer les pixels blancs à leur position d'origine
		arr2 = np.array(img, dtype=np.uint8)
		arr2[masque_blanc] = [255, 255, 255]
		Image.fromarray(arr2, "RGB").save(path)

	def decoder(self):
		f = self.chemin_source or filedialog.askopenfilename(
			filetypes=[("Images", EXT_FILTER_STR), ("Tous les fichiers", "*.*")])
		if not f:
			return

		self.console.delete("1.0", "end")
		self.set_prog(0)
		self.log(f"Décodage de : {f}")

		def travailler():
			t0 = time.time()
			try:
				# Étape 1 : ouverture + taille (sans charger tout)
				self.after(0, lambda: self.log("Ouverture de l'image..."))
				from PIL import Image, ImageTk
				Image.MAX_IMAGE_PIXELS = None
				img = Image.open(f)
				larg, haut = img.size
				self.after(0, lambda: self.log(f"Taille : {larg}x{haut}"))
				self.after(0, lambda: self.lbl_taille.config(text=f"Taille : {larg}x{haut}"))
				self.after(0, lambda: self.set_prog_safe(20, "Ouverture..."))
				del img

				# Aperçu de l'image source (réduite)
				def montrer_aperçu():
					try:
						img_prev = Image.open(f)
						img_prev.thumbnail((200, 200))
						photo = ImageTk.PhotoImage(img_prev)
						self.canvas_apercu_bmp.delete("all")
						self.canvas_apercu_bmp.create_image(105, 105, image=photo)
						self.canvas_apercu_bmp.image = photo
						del img_prev
					except Exception:
						pass
				self.after(0, montrer_aperçu)

				# Étape 2 : enregistrement (archive 7z ou ZIP, save comme un téléchargement)
				nom_suggeré = os.path.basename(f) + ".7z"
				dst = filedialog.asksaveasfilename(defaultextension=".7z",
												   initialfile=nom_suggeré,
												   title="Enregistrer l'archive décodée",
												   filetypes=[("Archive 7z", "*.7z"), ("Archive ZIP", "*.zip"), ("Tous les fichiers", "*.*")])
				if not dst:
					self.after(0, lambda: self.set_prog_safe(0, "Annulé."))
					self.after(0, lambda: self.log("Enregistrement annulé."))
					return

				# Étape 3 : extraction bits -> octets -> archive, bande par bande
				self.after(0, lambda: self.set_prog_safe(40, "Extraction bits en bandes..."))
				def prog(v):
					self.after(0, lambda: self.set_prog_safe(v, "Extraction bits en bandes..."))
				decoder_archive_stream(f, dst, progress=prog)
				format_archive = "ZIP" if os.path.splitext(dst)[1].lower() == ".zip" else "7z"
				ecoule = time.time() - t0
				self.after(0, lambda: self.log(f"Archive {format_archive} créée : {dst}  [{duree(ecoule)}]"))
				self.after(0, lambda: self.status.config(text=f"Décodé : {larg}x{haut}"))
				self.after(0, lambda: self.set_prog_safe(100, "Terminé."))
				self.after(0, lambda: messagebox.showinfo("Succès", f"Fichier reconstruit dans l'archive 7z :\n{dst}"))

			except Exception as e:
				self.after(0, lambda: self.set_prog_safe(0, "Erreur."))
				self.after(0, lambda: self.log(f"Erreur : {e}"))
				self.after(0, lambda: messagebox.showerror("Erreur", str(e)))

		threading.Thread(target=travailler, daemon=True).start()

	def generer(self):
		dst = filedialog.asksaveasfilename(defaultextension=".png", initialfile="motif_carres.png")
		if not dst:
			return

		def travailler():
			try:
				from PIL import Image
				Image.MAX_IMAGE_PIXELS = None
				if self.chemin_source:
					img = Image.open(self.chemin_source)
					img.load()
					larg, haut = img.size
					del img
					self.after(0, lambda: self.log(f"Image sélectionnée : {self.chemin_source}"))
					self.after(0, lambda: self.log(f"Taille réelle : {larg}x{haut}"))
					self.after(0, lambda: self.lbl_taille.config(text=f"Taille : {larg}x{haut}"))
				else:
					larg, haut = 400, 300
					self.after(0, lambda: self.log("Aucune image sélectionnée : motif par défaut 400x300"))
					self.after(0, lambda: self.lbl_taille.config(text="Taille : 400x300 (défaut)"))
				self.set_prog_safe(20, "Génération du motif...")
				img = generer_motif_carre_stream(larg, haut)
				self.set_prog_safe(70, "Sauvegarde...")
				img.save(dst)
				self.log(f"Motif généré : {dst}")
				self.status.config(text=f"Motif généré : {larg}x{haut}")
				self.set_prog_safe(100, "Terminé.")
			except Exception as e:
				self.set_prog_safe(0, "Erreur.")
				self.log(f"Erreur : {e}")
				messagebox.showerror("Erreur", str(e))

		self.set_prog(0)
		threading.Thread(target=travailler, daemon=True).start()

	def encoder_fichier(self):
		"""Encode un fichier binaire (zip, 7z, etc.) en image bitmap (1 bit/pixel) en flux."""
		f = filedialog.askopenfilename(
			title="Choisir un fichier à encoder",
			filetypes=[("Tous les fichiers", "*.*"), ("Archives", "*.zip *.7z *.rar"), ("Binaires", "*.bin *.dat")]
		)
		if not f:
			return

		dst = filedialog.asksaveasfilename(
			defaultextension=".png",
			initialfile=os.path.splitext(os.path.basename(f))[0] + "_encode.png",
			title="Enregistrer l'image encodée",
			filetypes=[("PNG", "*.png"), ("BMP", "*.bmp"), ("JPEG", "*.jpg *.jpeg"), ("Tous les fichiers", "*.*")]
		)
		if not dst:
			return

		self.console.delete("1.0", "end")
		self.set_prog(0)
		self.log(f"Encodage de : {f}")

		def travailler():
			try:
				self.after(0, lambda: self.log("Encodage par flux (mémoire constante)..."))
				self.after(0, lambda: self.set_prog_safe(10, "Lecture..."))

				taille_fichier = os.path.getsize(f)
				nb_bits = taille_fichier * 8
				image_size = int(nb_bits ** 0.5) + 1

				def prog(v):
					self.after(0, lambda: self.set_prog_safe(v, "Encodage par flux..."))

				image_size = encoder_fichier_stream(f, dst, progress=prog)
				if self.var_texte.get():
					texte = self.ent_texte.get("1.0", "end-1c").strip()
					if texte:
						self.after(0, lambda: self.log("Application du texte coloré..."))
						self.after(0, lambda: self.set_prog_safe(90, "Application du texte..."))
						self.appliquer_texte(dst, texte, int(self.sp_taille.get()),
											 self.combo_pos_v.get(), self.combo_pos_h.get(),
											 self.couleur_texte)
				self.after(0, lambda: self.set_prog_safe(100, "Terminé."))
				self.after(0, lambda: self.log(f"Image encodée sauvegardée : {dst} ({image_size}x{image_size})"))
				self.after(0, lambda: self.status.config(text=f"Encodé : {image_size}x{image_size}"))
				self.after(0, lambda: messagebox.showinfo("Succès", f"Fichier encodé en image :\n{dst}\nTaille : {image_size}x{image_size}"))

			except Exception as e:
				err = str(e)
				self.after(0, lambda: self.set_prog_safe(0, "Erreur."))
				self.after(0, lambda: self.log(f"Erreur : {err}"))
				self.after(0, lambda err=err: messagebox.showerror("Erreur", err))

		threading.Thread(target=travailler, daemon=True).start()


class OngletComparaison(OngletBase):
	def __init__(self, parent, app):
		super().__init__(parent, app, "Comparaison d'images")
		self.preview_img1 = None
		self.preview_img2 = None
		self.preview_result = None
		self.couleur_opaque = (0, 0, 0)

	def construire(self):
		cadre = ttk.Frame(self, padding=20)
		cadre.pack(fill="both", expand=True)

		ttk.Label(cadre, text="Comparaison d'images avec transparence",
				  font=("Segoe UI", 13, "bold")).pack(pady=(0, 10))

		self.var_img1 = tk.StringVar()
		self.var_img2 = tk.StringVar()

		ttk.Label(cadre, text="Image 1 :").pack(anchor="w")
		ttk.Entry(cadre, textvariable=self.var_img1, width=70).pack(fill="x", pady=4)
		ttk.Button(cadre, text="Parcourir", command=lambda: self.choisir(self.var_img1, 1)).pack(anchor="w", pady=2)

		ttk.Label(cadre, text="Image 2 :").pack(anchor="w", pady=(12, 0))
		ttk.Entry(cadre, textvariable=self.var_img2, width=70).pack(fill="x", pady=4)
		ttk.Button(cadre, text="Parcourir", command=lambda: self.choisir(self.var_img2, 2)).pack(anchor="w", pady=2)

		ttk.Label(cadre, text="Transparence (%) :").pack(anchor="w", pady=(12, 0))
		self.var_trans = tk.IntVar(value=40)
		self.var_trans.trace_add("write", lambda *a: self.lbl_trans.config(text=f"{self.var_trans.get()}%"))
		ttk.Scale(cadre, from_=0, to=100, variable=self.var_trans, orient="horizontal").pack(fill="x", pady=4)
		self.lbl_trans = ttk.Label(cadre, text="40%", font=("Segoe UI", 10, "bold"))
		self.lbl_trans.pack()

		# Options couleur avec transparence
		opt_frame = ttk.Frame(cadre)
		opt_frame.pack(anchor="w", pady=(10, 0))
		self.var_util_couleur = tk.BooleanVar(value=False)
		ttk.Checkbutton(opt_frame, text="Appliquer couleur de transparence", variable=self.var_util_couleur).pack(side="left")
		ttk.Button(opt_frame, text="Palette de couleur", command=self.choisir_couleur).pack(side="left", padx=10)
		self.lbl_couleur = ttk.Label(opt_frame, text="Noir (0,0,0)", foreground="#555555")
		self.lbl_couleur.pack(side="left", padx=10)

		# Nouveau / comparer
		btn_frame = ttk.Frame(cadre)
		btn_frame.pack(pady=14)
		ttk.Button(btn_frame, text="Nouvelle image", command=self.nouvelle_image).pack(side="left", padx=8)
		ttk.Button(btn_frame, text="Comparer", command=self.comparer).pack(side="left", padx=8)

		# Aperçus des images
		cadre_aperçus = ttk.Frame(cadre)
		cadre_aperçus.pack(pady=10)

		# Image 1
		frame1 = ttk.LabelFrame(cadre_aperçus, text="Image 1", padding=5)
		frame1.grid(row=0, column=0, padx=5)
		self.canvas_img1 = tk.Canvas(frame1, width=210, height=210, bg="#1a1a1a", highlightthickness=0)
		self.canvas_img1.pack()

		# Image 2
		frame2 = ttk.LabelFrame(cadre_aperçus, text="Image 2", padding=5)
		frame2.grid(row=0, column=1, padx=5)
		self.canvas_img2 = tk.Canvas(frame2, width=210, height=210, bg="#1a1a1a", highlightthickness=0)
		self.canvas_img2.pack()

		# Résultat
		frame3 = ttk.LabelFrame(cadre_aperçus, text="Résultat", padding=5)
		frame3.grid(row=0, column=2, padx=5)
		self.canvas_result = tk.Canvas(frame3, width=210, height=210, bg="#1a1a1a", highlightthickness=0)
		self.canvas_result.pack()

		self.status = ttk.Label(cadre, text="", font=("Segoe UI", 10, "bold"))
		self.status.pack(pady=6)
		self.prog = ttk.Progressbar(cadre, mode="determinate", maximum=100, length=500)
		self.prog.pack(pady=2)
		self.lbl_prog = ttk.Label(cadre, text="0%", font=("Segoe UI", 11, "bold"))
		self.lbl_prog.pack()

		# Console / suivi de progression (comme DecodeBmp)
		ttk.Label(cadre, text="Console / progression :").pack(anchor="w")
		self.console = tk.Text(cadre, height=8, width=70, bg="#1a1a1a", fg="#00ff00",
							   insertbackground="white", font=("Consolas", 9))
		self.console.pack(pady=4, fill="x")

	def choisir_couleur(self):
		couleur = colorchooser.askcolor(title="Choisir la couleur de transparence", initialcolor=self.couleur_opaque)
		if couleur and couleur[0]:
			self.couleur_opaque = tuple(int(c) for c in couleur[0])
			hexc = "#{:02x}{:02x}{:02x}".format(*self.couleur_opaque)
			self.lbl_couleur.config(text=f"Couleur : {hexc}", foreground=hexc)

	def log(self, texte):
		self.console.insert("end", texte + "\n")
		self.console.see("end")
		self.update_idletasks()

	def set_prog_safe(self, valeur, texte=""):
		"""Mise à jour thread-safe de la progression."""
		self.after(0, lambda: self._set_prog(valeur, texte))

	def _set_prog(self, valeur, texte=""):
		if hasattr(self, 'prog'):
			self.prog["value"] = valeur
		if hasattr(self, 'lbl_prog'):
			self.lbl_prog.config(text=f"{int(valeur)}%")
		if texte:
			self.status.config(text=texte)
		self.update_idletasks()

	def nouvelle_image(self):
		self.var_img1.set("")
		self.var_img2.set("")
		self.canvas_img1.delete("all")
		self.canvas_img2.delete("all")
		self.canvas_result.delete("all")
		self.preview_img1 = None
		self.preview_img2 = None
		self.preview_result = None
		self.set_prog(0)
		self.status.config(text="")
		if hasattr(self, 'console'):
			self.console.delete("1.0", "end")

	def choisir(self, var, num):
		f = filedialog.askopenfilename(filetypes=[("Images", EXT_FILTER_STR), ("Tous les fichiers", "*.*")])
		if f:
			var.set(f)
			self.charger_apercu(f, num)

	def charger_apercu(self, path, num):
		try:
			from PIL import Image, ImageTk
			Image.MAX_IMAGE_PIXELS = None
			img = Image.open(path)
			img.thumbnail((200, 200))
			photo = ImageTk.PhotoImage(img)
			if num == 1:
				self.canvas_img1.delete("all")
				self.canvas_img1.create_image(105, 105, image=photo)
				self.canvas_img1.image = photo
				self.preview_img1 = photo
			elif num == 2:
				self.canvas_img2.delete("all")
				self.canvas_img2.create_image(105, 105, image=photo)
				self.canvas_img2.image = photo
				self.preview_img2 = photo
			del img
		except Exception as e:
			self.status.config(text=f"Aperçu indisponible : {e}")

	def comparer(self):
		if not self.var_img1.get() or not self.var_img2.get():
			messagebox.showwarning("Images manquantes", "Sélectionnez les deux images.")
			return

		def travailler():
			try:
				self.set_prog(0)
				if hasattr(self, 'console'):
					self.console.delete("1.0", "end")
					self.log(f"Comparaison : {self.var_img1.get()}")
					self.log(f"            : {self.var_img2.get()}")

				def prog(v):
					self.after(0, lambda: self.set_prog_safe(v, "Comparaison par bandes..."))

				utiliser = self.var_util_couleur.get()
				diff = comparer_images(self.var_img1.get(), self.var_img2.get(),
									   self.var_trans.get(),
									   utiliser_couleur=utiliser,
									   couleur=self.couleur_opaque,
									   progress=prog)
				if hasattr(self, 'console'):
					self.log("Comparaison terminée.")
				self.set_prog(80)
				dst = filedialog.asksaveasfilename(defaultextension=".png")
				if dst:
					diff.save(dst)
					self.set_prog(100)
					try:
						from PIL import Image, ImageTk
						Image.MAX_IMAGE_PIXELS = None
						img_r = Image.open(dst)
						img_r.thumbnail((200, 200))
						photo_r = ImageTk.PhotoImage(img_r)
						self.canvas_result.delete("all")
						self.canvas_result.create_image(105, 105, image=photo_r)
						self.canvas_result.image = photo_r
						self.preview_result = photo_r
						del img_r
					except Exception:
						pass
					self.status.config(text="Comparaison enregistrée")
					if hasattr(self, 'console'):
						self.log(f"Résultat sauvegarde : {dst}")
				else:
					self.set_prog(0)
			except Exception as e:
				self.set_prog(0)
				messagebox.showerror("Erreur", str(e))

		self.set_prog(0)
		threading.Thread(target=travailler, daemon=True).start()

	def encoder_fichier(self):
		"""Encode un fichier binaire (zip, 7z, etc.) en image bitmap (1 bit/pixel) en flux."""
		f = filedialog.askopenfilename(
			title="Choisir un fichier à encoder",
			filetypes=[("Tous les fichiers", "*.*"), ("Archives", "*.zip *.7z *.rar"), ("Binaires", "*.bin *.dat")]
		)
		if not f:
			return

		dst = filedialog.asksaveasfilename(
			defaultextension=".png",
			initialfile=os.path.splitext(os.path.basename(f))[0] + "_encode.png",
			title="Enregistrer l'image encodée",
			filetypes=[("PNG", "*.png"), ("BMP", "*.bmp"), ("JPEG", "*.jpg *.jpeg"), ("Tous les fichiers", "*.*")]
		)
		if not dst:
			return

		self.set_prog(0)
		self.status.config(text=f"Encodage : {os.path.basename(f)}")

		def travailler():
			try:
				self.after(0, lambda: self.status.config(text=f"Lecture par flux : {os.path.basename(f)}"))
				self.after(0, lambda: self.set_prog_safe(10, "Lecture..."))

				taille_fichier = os.path.getsize(f)
				nb_bits = taille_fichier * 8
				image_size = int(nb_bits ** 0.5) + 1

				def prog(v):
					self.after(0, lambda: self.set_prog_safe(v, "Encodage par flux..."))

				image_size = encoder_fichier_stream(f, dst, progress=prog)
				self.after(0, lambda: self.set_prog_safe(100, "Terminé."))
				self.after(0, lambda: self.status.config(text=f"Encodé : {image_size}x{image_size} -> {dst}"))
				self.after(0, lambda: messagebox.showinfo("Succès", f"Fichier encodé en image :\n{dst}\nTaille : {image_size}x{image_size}"))

			except Exception as e:
				self.after(0, lambda: self.set_prog_safe(0, "Erreur."))
				self.after(0, lambda: messagebox.showerror("Erreur", str(e)))

		threading.Thread(target=travailler, daemon=True).start()

	def extraire_bits(self):
		"""Extrait les bits d'une image (luminosité < 128 -> 1) et sauve en fichier binaire.
		Extraction par bandes (streaming, mémoire constante) comme DecodeBmp."""
		f = filedialog.askopenfilename(
			title="Choisir une image à décoder",
			filetypes=[("Images", EXT_FILTER_STR), ("Tous les fichiers", "*.*")]
		)
		if not f:
			return

		dst = filedialog.asksaveasfilename(
			defaultextension=".bin",
			initialfile=os.path.splitext(os.path.basename(f))[0] + "_extracted.bin",
			title="Enregistrer les bits extraits",
			filetypes=[("Binaire", "*.bin"), ("Tous les fichiers", "*.*")]
		)
		if not dst:
			return

		self.set_prog(0)
		self.status.config(text=f"Extraction : {os.path.basename(f)}")

		def travailler():
			try:
				self.after(0, lambda: self.status.config(text=f"Ouverture : {os.path.basename(f)}"))
				self.after(0, lambda: self.set_prog_safe(10, "Ouverture..."))

				from PIL import Image
				Image.MAX_IMAGE_PIXELS = None
				import numpy as np

				img = Image.open(f)
				largeur, hauteur = img.size
				total_pixels = largeur * hauteur
				del img

				self.after(0, lambda: self.set_prog_safe(20, "Extraction bits en bandes..."))

				fd, tmp_out = tempfile.mkstemp(suffix=".out")
				os.close(fd)

				try:
					with open(tmp_out, "wb") as out:
						acc = 0
						nb_bits = 0
						pixels_vus = 0
						strip_rows = 256
						img = Image.open(f)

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
							self.after(0, lambda v=min(100, int(pixels_vus / total_pixels * 100)): self.set_prog_safe(v, "Extraction..."))

						if nb_bits > 0:
							acc <<= (8 - nb_bits)
							out.write(bytes((acc,)))

						img.close()

					shutil.copyfile(tmp_out, dst)
					self.after(0, lambda: self.set_prog_safe(100, "Terminé."))
					self.after(0, lambda: self.status.config(text=f"Extraits : {os.path.basename(dst)}"))
					self.after(0, lambda: messagebox.showinfo("Succès", f"Bits extraits vers :\n{dst}"))

				finally:
					if os.path.exists(tmp_out):
						os.remove(tmp_out)

			except Exception as e:
				self.after(0, lambda: self.set_prog_safe(0, "Erreur."))
				self.after(0, lambda: messagebox.showerror("Erreur", str(e)))

		threading.Thread(target=travailler, daemon=True).start()


class OngletCamera(OngletBase):
	def __init__(self, parent, app):
		super().__init__(parent, app, "Caméra - Recadrage perspective")
		self.cap = None
		self.preview_active = False
		self.preview_image = None

	def construire(self):
		cadre = ttk.Frame(self, padding=20)
		cadre.pack(fill="both", expand=True)

		ttk.Label(cadre, text="Caméra : Détecter zone quadrilatérale et recadrer en perspective",
				  font=("Segoe UI", 13, "bold")).pack(pady=(0, 10))

		btn_frame = ttk.Frame(cadre)
		btn_frame.pack(pady=12)
		ttk.Button(btn_frame, text="Démarrer caméra", command=self.demarrer).pack(side="left", padx=5)
		ttk.Button(btn_frame, text="Aperçu en direct", command=self.aperçu_direct).pack(side="left", padx=5)
		ttk.Button(btn_frame, text="Capturer & recadrer", command=self.capturer).pack(side="left", padx=5)

		self.status = ttk.Label(cadre, text="", font=("Segoe UI", 10, "bold"))
		self.status.pack(pady=14)
		self.canvas_video = tk.Canvas(cadre, width=330, height=250, bg="#000000", highlightthickness=0)
		self.canvas_video.pack(pady=8)

	def demarrer(self):
		try:
			import cv2
			if self.cap is not None:
				try:
					self.cap.release()
				except Exception:
					pass
			self.cap = cv2.VideoCapture(0)
			if not self.cap.isOpened():
				raise RuntimeError("Impossible d'ouvrir la caméra")
			self.status.config(text="Caméra démarrée")
		except Exception as e:
			messagebox.showerror("Erreur", str(e))

	def aperçu_direct(self):
		"""Affiche un flux vidéo en direct dans le canvas."""
		if not self.cap:
			messagebox.showwarning("Caméra", "Démarrez la caméra d'abord.")
			return
		if self.preview_active:
			self.preview_active = False
			return
		self.preview_active = True
		self._boucle_apercu()

	def _boucle_apercu(self):
		if not self.preview_active or not self.cap:
			return
		try:
			import cv2
			from PIL import Image, ImageTk
			Image.MAX_IMAGE_PIXELS = None
			ret, frame = self.cap.read()
			if ret:
				rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
				img = Image.fromarray(rgb)
				img.thumbnail((300, 225))
				photo = ImageTk.PhotoImage(img)
				self.canvas_video.delete("all")
				self.canvas_video.create_image(165, 125, image=photo)
				self.canvas_video.image = photo
				self.preview_image = photo
		except Exception:
			pass
		if self.preview_active:
			self.after(30, self._boucle_apercu)

	def capturer(self):
		if not self.cap:
			messagebox.showwarning("Caméra", "Démarrez la caméra d'abord.")
			return
		try:
			import cv2
			import numpy as np
			# Arrête l'aperçu en direct pendant la capture
			etait_actif = self.preview_active
			self.preview_active = False
			ret, frame = self.cap.read()
			if not ret:
				raise RuntimeError("Échec de la capture")
			gris = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
			flou = cv2.GaussianBlur(gris, (5, 5), 0)
			bordures = cv2.Canny(flou, 50, 150)
			contours, _ = cv2.findContours(bordures, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
			contours = sorted(contours, key=cv2.contourArea, reverse=True)
			pts = None
			for c in contours[:5]:
				perimetre = cv2.arcLength(c, True)
				approx = cv2.approxPolyDP(c, 0.02 * perimetre, True)
				if len(approx) == 4:
					pts = approx.reshape(4, 2).astype(np.float32)
					break
			if pts is not None:
				s = pts.sum(axis=1)
				diff = np.diff(pts, axis=1)
				hl = pts[np.argmin(s)]
				hd = pts[np.argmin(diff)]
				bd = pts[np.argmax(s)]
				bg = pts[np.argmax(diff)]
				pts = np.array([hl, hd, bd, bg], dtype=np.float32)
				(hl, hd, bd, bg) = pts
				larg_bas = np.linalg.norm(bd - bg)
				larg_haut = np.linalg.norm(hd - hl)
				larg = int(max(larg_bas, larg_haut))
				haut_gauche = np.linalg.norm(hl - bg)
				haut_droite = np.linalg.norm(hd - bd)
				haut = int(max(haut_gauche, haut_droite))
				destination = np.array([[0, 0], [larg - 1, 0], [larg - 1, haut - 1], [0, haut - 1]], dtype=np.float32)
				matrice = cv2.getPerspectiveTransform(pts, destination)
				frame = cv2.warpPerspective(frame, matrice, (larg, haut))
			self.afficher_frame_camera(frame)
			dst = filedialog.asksaveasfilename(defaultextension=".png")
			if dst:
				cv2.imwrite(dst, frame)
				self.status.config(text="Image enregistrée")
			# Redémarre l'aperçu si il était actif
			if etait_actif:
				self.preview_active = True
				self.after(100, self._boucle_apercu)
		except Exception as e:
			messagebox.showerror("Erreur", str(e))

	def afficher_frame_camera(self, frame):
		try:
			from PIL import Image, ImageTk
			Image.MAX_IMAGE_PIXELS = None
			rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
			img = Image.fromarray(rgb)
			img.thumbnail((300, 225))
			photo = ImageTk.PhotoImage(img)
			self.canvas_video.delete("all")
			self.canvas_video.create_image(165, 125, image=photo)
			self.canvas_video.image = photo
			self.preview_image = photo
		except Exception:
			pass


class OngletRecadrage(OngletBase):
	def __init__(self, parent, app):
		super().__init__(parent, app, "Recadrage exact (sans contour noir)")

	def construire(self):
		cadre = ttk.Frame(self, padding=20)
		cadre.pack(fill="both", expand=True)

		ttk.Label(cadre, text="Recadrage exact : supprime le contour noir autour de l'image",
				  font=("Segoe UI", 13, "bold")).pack(pady=(0, 10))

		ttk.Button(cadre, text="Choisir image", command=self.recadrer).pack(pady=14)
		self.status = ttk.Label(cadre, text="", font=("Segoe UI", 10, "bold"))
		self.status.pack(pady=8)

	def recadrer(self):
		f = filedialog.askopenfilename(filetypes=[("Images", EXT_FILTER_STR), ("Tous les fichiers", "*.*")])
		if not f:
			return
		dst = filedialog.asksaveasfilename(defaultextension=".png")
		if not dst:
			return
		try:
			import cv2
			import numpy as np
			img = cv2.imread(f)
			if img is None:
				raise ValueError(f"Impossible de lire l'image : {f}")
			if len(img.shape) == 3:
				gris = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
			else:
				gris = img
			_, masque = cv2.threshold(gris, 10, 255, cv2.THRESH_BINARY)
			contours, _ = cv2.findContours(masque, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
			if not contours:
				cv2.imwrite(dst, img)
			else:
				c = max(contours, key=cv2.contourArea)
				x, y, w, h = cv2.boundingRect(c)
				cv2.imwrite(dst, img[y:y + h, x:x + w])
			self.status.config(text="Recadré et enregistré")
		except Exception as e:
			messagebox.showerror("Erreur", str(e))


class OngletVideo(OngletBase):
	def __init__(self, parent, app):
		super().__init__(parent, app, "Caméra/Vidéo - Recadrage exact")

	def construire(self):
		cadre = ttk.Frame(self, padding=20)
		cadre.pack(fill="both", expand=True)

		ttk.Label(cadre, text="Vidéo : Ouvrir et compter les frames",
				  font=("Segoe UI", 13, "bold")).pack(pady=(0, 10))

		ttk.Button(cadre, text="Ouvrir vidéo", command=self.ouvrir).pack(pady=14)
		self.status = ttk.Label(cadre, text="", font=("Segoe UI", 10, "bold"))
		self.status.pack(pady=8)
		self.canvas_video = tk.Canvas(cadre, width=330, height=250, bg="#000000", highlightthickness=0)
		self.canvas_video.pack(pady=8)

	def ouvrir(self):
		f = filedialog.askopenfilename(filetypes=[("Vidéo", "*.mp4 *.avi *.mov *.mkv"), ("Tous les fichiers", "*.*")])
		if not f:
			return
		try:
			import cv2
			cap = cv2.VideoCapture(f)
			total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
			ret, frame = cap.read()
			cap.release()
			self.status.config(text=f"{total} frame(s) détectée(s)")
			if ret:
				self.afficher_frame_video(frame)
		except Exception as e:
			messagebox.showerror("Erreur", str(e))

	def afficher_frame_video(self, frame):
		try:
			from PIL import Image, ImageTk
			Image.MAX_IMAGE_PIXELS = None
			rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
			img = Image.fromarray(rgb)
			img.thumbnail((300, 225))
			photo = ImageTk.PhotoImage(img)
			self.canvas_video.delete("all")
			self.canvas_video.create_image(165, 125, image=photo)
			self.canvas_video.image = photo
		except Exception:
			pass


class OngletExtractionVideo(OngletBase):
	def __init__(self, parent, app):
		super().__init__(parent, app, "Extraction images uniques (chunks)")

	def construire(self):
		cadre = ttk.Frame(self, padding=20)
		cadre.pack(fill="both", expand=True)

		ttk.Label(cadre, text="Extraction images uniques d'une vidéo par chunks (>25 Mo)",
				  font=("Segoe UI", 13, "bold")).pack(pady=(0, 10))

		ttk.Button(cadre, text="Choisir vidéo", command=self.extraire).pack(pady=8)
		self.prog = ttk.Progressbar(cadre, mode="determinate", maximum=100, length=500)
		self.prog.pack(pady=2)
		self.lbl_prog = ttk.Label(cadre, text="0%", font=("Segoe UI", 11, "bold"))
		self.lbl_prog.pack()
		self.status = ttk.Label(cadre, text="", font=("Segoe UI", 10, "bold"))
		self.status.pack(pady=10)

	def extraire(self):
		f = filedialog.askopenfilename(filetypes=[("Vidéo", "*.mp4 *.avi *.mov *.mkv"), ("Tous les fichiers", "*.*")])
		if not f:
			return
		d = filedialog.askdirectory(title="Dossier de sortie")
		if not d:
			return
		try:
			import cv2
			os.makedirs(d, exist_ok=True)
			cap = cv2.VideoCapture(f)
			if not cap.isOpened():
				raise ValueError(f"Impossible d'ouvrir la vidéo : {f}")
			fps = cap.get(cv2.CAP_PROP_FPS)
			total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
			gros = est_gros_fichier(f)
			index = 0
			extraites = 0
			dernier_hash = None
			self.set_prog(0)
			while True:
				ret, frame = cap.read()
				if not ret:
					break
				if index % max(1, int(fps)) != 0:
					index += 1
					continue
				gris = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
				gris = cv2.resize(gris, (64, 64))
				h = hash(gris.tobytes())
				if dernier_hash is not None and abs(h - dernier_hash) < 5000:
					index += 1
					continue
				nom = f"frame_{index:06d}.jpg"
				path = os.path.join(d, nom)
				if gros:
					_, tampon = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
					with open(path, "wb") as f_out:
						for i in range(0, len(tampon), CHUNK_SIZE):
							f_out.write(tampon[i:i + CHUNK_SIZE])
				else:
					cv2.imwrite(path, frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
				dernier_hash = h
				extraites += 1
				index += 1
				if total_frames > 0:
					self.set_prog(min(99, (index / total_frames) * 100))
				self.status.config(text=f"Extraction... {extraites} image(s) / {index}/{total_frames} frames")
				self.update_idletasks()
			cap.release()
			self.set_prog(100)
			self.status.config(text=f"{extraites} image(s) extraite(s) dans {d}")
		except Exception as e:
			self.set_prog(0)
			messagebox.showerror("Erreur", str(e))


class OngletPixelAdjuster(OngletBase):
	def __init__(self, parent, app):
		super().__init__(parent, app, "Ajusteur Pixel Pair/Impair")

	def construire(self):
		cadre = ttk.Frame(self, padding=20)
		cadre.pack(fill="both", expand=True)

		ttk.Label(cadre, text="Ajusteur Pixel : largeur et hauteur Pair ou Impair",
				  font=("Segoe UI", 13, "bold")).pack(pady=(0, 10))

		self.var_mode = tk.StringVar(value="pair")
		ttk.Radiobutton(cadre, text="Pair", variable=self.var_mode, value="pair").pack(anchor="w", pady=4)
		ttk.Radiobutton(cadre, text="Impair", variable=self.var_mode, value="impair").pack(anchor="w", pady=4)

		ttk.Button(cadre, text="Ajuster l'image", command=self.ajuster).pack(pady=16)
		self.status = ttk.Label(cadre, text="", font=("Segoe UI", 10, "bold"))
		self.status.pack(pady=8)

	def ajuster(self):
		f = filedialog.askopenfilename(filetypes=[("Images", EXT_FILTER_STR), ("Tous les fichiers", "*.*")])
		if not f:
			return
		dst = filedialog.asksaveasfilename(defaultextension=".png")
		if not dst:
			return
		try:
			from PIL import Image
			Image.MAX_IMAGE_PIXELS = None
			img = Image.open(f)
			largeur, hauteur = img.width, img.height
			mode = self.var_mode.get()
			if mode == "pair":
				largeur = largeur if largeur % 2 == 0 else largeur + 1
				hauteur = hauteur if hauteur % 2 == 0 else hauteur + 1
			else:
				largeur = largeur if largeur % 2 == 1 else largeur + 1
				hauteur = hauteur if hauteur % 2 == 1 else hauteur + 1
			if (largeur, hauteur) != (img.width, img.height):
				img = img.resize((largeur, hauteur), Image.LANCZOS)
			img.save(dst)
			self.status.config(text=f"Ajusté : {largeur}x{hauteur}")
		except Exception as e:
			messagebox.showerror("Erreur", str(e))


class OngletCaesarCipher(OngletBase):
	def __init__(self, parent, app):
		super().__init__(parent, app, "Caesar Cipher Stream (gros fichiers)")
		self.preview_image = None

	def construire(self):
		cadre = ttk.Frame(self, padding=20)
		cadre.pack(fill="both", expand=True)

		ttk.Label(cadre, text="Caesar Cipher : chiffrement / déchiffrement par flux par blocs (>25 Mo)",
				  font=("Segoe UI", 13, "bold")).pack(pady=(0, 10))

		ttk.Label(cadre, text="Fichier :").pack(anchor="w")
		self.var_fichier = tk.StringVar()
		ttk.Entry(cadre, textvariable=self.var_fichier, width=70).pack(fill="x", pady=6)
		ttk.Button(cadre, text="Parcourir", command=self.choisir).pack(anchor="w", pady=4)

		ttk.Label(cadre, text="Clé (décalage 0-255) :").pack(anchor="w", pady=(12, 0))
		self.var_cle = tk.IntVar(value=13)
		self.lbl_cle = ttk.Label(cadre, text="Valeur : 13")
		self.lbl_cle.pack(anchor="w")
		ttk.Scale(cadre, from_=0, to=255, variable=self.var_cle, orient="horizontal",
				  command=self.on_cle_change).pack(fill="x", pady=4)

		ttk.Label(cadre, text="Type d'encodage :").pack(anchor="w", pady=(12, 0))
		self.var_type = tk.StringVar(value="César")
		types_enc = ["Hex", "Base64", "César", "Hex Base64", "Base64 César", "Hex César", "Hex → Base64 → César"]
		self.combo_type = ttk.Combobox(cadre, textvariable=self.var_type, values=types_enc,
									   state="readonly", width=30)
		self.combo_type.pack(anchor="w", pady=4)

		btn_frame = ttk.Frame(cadre)
		btn_frame.pack(pady=16)
		ttk.Button(btn_frame, text="Chiffrer", command=self.chiffrer).pack(side="left", padx=8)
		ttk.Button(btn_frame, text="Déchiffrer", command=self.dechiffrer).pack(side="left", padx=8)

		self.status = ttk.Label(cadre, text="", font=("Segoe UI", 10, "bold"))
		self.status.pack(pady=10)
		self.prog = ttk.Progressbar(cadre, mode="determinate", maximum=100, length=500)
		self.prog.pack(pady=2)
		self.lbl_prog = ttk.Label(cadre, text="0%", font=("Segoe UI", 11, "bold"))
		self.lbl_prog.pack()

	def choisir(self):
		f = filedialog.askopenfilename(filetypes=[("Tous les fichiers", "*.*")])
		if f:
			self.var_fichier.set(f)

	def on_cle_change(self, val):
		self.lbl_cle.config(text=f"Valeur : {int(float(val))}")

	def _prog(self, v):
		self.set_prog(v)
		self.update_idletasks()

	def _appliquer_encodage(self, data, cle, sens):
		"""Applique l'encodage selon le type sélectionné. sens=+1 chiffrer, -1 déchiffrer."""
		import base64
		type_enc = self.var_type.get()
		cle = cle % 256

		if type_enc == "César":
			if sens == +1:
				return bytes((b + cle) % 256 for b in data)
			else:
				return bytes((b - cle) % 256 for b in data)

		elif type_enc == "Hex":
			if sens == +1:
				return data.hex().encode()
			else:
				return bytes.fromhex(data.decode())

		elif type_enc == "Base64":
			if sens == +1:
				return base64.b64encode(data)
			else:
				return base64.b64decode(data)

		elif type_enc == "Hex Base64":
			if sens == +1:
				return base64.b64encode(data.hex().encode())
			else:
				return bytes.fromhex(base64.b64decode(data).decode())

		elif type_enc == "Base64 César":
			if sens == +1:
				b64 = base64.b64encode(data)
				return bytes((b + cle) % 256 for b in b64)
			else:
				cesar = bytes((b - cle) % 256 for b in data)
				return base64.b64decode(cesar)

		elif type_enc == "Hex César":
			if sens == +1:
				hex_data = data.hex().encode()
				return bytes((b + cle) % 256 for b in hex_data)
			else:
				cesar = bytes((b - cle) % 256 for b in data)
				return bytes.fromhex(cesar.decode())

		elif type_enc == "Hex → Base64 → César":
			if sens == +1:
				hex_data = data.hex().encode()
				b64 = base64.b64encode(hex_data)
				return bytes((b + cle) % 256 for b in b64)
			else:
				cesar = bytes((b - cle) % 256 for b in data)
				hex_data = base64.b64decode(cesar)
				return bytes.fromhex(hex_data.decode())

		return data

	def _traiter(self, src, dst, cle, sens):
		"""Traitement par chunks avec progression."""
		total = os.path.getsize(src)
		fait = 0
		type_enc = self.var_type.get()

		# Pour les modes non-César, on doit traiter le fichier entier car l'encodage change la taille
		if type_enc != "César":
			with open(src, "rb") as f_in:
				data = f_in.read()
			result = self._appliquer_encodage(data, cle, sens)
			with open(dst, "wb") as f_out:
				# Écriture par chunks pour la progression
				taille = len(result)
				for i in range(0, taille, CHUNK_SIZE):
					f_out.write(result[i:i + CHUNK_SIZE])
					fait = min(i + CHUNK_SIZE, taille)
					self._prog(fait / taille * 100 if taille else 100)
		else:
			# César : traitement pur par chunks (même taille)
			with open(src, "rb") as f_in, open(dst, "wb") as f_out:
				while True:
					bloc = f_in.read(CHUNK_SIZE)
					if not bloc:
						break
					out = self._appliquer_encodage(bloc, cle, sens)
					f_out.write(out)
					fait += len(bloc)
					self._prog(fait / total * 100 if total else 100)

	def chiffrer(self):
		src = self.var_fichier.get()
		if not src:
			messagebox.showwarning("Aucun fichier", "Sélectionnez un fichier.")
			return
		dst = filedialog.asksaveasfilename(defaultextension=".enc")
		if not dst:
			return
		self.set_prog(0)
		try:
			t0 = time.time()
			self._traiter(src, dst, self.var_cle.get(), +1)
			self.set_prog(100)
			ecoule = time.time() - t0
			self.status.config(text=f"Chiffré : {formater_taille(os.path.getsize(dst))}  [{duree(ecoule)}]")
		except Exception as e:
			messagebox.showerror("Erreur", str(e))

	def dechiffrer(self):
		src = self.var_fichier.get()
		if not src:
			messagebox.showwarning("Aucun fichier", "Sélectionnez un fichier.")
			return
		dst = filedialog.asksaveasfilename(defaultextension=".dec")
		if not dst:
			return
		self.set_prog(0)
		try:
			t0 = time.time()
			self._traiter(src, dst, self.var_cle.get(), -1)
			self.set_prog(100)
			ecoule = time.time() - t0
			self.status.config(text=f"Déchiffré : {formater_taille(os.path.getsize(dst))}  [{duree(ecoule)}]")
		except Exception as e:
			messagebox.showerror("Erreur", str(e))
		with open(src, "rb") as f_in, open(dst, "wb") as f_out:
			while True:
				bloc = f_in.read(CHUNK_SIZE)
				if not bloc:
					break
				out = bytearray()
				if type_enc == "hexbase64":
					import base64
					if sens == +1:
						# Hex -> Base64 -> Cesar
						hex_data = bloc.hex().encode()
						b64_data = base64.b64encode(hex_data)
						for b in b64_data:
							out.append((b + sens * cle) % 256)
					else:
						# Cesar -> Base64 -> Hex (inverse)
						for b in bloc:
							out.append((b - sens * cle) % 256)
						try:
							b64_data = bytes(out)
							hex_data = base64.b64decode(b64_data)
							out = bytearray.fromhex(hex_data.decode())
						except Exception:
							out = bytearray(bloc)
				else:
					for b in bloc:
						out.append((b + sens * cle) % 256)
				f_out.write(bytes(out))
				fait += len(bloc)
				self._prog(fait / total * 100 if total else 100)

	def chiffrer(self):
		src = self.var_fichier.get()
		if not src:
			messagebox.showwarning("Aucun fichier", "Sélectionnez un fichier.")
			return
		dst = filedialog.asksaveasfilename(defaultextension=".enc")
		if not dst:
			return
		self.set_prog(0)
		try:
			t0 = time.time()
			self._traiter(src, dst, self.var_cle.get(), +1)
			self.set_prog(100)
			ecoule = time.time() - t0
			self.status.config(text=f"Chiffré : {formater_taille(os.path.getsize(dst))}  [{duree(ecoule)}]")
		except Exception as e:
			messagebox.showerror("Erreur", str(e))

	def dechiffrer(self):
		src = self.var_fichier.get()
		if not src:
			messagebox.showwarning("Aucun fichier", "Sélectionnez un fichier.")
			return
		dst = filedialog.asksaveasfilename(defaultextension=".dec")
		if not dst:
			return
		self.set_prog(0)
		try:
			t0 = time.time()
			self._traiter(src, dst, self.var_cle.get(), -1)
			self.set_prog(100)
			ecoule = time.time() - t0
			self.status.config(text=f"Déchiffré : {formater_taille(os.path.getsize(dst))}  [{duree(ecoule)}]")
		except Exception as e:
			messagebox.showerror("Erreur", str(e))


class OngletY4MFFmpeg(OngletBase):
	def __init__(self, parent, app):
		super().__init__(parent, app, "Y4M-FFmpeg Player")
		self.vlc = None
		self.vlc_available = False
		self.player = None
		self.instance = None
		self.files = []
		self.current_index = -1

	def construire(self):
		try:
			import vlc
			self.vlc = vlc
			self.vlc_available = True
		except ImportError:
			self.vlc = None
			self.vlc_available = False
		self._construire_ui()

	def _construire_ui(self):
		cadre = ttk.Frame(self, padding=20)
		cadre.pack(fill="both", expand=True)

		if not self.vlc_available:
			ttk.Label(cadre, text="python-vlc non installé", font=("Segoe UI", 12, "bold")).pack(pady=10)
			ttk.Label(cadre, text="Installez avec : pip install python-vlc").pack(pady=5)
			ttk.Button(cadre, text="Installer python-vlc", command=self.installer_vlc).pack(pady=10)
			return

		ttk.Label(cadre, text="Y4M-FFmpeg : Lecteur vidéo avec VLC", font=("Segoe UI", 13, "bold")).pack(pady=(0, 10))

		# Playlist controls
		btn_frame = ttk.Frame(cadre)
		btn_frame.pack(pady=10)
		ttk.Button(btn_frame, text="Ouvrir un dossier", command=self.ouvrir_dossier).pack(side="left", padx=5)
		ttk.Button(btn_frame, text="Ajouter des vidéos", command=self.ajouter_videos).pack(side="left", padx=5)
		ttk.Button(btn_frame, text="Supprimer sélection", command=self.supprimer_selection).pack(side="left", padx=5)
		ttk.Button(btn_frame, text="Vider la playlist", command=self.vider_playlist).pack(side="left", padx=5)

		# Playlist with scrollbar
		list_frame = ttk.Frame(cadre)
		list_frame.pack(pady=8, fill="both", expand=True)
		
		self.liste = tk.Listbox(list_frame, width=80, height=12, selectmode="extended")
		self.liste.pack(side="left", fill="both", expand=True)
		self.liste.bind("<<ListboxSelect>>", self.lire_selection)
		self.liste.bind("<Double-Button-1>", self.lire_selection)
		
		scrollbar = ttk.Scrollbar(list_frame, orient="vertical", command=self.liste.yview)
		scrollbar.pack(side="right", fill="y")
		self.liste.configure(yscrollcommand=scrollbar.set)

		# Video display
		cadre_video = ttk.Frame(cadre)
		cadre_video.pack(pady=10)
		self.canvas_video = tk.Canvas(cadre_video, width=640, height=360, bg="#000000", highlightthickness=0)
		self.canvas_video.pack()

		# Playback controls
		ctrl_frame = ttk.Frame(cadre)
		ctrl_frame.pack(pady=10)
		ttk.Button(ctrl_frame, text="⏮ Précédent", command=self.precedent).pack(side="left", padx=5)
		ttk.Button(ctrl_frame, text="▶ Lecture", command=self.play).pack(side="left", padx=5)
		ttk.Button(ctrl_frame, text="⏸ Pause", command=self.pause).pack(side="left", padx=5)
		ttk.Button(ctrl_frame, text="⏹ Stop", command=self.stop).pack(side="left", padx=5)
		ttk.Button(ctrl_frame, text="⏭ Suivant", command=self.suivant).pack(side="left", padx=5)

		# Volume
		vol_frame = ttk.Frame(cadre)
		vol_frame.pack(pady=5)
		ttk.Label(vol_frame, text="Volume:").pack(side="left")
		self.var_volume = tk.IntVar(value=80)
		ttk.Scale(vol_frame, from_=0, to=100, variable=self.var_volume, orient="horizontal", 
				  command=self.changer_volume, length=200).pack(side="left", padx=10)
		self.lbl_volume = ttk.Label(vol_frame, text="80%")
		self.lbl_volume.pack(side="left")

		# FFmpeg download
		ffmpeg_frame = ttk.Frame(cadre)
		ffmpeg_frame.pack(pady=10)
		ttk.Label(ffmpeg_frame, text="FFmpeg :").pack(side="left")
		self.var_ffmpeg = tk.StringVar()
		ttk.Entry(ffmpeg_frame, textvariable=self.var_ffmpeg, width=50).pack(side="left", padx=5)
		ttk.Button(ffmpeg_frame, text="Télécharger FFmpeg", command=self.telecharger_ffmpeg).pack(side="left", padx=5)

		self.status = ttk.Label(cadre, text="", font=("Segoe UI", 10, "bold"))
		self.status.pack(pady=8)

		self.instance = self.vlc.Instance("--no-video-title-show", "--quiet")
		self.player = self.instance.media_player_new()
		self.player.audio_set_volume(80)

	def installer_vlc(self):
		if installer_vlc():
			self.vlc_available = True
			import vlc
			self.vlc = vlc
			for widget in self.winfo_children():
				widget.destroy()
			self._construire_ui()
		else:
			messagebox.showerror("Erreur", "Impossible d'installer python-vlc")

	def ouvrir_dossier(self):
		dossier = filedialog.askdirectory(title="Choisir le dossier")
		if not dossier:
			return
		self.files = []
		self.liste.delete(0, "end")
		for root, _, fichiers in os.walk(dossier):
			for f in sorted(fichiers):
				if f.lower().endswith((".mp4", ".avi", ".mov", ".mkv", ".webm", ".y4m", ".flv", ".wmv", ".m4v", ".ts", ".m3u8")):
					path = os.path.join(root, f)
					self.files.append(path)
					self.liste.insert("end", f)
		self.status.config(text=f"{len(self.files)} vidéo(s) trouvée(s)")

	def ajouter_videos(self):
		fichiers = filedialog.askopenfilenames(title="Ajouter des vidéos", filetypes=[("Vidéo", "*.mp4 *.avi *.mov *.mkv *.webm *.y4m *.flv *.wmv *.m4v *.ts *.m3u8"), ("Tous les fichiers", "*.*")])
		for f in fichiers:
			if f not in self.files:
				self.files.append(f)
				self.liste.insert("end", os.path.basename(f))
		self.status.config(text=f"{len(self.files)} vidéo(s) dans la playlist")

	def supprimer_selection(self):
		selection = list(self.liste.curselection())
		selection.sort(reverse=True)
		for i in selection:
			self.liste.delete(i)
			del self.files[i]
		self.status.config(text=f"{len(self.files)} vidéo(s) dans la playlist")

	def vider_playlist(self):
		self.liste.delete(0, "end")
		self.files = []
		self.current_index = -1
		self.status.config(text="Playlist vidée")

	def lire_selection(self, event=None):
		sel = self.liste.curselection()
		if not sel:
			return
		idx = sel[0]
		self.current_index = idx
		self.jouer_index(idx)

	def jouer_index(self, idx):
		if 0 <= idx < len(self.files):
			path = self.files[idx]
			try:
				media = self.instance.media_new(path)
				self.player.set_media(media)
				self.player.set_hwnd(self.canvas_video.winfo_id())
				self.player.play()
				self.status.config(text=f"Lecture : {os.path.basename(path)} ({idx+1}/{len(self.files)})")
				self.liste.selection_clear(0, "end")
				self.liste.selection_set(idx)
				self.liste.see(idx)
			except Exception as e:
				messagebox.showerror("Erreur", str(e))

	def precedent(self):
		if self.files and self.current_index > 0:
			self.jouer_index(self.current_index - 1)

	def suivant(self):
		if self.files and self.current_index < len(self.files) - 1:
			self.jouer_index(self.current_index + 1)

	def play(self):
		if self.player:
			self.player.play()

	def pause(self):
		if self.player:
			self.player.pause()

	def stop(self):
		if self.player:
			self.player.stop()

	def changer_volume(self, val):
		v = int(float(val))
		self.lbl_volume.config(text=f"{v}%")
		if self.player:
			self.player.audio_set_volume(v)

	def telecharger_ffmpeg(self):
		"""Télécharge FFmpeg depuis les releases BtbN (approche Y4M-FFMPEG.py)."""
		import threading

		def report(text, percent=None):
			def apply():
				self.status.config(text=text)
				if percent is not None:
					self.set_prog(percent)
			self.after(0, apply)

		def run():
			try:
				ok = installer_ffmpeg(report)
				if ok:
					path = str(find_ffmpeg())
					self.after(0, lambda: self.var_ffmpeg.set(path))
					self.after(0, lambda: self.set_prog(100))
					self.after(0, lambda: self.status.config(text=f"FFmpeg : {path}"))
					self.after(0, lambda: messagebox.showinfo("Succès", f"FFmpeg installé :\n{path}"))
				else:
					self.after(0, lambda: self.set_prog(0))
					self.after(0, lambda: self.status.config(text="Échec de l'installation FFmpeg"))
					self.after(0, lambda: messagebox.showerror("Erreur", "Impossible d'installer FFmpeg."))
			except Exception as e:
				self.after(0, lambda: self.set_prog(0))
				self.after(0, lambda: self.status.config(text="Erreur FFmpeg"))
				self.after(0, lambda: messagebox.showerror("Erreur", f"Impossible de télécharger FFmpeg :\n{e}"))

		self.status.config(text="Téléchargement de FFmpeg en cours...")
		self.set_prog(0)
		threading.Thread(target=run, daemon=True).start()


class OngletVideoMaker(OngletBase):
	def __init__(self, parent, app):
		super().__init__(parent, app, "Video Maker libx265")
		self.ffmpeg_path = ""
		self.image_files = []
		self.converting = False

	def construire(self):
		cadre = ttk.Frame(self, padding=20)
		cadre.pack(fill="both", expand=True)

		ttk.Label(cadre, text="Créateur de vidéo H.265 (libx265) - Qualité maximale", font=("Segoe UI", 13, "bold")).pack(pady=(0, 10))

		ttk.Label(cadre, text="FFmpeg.exe :").pack(anchor="w")
		ffmpeg_frame = ttk.Frame(cadre)
		ffmpeg_frame.pack(fill="x", pady=6)
		self.var_ffmpeg = tk.StringVar()
		ttk.Entry(ffmpeg_frame, textvariable=self.var_ffmpeg, width=60).pack(side="left", fill="x", expand=True)
		ttk.Button(ffmpeg_frame, text="Choisir ffmpeg.exe", command=self.choisir_ffmpeg).pack(side="left", padx=5)
		ttk.Button(ffmpeg_frame, text="Télécharger FFmpeg", command=self.telecharger_ffmpeg).pack(side="left", padx=5)

		ttk.Label(cadre, text="Ajouter des images :").pack(anchor="w", pady=(12, 0))
		btn_img = ttk.Frame(cadre)
		btn_img.pack(anchor="w")
		ttk.Button(btn_img, text="Ajouter images", command=self.ajouter_images).pack(side="left", padx=5)
		ttk.Button(btn_img, text="Supprimer sélection", command=self.supprimer_images).pack(side="left", padx=5)

		# List with image info (name + size)
		self.liste_img = tk.Listbox(cadre, width=80, height=10, selectmode="extended")
		self.liste_img.pack(pady=8, fill="both", expand=True)

		ttk.Label(cadre, text="Durée par image (secondes) :").pack(anchor="w", pady=(10, 0))
		self.var_duree = tk.StringVar(value="5")
		ttk.Entry(cadre, textvariable=self.var_duree, width=10).pack(anchor="w")

		ttk.Label(cadre, text="Nom du fichier de sortie :").pack(anchor="w", pady=(10, 0))
		self.var_sortie = tk.StringVar(value="output.mp4")
		ttk.Entry(cadre, textvariable=self.var_sortie, width=50).pack(anchor="w")

		# Max tile size + auto-resize option
		tile_frame = ttk.Frame(cadre)
		tile_frame.pack(anchor="w", pady=(10, 0))
		ttk.Label(tile_frame, text="Taille max de tuile :").pack(side="left")
		self.var_tile_max = tk.StringVar(value="8192 (8K)")
		ttk.Combobox(tile_frame, textvariable=self.var_tile_max, 
					 values=["2048 (2K)", "4096 (4K)", "8192 (8K)"],
					 state="readonly", width=15).pack(side="left", padx=5)
		self.var_auto_resize = tk.BooleanVar(value=True)
		ttk.Checkbutton(tile_frame, text="Redimensionner auto si > max", variable=self.var_auto_resize).pack(side="left", padx=10)

		btn_frame = ttk.Frame(cadre)
		btn_frame.pack(pady=16)
		ttk.Button(btn_frame, text="Créer la vidéo", command=self.creer_video).pack(side="left", padx=8)

		self.status = ttk.Label(cadre, text="", font=("Segoe UI", 10, "bold"))
		self.status.pack(pady=8)
		self.prog = ttk.Progressbar(cadre, mode="determinate", maximum=100, length=500)
		self.prog.pack(pady=2)
		self.lbl_prog = ttk.Label(cadre, text="0%", font=("Segoe UI", 11, "bold"))
		self.lbl_prog.pack()

	def choisir_ffmpeg(self):
		f = filedialog.askopenfilename(title="Choisir ffmpeg.exe", filetypes=[("FFmpeg", "ffmpeg.exe"), ("Tous les fichiers", "*.*")])
		if f:
			self.var_ffmpeg.set(f)

	def telecharger_ffmpeg(self):
		"""Télécharge FFmpeg depuis les releases BtbN (approche Y4M-FFMPEG.py)."""
		import threading

		def report(text, percent=None):
			def apply():
				self.status.config(text=text)
				if percent is not None:
					self.set_prog(percent)
			self.after(0, apply)

		def run():
			try:
				ok = installer_ffmpeg(report)
				if ok:
					path = str(find_ffmpeg())
					self.after(0, lambda: self.var_ffmpeg.set(path))
					self.after(0, lambda: self.set_prog(100))
					self.after(0, lambda: self.status.config(text=f"FFmpeg : {path}"))
					self.after(0, lambda: messagebox.showinfo("Succès", f"FFmpeg installé :\n{path}"))
				else:
					self.after(0, lambda: self.set_prog(0))
					self.after(0, lambda: self.status.config(text="Échec de l'installation FFmpeg"))
					self.after(0, lambda: messagebox.showerror("Erreur", "Impossible d'installer FFmpeg."))
			except Exception as e:
				self.after(0, lambda: self.set_prog(0))
				self.after(0, lambda: self.status.config(text="Erreur FFmpeg"))
				self.after(0, lambda: messagebox.showerror("Erreur", f"Impossible de télécharger FFmpeg :\n{e}"))

		self.status.config(text="Téléchargement de FFmpeg en cours...")
		self.set_prog(0)
		threading.Thread(target=run, daemon=True).start()

	def ajouter_images(self):
		fichiers = filedialog.askopenfilenames(title="Ajouter des images", filetypes=[("Images", EXT_FILTER_STR), ("Tous les fichiers", "*.*")])
		for f in fichiers:
			if f not in self.image_files:
				self.image_files.append(f)
				try:
					from PIL import Image
					Image.MAX_IMAGE_PIXELS = None
					with Image.open(f) as im:
						w, h = im.size
					self.liste_img.insert("end", f"{os.path.basename(f)}  ({w}x{h})")
				except Exception:
					self.liste_img.insert("end", f"{os.path.basename(f)}  (taille inconnue)")

	def supprimer_images(self):
		sel = list(self.liste_img.curselection())
		sel.sort(reverse=True)
		for i in sel:
			self.liste_img.delete(i)
			del self.image_files[i]

	def creer_video(self):
		if not self.var_ffmpeg.get():
			messagebox.showwarning("FFmpeg manquant", "Sélectionnez ffmpeg.exe d'abord ou téléchargez-le.")
			return
		if not self.image_files:
			messagebox.showwarning("Aucune image", "Ajoutez au moins une image.")
			return
		try:
			duration = float(self.var_duree.get())
			if duration <= 0:
				raise ValueError
		except ValueError:
			messagebox.showerror("Erreur", "Durée invalide.")
			return

		sortie = filedialog.asksaveasfilename(
			defaultextension=".mp4",
			initialfile=self.var_sortie.get().strip() or "output.mp4",
			title="Enregistrer la vidéo",
			filetypes=[("MP4", "*.mp4"), ("Tous les fichiers", "*.*")]
		)
		if not sortie:
			return
		# Generate unique output filename if exists (like videoMaker-libx265.py)
		import random, string
		base, ext = os.path.splitext(sortie)
		while os.path.exists(sortie):
			rand_suffix = ''.join(random.choices(string.ascii_lowercase + string.digits, k=4))
			sortie = f"{base}_{rand_suffix}{ext}"

		import tempfile, subprocess
		from PIL import Image
		Image.MAX_IMAGE_PIXELS = None

		# Tile-based approach: split large images into tiles under MAX_TILE
		tile_str = self.var_tile_max.get().split()[0]  # e.g. "8192" from "8192 (8K)"
		MAX_TILE = int(tile_str)
		auto_resize = self.var_auto_resize.get()
		temp_dir = tempfile.gettempdir()
		all_tiles = []  # list of (tile_path, original_idx, tile_row, tile_col, orig_w, orig_h)
		tile_duration = duration

		for img_idx, img_path in enumerate(self.image_files):
			with Image.open(img_path) as im:
				orig_w, orig_h = im.size
				if orig_w <= MAX_TILE and orig_h <= MAX_TILE:
					# Small enough, use as-is
					tile_path = os.path.join(tempfile.gettempdir(), f"vm_tile_{img_idx}_0_0.png")
					im.save(tile_path, format="PNG")
					all_tiles.append((tile_path, img_idx, 0, 0, orig_w, orig_h))
				elif auto_resize:
					# Resize to fit within MAX_TILE while preserving aspect ratio
					scale = min(MAX_TILE / orig_w, MAX_TILE / orig_h)
					new_w = int(orig_w * scale)
					new_h = int(orig_h * scale)
					im_resized = im.resize((new_w, new_h), Image.LANCZOS)
					tile_path = os.path.join(tempfile.gettempdir(), f"vm_tile_{img_idx}_0_0.png")
					im_resized.save(tile_path, format="PNG")
					all_tiles.append((tile_path, img_idx, 0, 0, new_w, new_h))
				else:
					# Calculate grid size to keep tiles under MAX_TILE
					cols = max(1, (orig_w + MAX_TILE - 1) // MAX_TILE)
					rows = max(1, (orig_h + MAX_TILE - 1) // MAX_TILE)
					tile_w = (orig_w + cols - 1) // cols
					tile_h = (orig_h + rows - 1) // rows
					for row in range(rows):
						for col in range(cols):
							left = col * tile_w
							top = row * tile_h
							right = min(left + tile_w, orig_w)
							bottom = min(top + tile_h, orig_h)
							tile = im.crop((left, top, right, bottom))
							tile_path = os.path.join(tempfile.gettempdir(), f"vm_tile_{img_idx}_{row}_{col}.png")
							tile.save(tile_path, format="PNG")
							all_tiles.append((tile_path, img_idx, row, col, orig_w, orig_h))

		# Build filter graph for xstack reassembly
		# Group tiles by original image
		from collections import defaultdict
		tiles_by_img = defaultdict(list)
		for tile_path, img_idx, row, col, orig_w, orig_h in all_tiles:
			tiles_by_img[img_idx].append((tile_path, row, col, orig_w, orig_h))

		# Build filter_complex using multiple -i inputs (one per tile)
		# Each tile gets its own input index with -loop 1 -t duration
		filter_parts = []
		input_args = []  # list of "-loop", "1", "-t", "duration", "-i", "path" per tile
		for img_idx in range(len(self.image_files)):
			tiles = tiles_by_img[img_idx]
			if len(tiles) == 1:
				# Single tile, just use as-is
				orig_w, orig_h = tiles[0][3], tiles[0][4]
				# Ensure even dimensions for yuv420p
				orig_w = orig_w if orig_w % 2 == 0 else orig_w + 1
				orig_h = orig_h if orig_h % 2 == 0 else orig_h + 1
				tile_path = tiles[0][0]
				input_idx = len(input_args) // 5  # 5 args per input: -loop 1 -t duration -i path
				input_args.extend(["-loop", "1", "-t", str(tile_duration), "-i", tile_path])
				filter_parts.append(f"[{input_idx}:v]scale={orig_w}:{orig_h}:flags=lanczos:force_original_aspect_ratio=decrease,pad={orig_w}:{orig_h}:(ow-iw)/2:(oh-ih)/2,setsar=1[v{img_idx}]")
			else:
				# Multiple tiles: determine grid dimensions
				rows = max(r for _, r, _, _, _ in tiles) + 1
				cols = max(c for _, _, c, _, _ in tiles) + 1
				# Build layout string for xstack: "0_0|0_1\n1_0|1_1"
				layout_rows = []
				for r in range(rows):
					row_parts = []
					for c in range(cols):
						row_parts.append(f"{r}_{c}")
					layout_rows.append("|".join(row_parts))
				layout = "\n".join(layout_rows)
				# Inputs in row-major order using actual input indices
				input_indices = []
				for r in range(rows):
					for c in range(cols):
						# Find the tile for this position
						tile_info = next((t for t in tiles if t[1] == r and t[2] == c), None)
						if tile_info:
							tile_path = tile_info[0]
							input_idx = len(input_args) // 5
							input_args.extend(["-loop", "1", "-t", str(tile_duration), "-i", tile_path])
							input_indices.append(input_idx)
				inputs = "".join(f"[{idx}:v]" for idx in input_indices)
				orig_w, orig_h = tiles[0][3], tiles[0][4]
				# Ensure even dimensions for yuv420p
				orig_w = orig_w if orig_w % 2 == 0 else orig_w + 1
				orig_h = orig_h if orig_h % 2 == 0 else orig_h + 1
				filter_parts.append(f"{inputs}xstack=layout={layout},scale={orig_w}:{orig_h}:flags=lanczos:force_original_aspect_ratio=decrease,pad={orig_w}:{orig_h}:(ow-iw)/2:(oh-ih)/2,setsar=1[v{img_idx}]")

		filter_complex = ";".join(filter_parts) + ";"
		# Concat all reassembled images
		concat_inputs = "".join(f"[v{i}]" for i in range(len(self.image_files)))
		filter_complex += f"{concat_inputs}concat=n={len(self.image_files)}:v=1:a=0[outv]"

		cmd = [self.var_ffmpeg.get(),
			   "-probesize", "50000000", "-analyzeduration", "100000000",
			   *input_args,
			   "-filter_complex", filter_complex,
			   "-map", "[outv]",
			   "-c:v", "libx265", "-crf", "18", "-preset", "slow",
			   "-pix_fmt", "yuv420p", sortie]

		# Display command
		cmd_display = " ".join(f'"{c}"' if " " in c else c for c in cmd)
		self.status.config(text="Création de la vidéo en cours...")
		self.set_prog(0)

		# Use indeterminate progress while encoding (ffmpeg doesn't give easy progress)
		self.prog.config(mode="indeterminate")
		self.prog.start(100)

		def run():
			try:
				log_filename = os.path.join(tempfile.gettempdir(), "ffmpeg_log.txt")
				proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, 
									   text=True, bufsize=1, universal_newlines=True)
				with open(log_filename, "w", encoding="utf-8") as logfile:
					for line in proc.stdout:
						logfile.write(line)
				proc.wait()

				self.after(0, lambda: self.prog.stop())
				self.after(0, lambda: self.prog.config(mode="determinate"))

				if proc.returncode != 0:
					self.after(0, lambda: self.set_prog(0))
					self.after(0, lambda: self.status.config(text="Erreur FFmpeg"))
					self.after(0, lambda: messagebox.showerror("Erreur FFmpeg", 
						f"FFmpeg a rencontré une erreur (code {proc.returncode}).\nVoir {log_filename} pour détails."))
				else:
					self.after(0, lambda: self.set_prog(100))
					self.after(0, lambda: self.status.config(text=f"Vidéo créée : {sortie}"))
					self.after(0, lambda: messagebox.showinfo("Succès", 
						f"Vidéo créée avec succès :\n{sortie}\n\nLogs enregistrés dans {log_filename}"))

			except Exception as e:
				self.after(0, lambda exc=e: self.prog.stop())
				self.after(0, lambda exc=e: self.prog.config(mode="determinate"))
				self.after(0, lambda exc=e: self.set_prog(0))
				self.after(0, lambda exc=e: messagebox.showerror("Erreur", str(exc)))
			finally:
				self.converting = False

		self.converting = True
		threading.Thread(target=run, daemon=True).start()

		# Cleanup temp tiles after encoding
		def cleanup_tiles(tiles=all_tiles):
			import time
			time.sleep(3)
			for tile_path, *_ in tiles:
				try:
					if os.path.exists(tile_path):
						os.remove(tile_path)
				except Exception:
					pass
		threading.Thread(target=cleanup_tiles, daemon=True).start()


class Application(tk.Tk):
	def __init__(self):
		super().__init__()
		self.title("Compress_IMG - Boîte à outils d'images")
		self.cfg = charger_config()
		geo = self.cfg.get("geometrie", "950x800")
		self.geometry(geo)
		if self.cfg.get("maximise"):
			self.state("zoomed")
		self.protocol("WM_DELETE_WINDOW", self.fermer)

		self.style = ttk.Style()
		self.style.theme_use(self.cfg.get("theme", "clam"))

		self._creer_menu()

		onglets = ttk.Notebook(self)
		onglets.pack(fill="both", expand=True, padx=8, pady=8)

		classes = [
			OngletCompression,
			OngletPakPixel,
			OngletBMP,
			OngletComparaison,
			OngletCamera,
			OngletRecadrage,
			OngletVideo,
			OngletExtractionVideo,
			OngletPixelAdjuster,
			OngletCaesarCipher,
			OngletY4MFFmpeg,
			OngletVideoMaker,
		]
		for cls in classes:
			cadre = ttk.Frame(onglets)
			onglet = cls(cadre, self)
			onglets.add(cadre, text=onglet.titre)

	def _creer_menu(self):
		menubar = tk.Menu(self)
		self.config(menu=menubar)

		menu_theme = tk.Menu(menubar, tearoff=0)
		menubar.add_cascade(label="Thème", menu=menu_theme)
		for t in ["clam", "alt", "default", "classic"]:
			menu_theme.add_command(label=t.capitalize(), command=lambda th=t: self.changer_theme(th))

		menu_couleur = tk.Menu(menubar, tearoff=0)
		menubar.add_cascade(label="Couleur du texte", menu=menu_couleur)
		menu_couleur.add_command(label="Choisir une couleur", command=self.choisir_couleur_texte)
		menu_couleur.add_separator()
		menu_couleur.add_command(label="Noir", command=lambda: self.set_couleur("#000000"))
		menu_couleur.add_command(label="Rouge", command=lambda: self.set_couleur("#ff0000"))
		menu_couleur.add_command(label="Bleu", command=lambda: self.set_couleur("#0000ff"))
		menu_couleur.add_command(label="Vert", command=lambda: self.set_couleur("#008000"))

		menu_taille = tk.Menu(menubar, tearoff=0)
		menubar.add_cascade(label="Taille du texte", menu=menu_taille)
		for s in [8, 10, 12, 14, 16, 18]:
			menu_taille.add_command(label=str(s), command=lambda sz=s: self.set_taille(sz))

	def changer_theme(self, theme):
		try:
			self.style.theme_use(theme)
			self.cfg["theme"] = theme
			self.auto_sauver()
		except Exception:
			pass

	def choisir_couleur_texte(self):
		couleur = colorchooser.askcolor(title="Choisir la couleur du texte",
										initialcolor=self.cfg.get("couleur_texte", "#000000"))
		if couleur and couleur[1]:
			self.set_couleur(couleur[1])

	def set_couleur(self, couleur):
		self.cfg["couleur_texte"] = couleur
		self.auto_sauver()

	def set_taille(self, taille):
		self.cfg["taille_texte"] = taille
		self.auto_sauver()

	def auto_sauver(self):
		self.cfg["geometrie"] = self.geometry()
		try:
			self.cfg["maximise"] = self.state() == "zoomed"
		except Exception:
			self.cfg["maximise"] = False
		sauver_config(self.cfg)

	def fermer(self):
		self.auto_sauver()
		self.destroy()


if __name__ == "__main__":
	verifier_module("PIL", "pillow")
	verifier_module("cv2", "opencv-python", obligatoire=False)
	verifier_module("vlc", "python-vlc", obligatoire=False)
	Application().mainloop()
