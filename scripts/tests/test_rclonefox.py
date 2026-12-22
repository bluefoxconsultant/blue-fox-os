"""rclonefox livre par defaut dans l'image, dans sa DERNIERE version publiee.

Choix d'Olivier (2026-12-21) : chaque construction lit la derniere version de
rclonefox en amont, sans numero tenu dans ce depot. Ce que ces essais tiennent :
  - aucune version n'est codee en dur, et sans reseau la construction REFUSE au
    lieu de retomber sur une version supposee ;
  - la version embarquee est etiquetee sur l'image et relue apres publication,
    puisque la revision git ne la dit pas ;
  - le RPM suit la regle de bluefox-welcome : signe sur l'hote, cle privee hors
    du container, signature verifiee dans l'image avant rpm-ostree install.
"""

import os
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
BUILD = REPO / "scripts" / "build-rclonefox-rpm.sh"
SPEC = REPO / "rclonefox" / "rclonefox.spec"
INSTALL = REPO / "files" / "scripts" / "install-rclonefox-rpm.sh"
PUBLISH = REPO / "scripts" / "publish-image.sh"
PUBLIABLES = ("bf.yml", "bf-surface.yml", "factice.yml")
ETIQUETTE = "io.github.bluefoxconsultant.rclonefox.version"


def _code(path: Path) -> str:
    return "\n".join(l for l in path.read_text().splitlines()
                     if not l.lstrip().startswith("#"))


def test_scripts_presents_et_executables():
    for path in (BUILD, INSTALL):
        assert path.is_file(), path
        assert path.stat().st_mode & 0o111, f"{path.name} non executable"


@pytest.mark.parametrize("nom", PUBLIABLES)
def test_chaque_recette_installe_rclonefox_apres_le_welcome(nom):
    texte = (REPO / "recipes" / nom).read_text()
    # La ligne qui EXECUTE le script, pas un commentaire qui le nomme.
    welcome = texte.find('exec bash "$D/install-welcome-rpm.sh"')
    rclonefox = texte.find('exec bash "$D/install-rclonefox-rpm.sh"')
    assert rclonefox != -1, f"{nom} n'installe pas rclonefox"
    # La cle Blue Fox arrive avec le welcome : rclonefox s'installe apres.
    assert -1 < welcome < rclonefox, nom
    assert not re.search(r"rpm-ostree install /usr/share/bluefox/rpm-staging/rclonefox",
                         texte), f"{nom} installe rclonefox sans verifier sa signature"


@pytest.mark.parametrize("nom", PUBLIABLES + ("_base.yml",))
def test_chaque_recette_etiquette_la_version_embarquee(nom):
    texte = (REPO / "recipes" / nom).read_text()
    assert re.search(rf'^\s+{re.escape(ETIQUETTE)}: "\$\{{BF_RCLONEFOX_VERSION\}}"\s*$',
                     texte, re.MULTILINE), nom


def test_publication_construit_exporte_et_relit_la_version():
    code = _code(PUBLISH)
    assert "./scripts/build-rclonefox-rpm.sh" in code
    assert "export BF_RCLONEFOX_VERSION" in code
    assert '"${RPM_STAGING}/rclonefox.rpm"' in code
    # Relue sur l'image publiee, comme la revision : shellexpand laisse passer
    # une variable absente sans erreur.
    assert code.count(ETIQUETTE) >= 2, "l'etape 7 doit relire l'etiquette (skopeo puis podman)"
    assert '[ "$RCLONEFOX_LABEL" = "$BF_RCLONEFOX_VERSION" ] || die' in code
    # Construit AVANT bluebuild, sinon l'image ne le contient pas.
    assert code.index("build-rclonefox-rpm.sh") < code.index("bluebuild build")


def test_aucune_version_codee_en_dur():
    spec = SPEC.read_text()
    assert re.search(r"^Version:\s+%\{rclonefox_version\}\s*$", spec, re.MULTILINE)
    assert "%{error:" in spec, "un rpmbuild sans version doit echouer, pas prendre un defaut"
    assert not re.search(r"RCLONEFOX_VERSION:-[0-9]", BUILD.read_text())


