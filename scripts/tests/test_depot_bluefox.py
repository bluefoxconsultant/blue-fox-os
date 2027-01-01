"""Garde-fous sur le depot de paquets Blue Fox inscrit dans les images.

Choix d'Olivier (2026-12-31) : le depot de paquets Blue Fox (rclonefox,
panelicious, jellyfox, bluefox-sos) est un depot DE CONFIANCE dans les trois
images ; rclonefox en vient (plus de rebati maison depuis l'amont), et
panelicious est installe d'office dans bf et bf-surface.

Le script est EXECUTE, pas relu : rpm, rpm-ostree et curl sont remplaces par
des doublures dans un PATH jetable, et tout ce qu'il ecrit va sous une racine
jetable (BFOS_RACINE). Les signatures lues par le controle sont les vraies
lignes %{OPENPGP:pgpsig} de rpm 6.1, mesurees le 2026-12-31 dans fedora:45 :
rclonefox 0.10.0 du depot (signe par sa cle) et bash (signe par Fedora). La relecture adverse 1
a montre qu'un essai qui cherche des chaines dans le script laisse passer
`gpgcheck=0`, un `die` change en `log`, un digest jamais compare, un echec
d'installation avale : chacun de ces mutants fait echouer un essai ci-dessous.

Stdlib seulement (lane `test-wizard` de la CI).
"""

import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "files" / "scripts"
SCRIPT = SCRIPTS / "setup-bluefox-repo.sh"
CLE = SCRIPTS / "keys" / "bluefox-paquets.asc"
PUBLISH = REPO / "scripts" / "publish-image.sh"
SIG_DEPOT = "RSA/SHA512, Sun Dec 27 00:23:01 2026, Key ID fa8de51b53a837ad"
SIG_FEDORA = "RSA/SHA256, Thu Jul 16 01:19:54 2026, Key ID 655a4b02f577861e"

# Recoupee le 2026-12-31 : LISEZMOI du depot, copie servie, copie de la machine
# de publication, signature de rpm/fedora45/repodata/repomd.xml. Dupliquee ici
# a dessein : changer la constante du script sans refaire ce recoupement casse
# cet essai.
EMPREINTE = "546C47E96057A946068211C8FA8DE51B53A837AD"
DU_DEPOT = ["rclonefox", "panelicious", "jellyfox", "bluefox-sos"]

PAQUETS = {
    "bf": ["rclonefox", "panelicious"],
    "bf-surface": ["rclonefox", "panelicious"],
    "factice": ["rclonefox"],
}

DEPOT_ATTENDU = {
    "name": "Blue Fox - paquets Linux",
    "baseurl": "https://nextcloud.bluefox.quebec/public.php/dav/files/"
               "pTRfqq6YeNSMfNB/rpm/fedora$releasever/",
    "enabled": "1",
    "type": "rpm-md",
    "gpgcheck": "1",
    "repo_gpgcheck": "1",
    "gpgkey": "file:///etc/pki/rpm-gpg/RPM-GPG-KEY-bluefox-paquets",
    "includepkgs": " ".join(DU_DEPOT),
    # 1 et pas 0 (mesure) : avec 0, dnf5 non interactif echoue en entier
    # chaque jour (bluefox-refresh-md) et bootc-image-builder ne bat plus l'ISO.
    "skip_if_unavailable": "1",
}

AUTOSTART = """[Desktop Entry]
Type=Application
Name=rclonefox
Comment=Upload queue monitor for rclone mounts
Exec=rclonefox --tray
Icon=io.github.bluefoxconsultant.rclonefox
X-KDE-autostart-phase=2
"""

# --- doublures ----------------------------------------------------------------

RPM = r"""#!/bin/bash
# Doublure de rpm : juste ce que setup-bluefox-repo.sh appelle.
echo "rpm $*" >> "$TRACE"
if [ "$1" = "--import" ]; then exit 0; fi
if [ "$1" = "-E" ]; then echo "${STUB_FEDORA:-45}"; exit 0; fi
if [ "$1" = "-q" ] && [ "$2" = "gpg-pubkey" ]; then echo "$STUB_TROUSSEAU"; exit 0; fi
if [ "$1" = "-q" ] && [ "$2" = "--qf" ]; then
    P="$4"
    case "$3" in
        *OPENPGP:pgpsig*) V="STUB_SIG_${P//-/_}"; S="${!V-$SIG_DEPOT}"; [ -n "$S" ] && printf '%b\n' "$S"; exit 0 ;;
        *) echo "$P 1.0-1.fc45"; exit 0 ;;
    esac
fi
if [ "$1" = "-q" ]; then
    case " $STUB_ABSENTS " in *" $2 "*) exit 1 ;; esac
    exit 0
fi
echo "doublure rpm : appel inattendu : $*" >&2; exit 99
"""

