"""bluefox-rclonefox-migrer : un poste installe avant rclonefox recoit, une fois,
la socket rc sur ses unites de montage et le demarrage automatique.

La propriete qui compte : une unite a l'ANCIEN format, migree, est identique a
l'octet pres a ce que l'agent d'accueil ecrit aujourd'hui. Sinon un poste
migre et un poste neuf divergeraient en silence."""
import importlib.machinery
import importlib.util
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "files" / "usr" / "libexec" / "bluefox-rclonefox-migrer"
UNITE = REPO / "files" / "usr" / "lib" / "systemd" / "user" / "bluefox-rclonefox-migrer.service"

sys.path.insert(0, str(REPO / "welcome"))
from bluefox_welcome.apply import rclone_mount  # noqa: E402


def _charger():
    chargeur = importlib.machinery.SourceFileLoader("bluefox_rclonefox_migrer", str(SCRIPT))
    spec = importlib.util.spec_from_loader(chargeur.name, chargeur)
    mod = importlib.util.module_from_spec(spec)
    chargeur.exec_module(mod)
    return mod


M = _charger()

# Ce qu'ecrivait bluefox-welcome 0.3.0 (avant la socket), recopie tel quel.
def ancienne_principale(mp: str) -> str:
    return (
        "[Unit]\nDescription=Blue Fox OS - Nextcloud rclone mount\n"
        "After=network-online.target\nWants=network-online.target\n\n"
        "[Service]\nType=notify\n"
        f"ExecStartPre=/usr/bin/mkdir -p {mp}\n"
        f"ExecStart=/usr/bin/rclone mount bf-nc: {mp} --vfs-cache-mode writes "
        "--vfs-cache-max-age 24h --dir-cache-time 5m --poll-interval 30s\n"
        f"ExecStop=/bin/fusermount3 -u {mp}\nRestart=on-failure\nRestartSec=10\n\n"
        "[Install]\nWantedBy=default.target\n")


def ancienne_session(remote: str, mp: str) -> str:
    return (
        "[Unit]\n"
        f"Description=Blue Fox OS - Nextcloud rclone mount ({mp})\n"
        "After=network-online.target\nWants=network-online.target\n\n"
        "[Service]\nType=notify\n"
        f"ExecStartPre=/usr/bin/mkdir -p {mp}\n"
        f"ExecStart=/usr/bin/rclone mount bf-nc:{remote} {mp} --vfs-cache-mode writes "
        "--vfs-cache-max-age 24h --dir-cache-time 5m --poll-interval 30s\n"
        f"ExecStop=/bin/fusermount3 -u {mp}\nRestart=on-failure\nRestartSec=10\n\n"
        "[Install]\nWantedBy=default.target\n")


@pytest.fixture
def home(tmp_path):
    (tmp_path / ".config" / "systemd" / "user").mkdir(parents=True)
    return tmp_path


@pytest.fixture
def skel(tmp_path):
    s = tmp_path / "skel-rclonefox.desktop"
    s.write_text("[Desktop Entry]\nExec=rclonefox --tray\n")
    return s


def _ecrire(home, nom, texte):
    p = home / ".config" / "systemd" / "user" / nom
    p.write_text(texte)
    return p


def _passer(home, skel):
    return M.passe(home, rclone_mount._rc_lines, systemctl=False, skel=skel)


def test_unite_principale_migree_egale_l_unite_neuve(home, skel, monkeypatch):
    mp = str(home / "Nextcloud")
    u = _ecrire(home, "rclone-nc.service", ancienne_principale(mp))
    code, _ = _passer(home, skel)
    assert code == 0
    monkeypatch.setattr(rclone_mount, "SYSTEMD_UNIT_TMPL", Path("/nulle/part"))
    assert u.read_text() == rclone_mount._render_systemd_unit(mp)