def _bloc_container() -> str:
    corps = BUILD.read_text()
    debut = corps.index("podman run --rm")
    return corps[debut:corps.index("\n    '\n", debut)]


def test_le_container_ne_voit_pas_le_depot():
    """Relecture adverse du 2026-12-21 (bloquant) : monte en ecriture, le depot
    laissait le code amont reecrire sign-welcome-rpm.sh et publish-image.sh, que
    l'hote execute ensuite avec les cles."""
    bloc = _bloc_container()
    montages = re.findall(r'-v "([^"]+)"', bloc)
    assert montages == ["${ENTREE}:/entree:ro,z", "${SORTIE}:/sortie:z"], montages
    assert "REPO_ROOT" not in bloc
    assert "GPG" not in bloc and "gnupg" not in bloc.lower()
    assert "--volume" not in bloc and "--mount" not in bloc
    # Plus de chemin natif : le code amont ne tourne jamais sur l'hote.
    assert "native_rpm_stack" not in BUILD.read_text()
    assert "exec podman run" not in BUILD.read_text()


def test_rien_n_est_signe_sans_controle():
    code = _code(BUILD)
    controle = code.index('verifier_paquet "$RPM_RENDU"')
    signature = code.index("sign-welcome-rpm.sh")
    assert controle < signature
    # Un seul chemin signe, jamais un glob du dossier de sortie.
    assert '"$REPO_ROOT/scripts/sign-welcome-rpm.sh" "$OUT_DIR/$ATTENDU"' in code
    assert "--scripts --triggers" in code
    assert "0o7000" in code, "setuid/setgid/sticky refuses"


def test_publication_reverifie_l_arbre_apres_le_code_amont():
    code = _code(PUBLISH)
    etape = code.index("./scripts/build-rclonefox-rpm.sh")
    assert code.index("git -C \"$WORKDIR\" status --porcelain", etape) < code.index("bluebuild build")


def test_l_installeur_verifie_la_signature_deux_fois():
    code = _code(INSTALL)
    assert "rpm -qp --qf '%{OPENPGP}' \"$RPM\"" in code
    verif = code.find('KOUT="$(rpm -Kv "$RPM" 2>&1)"')
    assert verif != -1, "la validite de la signature n'est pas verifiee"
    assert re.search(r'grep -Eqi "signature\.\*\$\{KEY_RPM_ID\}\.\*: OK"', code)
    assert verif < code.index('rpm-ostree install "$RPM"')
    # Le dossier de staging est partage : notre paquet seul.
    assert not re.search(r"rm\s+-[a-z]*r[a-z]*\s+\S*rpm-staging", code)