RPM_OSTREE = """#!/bin/bash
echo "rpm-ostree $*" >> "$TRACE"
exit "${STUB_OSTREE_RC:-0}"
"""

CURL = """#!/bin/bash
echo "curl $*" >> "$TRACE"
exit "${STUB_CURL_RC:-0}"
"""


def _doublures(tmp_path: Path) -> Path:
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for nom, corps in (("rpm", RPM), ("rpm-ostree", RPM_OSTREE), ("curl", CURL)):
        f = bin_ / nom
        f.write_text(corps)
        f.chmod(0o755)
    return bin_


def _jouer(tmp_path: Path, *paquets: str, script: Path = SCRIPT, **env_en_plus):
    racine = tmp_path / "racine"
    racine.mkdir(exist_ok=True)
    trace = tmp_path / "trace"
    trace.touch()
    env = dict(os.environ)
    env.update({
        "PATH": f"{_doublures(tmp_path) if not (tmp_path / 'bin').exists() else tmp_path / 'bin'}:{os.environ['PATH']}",
        "BFOS_RACINE": str(racine),
        "TRACE": str(trace),
        "SIG_DEPOT": SIG_DEPOT,
        "STUB_TROUSSEAU": EMPREINTE.lower(),
        "STUB_ABSENTS": "",
        "GNUPGHOME": str(tmp_path / "gnupg-inutilise"),
    })
    env.update(env_en_plus)
    p = subprocess.run(["bash", str(script), *paquets], capture_output=True, text=True,
                       timeout=60, env=env, cwd=tmp_path)
    return p, racine, trace.read_text()


def _depot(racine: Path) -> dict:
    texte = (racine / "etc/yum.repos.d/bluefox.repo").read_text()
    lignes = [l for l in texte.splitlines() if l and not l.startswith("#")]
    assert lignes[0] == "[bluefox]"
    paires = [l.split("=", 1) for l in lignes[1:]]
    cles = [k for k, _ in paires]
    assert len(cles) == len(set(cles)), f"cle repetee dans le .repo : {cles}"
    return dict(paires)


# --- execution reelle du script -----------------------------------------------

def test_installation_saine(tmp_path):
    p, racine, trace = _jouer(tmp_path, "rclonefox", "panelicious")
    assert p.returncode == 0, p.stderr
    assert _depot(racine) == DEPOT_ATTENDU
    assert "rpm-ostree install rclonefox panelicious\n" in trace
    assert (racine / "etc/skel/.config/autostart/rclonefox.desktop").read_text() == AUTOSTART
    assert (racine / "etc/pki/rpm-gpg/RPM-GPG-KEY-bluefox-paquets").read_bytes() == CLE.read_bytes()
    assert p.stdout.count("signe par la cle du depot") == 2
    cle = racine / "etc/pki/rpm-gpg/RPM-GPG-KEY-bluefox-paquets"
    assert f"rpm --import {cle}\n" in trace
    assert "/rpm/fedora45/repodata/repomd.xml" in trace


def test_la_sonde_suit_la_version_de_fedora(tmp_path):
    """Au passage a Fedora 46, la sonde doit viser fedora46 (et echouer
    clairement tant que le depot ne le publie pas), pas un fedora45 fige."""
    p, _, trace = _jouer(tmp_path, "rclonefox", STUB_FEDORA="46", STUB_CURL_RC="22")
    assert p.returncode != 0 and "Fedora 46" in p.stderr
    assert "/rpm/fedora46/repodata/repomd.xml" in trace and "fedora45" not in trace


def test_paquet_signe_par_une_autre_cle_refuse(tmp_path):
    p, _, _ = _jouer(tmp_path, "rclonefox", "panelicious", STUB_SIG_panelicious=SIG_FEDORA)
    assert p.returncode != 0
    assert "panelicious n'est pas signe par la cle du depot" in p.stderr


@pytest.mark.parametrize("sig", [
    "",                                                       # aucune signature
    "(none)",
    SIG_DEPOT + "\\n" + SIG_FEDORA,                          # la notre ET une autre
    "RSA/SHA512, Sun Dec 27 00:23:01 2026, Key ID 0000000053a837ad",   # 8 derniers hex seuls
    "RSA/SHA512, Sun Dec 27 00:23:01 2026, Key ID fa8de51b53a837adff",  # notre ID en prefixe
    "RSA/SHA512, Sun Dec 27 00:23:01 2026, Key fingerprint "
    "546c47e96057a946068211c8fa8de51b53a837ad",                # format inconnu
])
def test_signature_autre_que_la_seule_notre_refusee(tmp_path, sig):
    p, _, _ = _jouer(tmp_path, "rclonefox", STUB_SIG_rclonefox=sig)
    assert p.returncode != 0
    assert "rclonefox n'est pas signe par la cle du depot" in p.stderr