@pytest.mark.parametrize("nom", ["projets", "dossier-partage-de-l-equipe-" * 3 + "x"])
def test_unite_de_session_migree_egale_l_unite_neuve(home, skel, nom):
    mp = str(home / "Nextcloud" / nom)
    stem = f"rclone-nc-{nom}"
    u = _ecrire(home, stem + ".service", ancienne_session("Projets", mp))
    assert _passer(home, skel)[0] == 0
    assert u.read_text() == rclone_mount._render_session_unit("Projets", mp, stem)


def test_copie_de_l_ancienne_unite_et_mode_garde(home, skel):
    ancien = ancienne_principale(str(home / "Nextcloud"))
    u = _ecrire(home, "rclone-nc.service", ancien)
    u.chmod(0o600)
    _passer(home, skel)
    assert (u.parent / "rclone-nc.service.avant-rclonefox").read_text() == ancien
    assert oct(u.stat().st_mode & 0o777) == "0o600"
    assert not list(u.parent.glob(".*.tmp"))


def test_une_unite_qui_a_deja_sa_socket_n_est_pas_touchee(home, skel):
    neuf = rclone_mount._render_session_unit("A", str(home / "A"), "rclone-nc-a")
    u = _ecrire(home, "rclone-nc-a.service", neuf)
    _passer(home, skel)
    assert u.read_text() == neuf
    assert not (u.parent / "rclone-nc-a.service.avant-rclonefox").exists()


def test_une_unite_etrangere_n_est_pas_touchee(home, skel):
    etrangere = ancienne_principale("/x").replace("Blue Fox OS - Nextcloud rclone mount", "Mon montage")
    u = _ecrire(home, "rclone-nc.service", etrangere)
    code, messages = _passer(home, skel)
    assert u.read_text() == etrangere and code == 0
    assert any("pas ecrite par Blue Fox OS" in m for m in messages)


def test_forme_inattendue_laissee_et_la_passe_se_rejouera(home, skel):
    bizarre = ancienne_principale("/x").replace(" --vfs-cache-mode", " \\\n  --vfs-cache-mode")
    u = _ecrire(home, "rclone-nc.service", bizarre)
    code, _ = _passer(home, skel)
    assert code == 1 and u.read_text() == bizarre
    assert not M.temoin(home).exists()


def test_lien_symbolique_laisse_tel_quel(home, skel, tmp_path):
    cible = tmp_path / "ailleurs.service"
    cible.write_text(ancienne_principale("/x"))
    lien = home / ".config/systemd/user/rclone-nc.service"
    lien.symlink_to(cible)
    _passer(home, skel)
    assert lien.is_symlink(), "le lien a ete remplace par un fichier"
    assert "--rc-addr" not in cible.read_text()


def test_demarrage_automatique_coche_une_fois_sans_ecraser(home, skel):
    assert _passer(home, skel)[0] == 0
    auto = home / ".config/autostart/rclonefox.desktop"
    assert auto.read_text() == skel.read_text()
    auto.write_text("[Desktop Entry]\nHidden=true\n")      # la personne l'a change
    _passer(home, skel)
    assert auto.read_text() == "[Desktop Entry]\nHidden=true\n"
    assert M.temoin(home).exists()


def test_l_unite_ne_tourne_qu_une_fois_et_est_activee():
    texte = UNITE.read_text()
    assert "ConditionPathExists=!%h/.local/state/bluefox/rclonefox-migre" in texte
    assert str(M.temoin(Path("/H"))) == "/H/.local/state/bluefox/rclonefox-migre"
    assert "ExecStart=/usr/libexec/bluefox-rclonefox-migrer" in texte
    assert "restart" not in texte.lower()
    for nom in ("bf.yml", "bf-surface.yml", "factice.yml"):
        assert "- bluefox-rclonefox-migrer.service" in (REPO / "recipes" / nom).read_text(), nom


def test_ne_redemarre_aucun_montage():
    code = SCRIPT.read_text()
    assert '"restart"' not in code and "try-restart" not in code