def _faux_outils(tmp_path: Path, api: str | None = None) -> dict:
    """curl et gh qui echouent (derniere version illisible), ou un curl qui rend
    `api` ; git et podman qui echouent : aucun essai ne touche le reseau."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for outil in ("curl", "gh", "podman", "git"):
        f = bin_dir / outil
        if outil == "curl" and api is not None:
            f.write_text("#!/bin/sh\ncat <<'FIN'\n" + api + "\nFIN\n")
        else:
            f.write_text("#!/bin/sh\nexit 1\n")
        f.chmod(0o755)
    env = dict(os.environ)
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env.pop("RCLONEFOX_VERSION", None)
    env.pop("RCLONEFOX_VERSION_PRECEDENTE", None)
    env["RCLONEFOX_BUILD_DIR"] = str(tmp_path / "build")
    return env


def test_sans_reseau_la_construction_refuse(tmp_path):
    env = _faux_outils(tmp_path)
    p = subprocess.run(["bash", str(BUILD), str(tmp_path / "out")], env=env,
                       capture_output=True, text=True, timeout=60)
    assert p.returncode != 0
    assert "impossible de lire la derniere version" in p.stderr
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("version", ["1.0-rc1", "v", "0.7.0 ", "latest"])
def test_version_forcee_inutilisable_refusee(tmp_path, version):
    env = _faux_outils(tmp_path)
    env["RCLONEFOX_VERSION"] = version
    p = subprocess.run(["bash", str(BUILD), str(tmp_path / "out")], env=env,
                       capture_output=True, text=True, timeout=60)
    assert p.returncode != 0
    assert "inutilisable comme version RPM" in p.stderr


def _jouer(env, tmp_path):
    return subprocess.run(["bash", str(BUILD), str(tmp_path / "out")], env=env,
                          capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize("tag", ["v1.0-rc1", "v0.7.0;id", "", "main"])
def test_version_lue_sur_l_api_inutilisable_refusee(tmp_path, tag):
    p = _jouer(_faux_outils(tmp_path, api='{"tag_name": "%s"}' % tag), tmp_path)
    assert p.returncode != 0
    assert ("inutilisable comme version RPM" in p.stderr
            or "impossible de lire la derniere version" in p.stderr), p.stderr


def test_une_derniere_version_plus_ancienne_est_refusee(tmp_path):
    env = _faux_outils(tmp_path, api='{"tag_name": "v0.6.9"}')
    env["RCLONEFOX_VERSION_PRECEDENTE"] = "0.7.0"
    p = _jouer(env, tmp_path)
    assert p.returncode != 0 and "PLUS ANCIENNE" in p.stderr


@pytest.mark.parametrize("precedente", ["0.6.9", "0.7.0", "", "0.10.0-dirty"])
def test_meme_version_ou_plus_recente_passe_le_controle(tmp_path, precedente):
    env = _faux_outils(tmp_path, api='{"tag_name": "v0.7.0"}')
    env["RCLONEFOX_VERSION_PRECEDENTE"] = precedente
    p = _jouer(env, tmp_path)
    # Il va jusqu'aux sources (git factice qui echoue), donc au-dela du controle.
    assert "PLUS ANCIENNE" not in p.stderr and "git init impossible" in p.stderr, p.stderr


def test_une_version_forcee_passe_outre_le_retour_en_arriere(tmp_path):
    env = _faux_outils(tmp_path)
    env["RCLONEFOX_VERSION"] = "0.6.9"
    env["RCLONEFOX_VERSION_PRECEDENTE"] = "0.7.0"
    p = _jouer(env, tmp_path)
    assert "PLUS ANCIENNE" not in p.stderr and "FORCE en 0.6.9" in p.stderr


def test_demarrage_automatique_par_skel_pas_par_xdg():
    """rclonefox lit son reglage dans ~/.config/autostart/rclonefox.desktop :
    une entree /etc/xdg/autostart le lancerait sans que la case soit cochee."""
    spec = SPEC.read_text()
    assert "%{_sysconfdir}/skel/.config/autostart/rclonefox.desktop" in spec
    assert "Exec=rclonefox --tray" in spec
    assert "xdg/autostart" not in _code(SPEC)
    assert not (REPO / "files" / "etc" / "xdg" / "autostart" / "rclonefox.desktop").exists()


# --- verifier_paquet : la seule barriere avant la signature -----------------
# Le build.sh amont tourne en root dans le container et peut forger le RPM
# rendu. Ces essais jouent les deux controles du script (extraits tels quels)
# sur des listes piegees, comme les rendrait rpm (relecture adverse 2).

def _controles() -> list[str]:
    corps = BUILD.read_text()
    blocs = re.findall(r"<<'PY' \|\| die [^\n]*\n(.*?)\nPY\n", corps, re.S)
    assert len(blocs) == 2, "deux controles python attendus (dependances, fichiers)"
    return blocs


def _juger(tmp_path, bloc: str, contenu: str) -> subprocess.CompletedProcess:
    entree = tmp_path / "liste.txt"
    entree.write_text(contenu)
    return subprocess.run(["python3", "-I", "-", str(entree)], input=bloc,
                          capture_output=True, text=True, timeout=30)


SAIN_DEPS = ("P application()\nP application(io.github.bluefoxconsultant.rclonefox.desktop)\n"
             "P config(rclonefox)\nP metainfo()\n"
             "P metainfo(io.github.bluefoxconsultant.rclonefox.metainfo.xml)\n"
             "P rclonefox\nP rclonefox(x86-64)\n")


def test_dependances_saines_acceptees(tmp_path):
    assert _juger(tmp_path, _controles()[0], SAIN_DEPS).returncode == 0


@pytest.mark.parametrize("ligne", ["O firewalld", "C sudo", "P tailscale",
                                   "S (kernel)", "E dolphin", "P rclonefox-extra"])
def test_dependance_piegee_refusee(tmp_path, ligne):
    p = _juger(tmp_path, _controles()[0], SAIN_DEPS + ligne + "\n")
    assert p.returncode != 0 and ligne in p.stderr


def _f(mode="100755", u="root", g="root", caps="", chemin="/usr/bin/rclonefox"):
    return f"{mode}\t{u}\t{g}\t{caps}\t{chemin}\n"


SAIN_FICHIERS = (_f() + _f(chemin="/usr/bin/rclonefox-overlay-probe")
                 + _f("40755", chemin="/usr/share/rclonefox")
                 + _f("100644", chemin="/usr/share/rclonefox/rclonefox/__init__.py")
                 + _f("120777", chemin="/usr/lib/.build-id/ab/cdef0123")
                 + _f("100644", chemin="/etc/skel/.config/autostart/rclonefox.desktop"))


def test_fichiers_sains_acceptes(tmp_path):
    p = _juger(tmp_path, _controles()[1], SAIN_FICHIERS)
    assert p.returncode == 0, p.stderr


def test_sans_etiquette_de_capacites_none_partout_accepte(tmp_path):
    contenu = "".join(l.replace("\troot\troot\t\t", "\troot\troot\t(none)\t")
                      for l in SAIN_FICHIERS.splitlines(True))
    assert contenu.count("(none)") == 6
    assert _juger(tmp_path, _controles()[1], contenu).returncode == 0


@pytest.mark.parametrize("piege", [
    _f(caps="cap_setuid=ep", chemin="/usr/bin/rclonefox-overlay-probe"),   # setuid sans le bit
    _f(caps="(none)", chemin="/usr/share/rclonefox/x"),                     # (none) isole : etiquette presente
    _f("104755"),                                                           # setuid
    _f("102755"),                                                           # setgid
    _f("100664", chemin="/etc/skel/.config/autostart/rclonefox.desktop"),  # g+w
    _f("100646", chemin="/usr/share/rclonefox/x"),                          # o+w
    _f("60644", chemin="/usr/share/rclonefox/disque"),                      # peripherique bloc
    _f("10644", chemin="/usr/share/rclonefox/fifo"),                        # fifo
    _f(g="wheel"),                                                          # proprietaire
    _f(u="livv"),
    _f(chemin="/usr/lib/systemd/system/evil.service"),                      # hors liste
    _f(chemin="/usr/share/rclonefox/../../../etc/sudoers"),
    "100755\troot\troot\t\t/usr/bin/rclonefox\tde trop\n",                 # decoupage casse
])
def test_fichier_piege_refuse(tmp_path, piege):
    p = _juger(tmp_path, _controles()[1], SAIN_FICHIERS + piege)
    assert p.returncode != 0, piege


def test_controle_voit_les_declencheurs_de_fichiers_et_les_capacites():
    code = _code(BUILD)
    assert "--scripts --triggers --filetriggers" in code
    for etiquette in ("%{FILECAPS}", "%{FILEUSERNAME}", "%{FILEGROUPNAME}",
                      "%{OBSOLETES}", "%{CONFLICTS}", "%{PROVIDENAME}"):
        assert etiquette in code, etiquette