def test_echec_de_rpm_ostree_fait_echouer(tmp_path):
    p, racine, _ = _jouer(tmp_path, "rclonefox", STUB_OSTREE_RC="1")
    assert p.returncode != 0
    assert not (racine / "etc/skel/.config/autostart/rclonefox.desktop").exists()


def test_paquet_absent_apres_installation_refuse(tmp_path):
    p, _, _ = _jouer(tmp_path, "rclonefox", "panelicious", STUB_ABSENTS="panelicious")
    assert p.returncode != 0 and "panelicious absent" in p.stderr


def test_depot_injoignable_refuse_avant_d_installer(tmp_path):
    p, _, trace = _jouer(tmp_path, "rclonefox", STUB_CURL_RC="22")
    assert p.returncode != 0 and "injoignable" in p.stderr
    assert "rpm-ostree" not in trace


def test_cle_non_importee_refuse(tmp_path):
    p, _, trace = _jouer(tmp_path, "rclonefox", STUB_TROUSSEAU="87defa4ab94a99a4c8c3112556c464baac421453")
    assert p.returncode != 0 and "trousseau" in p.stderr
    assert "rpm-ostree" not in trace


@pytest.mark.parametrize("alteration", [b" ", b"\n", b"x"])
def test_cle_alteree_refusee_par_le_digest(tmp_path, alteration):
    """Un octet ajoute ne change pas l'empreinte que gpg lit : seul le digest
    voit ce cas, et il doit arreter le script avant tout import."""
    copie = tmp_path / "scripts"
    shutil.copytree(SCRIPTS, copie)
    (copie / "keys" / "bluefox-paquets.asc").write_bytes(CLE.read_bytes() + alteration)
    p, _, trace = _jouer(tmp_path, "rclonefox", script=copie / SCRIPT.name)
    assert p.returncode != 0 and "digest de la cle inattendu" in p.stderr
    assert "--import" not in trace


def test_sans_rclonefox_pas_de_demarrage_automatique(tmp_path):
    p, racine, _ = _jouer(tmp_path, "panelicious")
    assert p.returncode == 0, p.stderr
    assert not (racine / "etc/skel/.config/autostart/rclonefox.desktop").exists()


@pytest.mark.parametrize("nom", ["", "rclonefox;rm", "../x", "Rclonefox", "a b", "sudo", "rclone"])
def test_noms_refuses_avant_tout_geste(tmp_path, nom):
    p, racine, trace = _jouer(tmp_path, "rclonefox", nom)
    assert p.returncode != 0 and "refuse" in p.stderr or "pas un paquet du depot" in p.stderr
    assert p.returncode != 0
    assert trace == "" and not any(racine.iterdir())


def test_sans_paquet_refuse(tmp_path):
    p, racine, trace = _jouer(tmp_path)
    assert p.returncode != 0 and "aucun paquet" in p.stderr
    assert trace == ""


# --- cle, recettes, publication -----------------------------------------------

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
    assert _var("PAQUETS_DU_DEPOT").split() == DU_DEPOT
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


def test_pas_de_demarrage_xdg():
    """Une entree /etc/xdg/autostart lancerait rclonefox sans que la case soit
    cochee, et la decocher ne l'arreterait pas."""
    assert not (REPO / "files/etc/xdg/autostart/rclonefox.desktop").exists()
    code = [l for l in SCRIPT.read_text().splitlines() if not l.lstrip().startswith("#")]
    assert not any("xdg/autostart" in l for l in code)


def test_publication_ne_rebatit_plus_rclonefox_et_vide_son_staging():
    code = PUBLISH.read_text()
    assert "build-rclonefox-rpm" not in code and "RCLONEFOX" not in code
    assert not (REPO / "scripts" / "build-rclonefox-rpm.sh").exists()
    # Un rclonefox.rpm laisse par l'ancienne etape 2c (ignore par git) partirait
    # sinon dans chaque image : l'etape 2 le retire avant bluebuild.
    assert re.search(r'^rm -f "\$\{RPM_STAGING\}"/rclonefox\*\.rpm$', code, re.MULTILINE)
    assert code.index('"${RPM_STAGING}"/rclonefox*.rpm') < code.index('log "3/7')
