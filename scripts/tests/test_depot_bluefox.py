"""Garde-fous sur le depot de paquets Blue Fox inscrit dans les images.

Choix d'Olivier (2026-12-31) : le depot de paquets Blue Fox (rclonefox,
panelicious, jellyfox, bluefox-sos) est un depot DE CONFIANCE dans les trois
images ; rclonefox en vient desormais (plus de rebati maison depuis l'amont),
et panelicious est installe d'office dans bf et bf-surface.

Ce qui se defait en silence et que ces essais voient :
- la cle epinglee changee sans recoupement, ou sautee par `*.asc` du .gitignore ;
- un tenant qui perd un paquet, ou en gagne un qu'on n'a pas choisi ;
- le script appele AVANT le module `files` (le demarrage automatique de
  rclonefox poserait dans un /etc/skel ecrase ensuite) ;
- le retour de l'etiquette de version maison, que plus rien ne renseigne
  (BlueBuild publierait le litteral « ${BF_RCLONEFOX_VERSION} »).

Stdlib seulement (lane `test-wizard` de la CI).
"""

import hashlib
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "files" / "scripts" / "setup-bluefox-repo.sh"
CLE = REPO / "files" / "scripts" / "keys" / "bluefox-paquets.asc"
PUBLISH = REPO / "scripts" / "publish-image.sh"

# Recoupee le 2026-12-31 : LISEZMOI du depot, copie servie, copie de la machine
# de publication, signature de rpm/fedora45/repodata/repomd.xml. Dupliquee ici
# a dessein : changer la constante du script sans refaire ce recoupement casse
# cet essai.
EMPREINTE = "546C47E96057A946068211C8FA8DE51B53A837AD"

PAQUETS = {
    "bf": ["rclonefox", "panelicious"],
    "bf-surface": ["rclonefox", "panelicious"],
    "factice": ["rclonefox"],
}


def _var(nom: str) -> str:
    m = re.search(rf'^{nom}="([^"]+)"', SCRIPT.read_text(), re.MULTILINE)
    assert m, f"{nom} introuvable dans {SCRIPT.name}"
    return m.group(1)


def _appel(slug: str) -> re.Match:
    texte = (REPO / "recipes" / f"{slug}.yml").read_text()
    m = re.search(r'exec bash "\$D/setup-bluefox-repo\.sh"([^;]*);', texte)
    assert m, f"{slug} n'appelle pas setup-bluefox-repo.sh"
    return m


def test_cle_epinglee_et_suivie_par_git():
    assert CLE.read_text().startswith("-----BEGIN PGP PUBLIC KEY BLOCK-----")
    assert hashlib.sha256(CLE.read_bytes()).hexdigest() == _var("KEY_SHA256")
    assert _var("KEY_FPR") == EMPREINTE
    if shutil.which("git") and (REPO / ".git").exists():
        r = subprocess.run(["git", "-C", str(REPO), "check-ignore", "-q", str(CLE)])
        assert r.returncode == 1, ".gitignore (*.asc) saute la cle : ajouter la negation"


def test_empreinte_relue_par_gpg(tmp_path):
    if shutil.which("gpg") is None:
        pytest.skip("gpg absent")
    sortie = subprocess.run(
        ["gpg", "--homedir", str(tmp_path), "--show-keys", "--with-colons", str(CLE)],
        capture_output=True, text=True, check=True).stdout
    fpr = [l.split(":")[9] for l in sortie.splitlines() if l.startswith("fpr:")][0]
    assert fpr == EMPREINTE


@pytest.mark.parametrize("slug", sorted(PAQUETS))
def test_chaque_image_installe_ses_paquets_et_eux_seuls(slug):
    assert _appel(slug).group(1).split() == PAQUETS[slug]


@pytest.mark.parametrize("slug", sorted(PAQUETS))
def test_appel_apres_le_module_files_et_le_welcome(slug):
    texte = (REPO / "recipes" / f"{slug}.yml").read_text()
    pos = _appel(slug).start()
    files = re.search(r"^  - type: files\s*$", texte, re.MULTILINE)
    assert files and files.start() < pos, "le module files doit passer AVANT (/etc/skel)"
    assert texte.index('exec bash "$D/install-welcome-rpm.sh"') < pos


@pytest.mark.parametrize("slug", sorted(PAQUETS) + ["_base"])
def test_plus_d_etiquette_de_version_maison(slug):
    texte = (REPO / "recipes" / f"{slug}.yml").read_text()
    assert "rclonefox.version" not in texte and "BF_RCLONEFOX_VERSION" not in texte
    assert "install-rclonefox-rpm.sh" not in texte


def test_publication_ne_rebatit_plus_rclonefox():
    code = PUBLISH.read_text()
    assert "build-rclonefox-rpm" not in code and "RCLONEFOX" not in code
    assert not (REPO / "scripts" / "build-rclonefox-rpm.sh").exists()


def test_depot_durci():
    code = SCRIPT.read_text()
    corps = code[code.index('cat > "$REPO_FILE" <<EOF'):]
    corps = corps[:corps.index("\nEOF\n")]
    for ligne in ("gpgcheck=1", "repo_gpgcheck=1", "gpgkey=file://${KEY_DST}",
                  "skip_if_unavailable=0", r"fedora\$releasever/"):
        assert ligne in corps, ligne
    assert "gpgkey=http" not in corps


def test_signature_du_paquet_installe_controlee():
    """gpgcheck=1 ne suffit pas a lui seul : le script relit l'empreinte de
    l'emetteur dans la signature de CHAQUE paquet installe."""
    code = SCRIPT.read_text()
    install = code.index('rpm-ostree install "$@"')
    controle = code.index("%{OPENPGP}")
    assert install < controle
    assert '*"$KEY_FPR_LOWER"*) ;;' in code


def test_demarrage_auto_par_skel_pas_par_xdg():
    code = SCRIPT.read_text()
    assert 'SKEL_AUTOSTART="/etc/skel/.config/autostart/rclonefox.desktop"' in code
    assert "Exec=rclonefox --tray" in code
    assert "xdg/autostart\n" not in code and "/etc/xdg/autostart/" not in code


@pytest.mark.parametrize("nom", ["", "rclonefox;rm", "../x", "Rclonefox", "a b"])
def test_noms_de_paquet_refuses(tmp_path, nom):
    r = subprocess.run(["bash", str(SCRIPT), nom], capture_output=True, text=True,
                       timeout=30, cwd=tmp_path)
    assert r.returncode != 0 and "refuse" in r.stderr


def test_sans_paquet_refuse(tmp_path):
    r = subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True,
                       timeout=30, cwd=tmp_path)
    assert r.returncode != 0 and "aucun paquet" in r.stderr
