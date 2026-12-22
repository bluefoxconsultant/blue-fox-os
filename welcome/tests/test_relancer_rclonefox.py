"""rclonefox ne lit les unites de montage qu'a son lancement : a la premiere
session, il demarre avant que l'agent les ecrive. L'agent le relance donc une
fois les montages poses — sans jamais tuer une ACTION en cours (menu Dolphin)
ni le processus d'un autre usager."""
import os
import signal
from pathlib import Path

import pytest

from bluefox_welcome.apply import rclonefox as rf


def _proc(tmp_path: Path, processus: dict[int, list[str]]) -> Path:
    proc = tmp_path / "proc"
    proc.mkdir()
    (proc / "self").mkdir()
    for pid, argv in processus.items():
        d = proc / str(pid)
        d.mkdir()
        (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")
    return proc


@pytest.fixture(autouse=True)
def _rclonefox_installe(monkeypatch):
    monkeypatch.setattr(rf.shutil, "which", lambda nom: "/usr/bin/" + nom)


def test_ne_reconnait_que_les_instances(tmp_path):
    proc = _proc(tmp_path, {
        10: ["python3", "-P", "-m", "rclonefox", "--tray"],
        11: ["python3", "-P", "-m", "rclonefox"],
        12: ["python3", "-P", "-m", "rclonefox", "first", "/home/u/Nextcloud/a.pdf"],
        13: ["python3", "-m", "rclonefoxtools"],
        14: ["bash", "-m", "rclonefox"],
        15: ["rclone", "mount", "bf-nc:", "/home/u/Nextcloud"],
    })
    assert sorted(rf.instances(proc)) == [10, 11]


def test_ignore_les_processus_d_un_autre_usager(tmp_path):
    proc = _proc(tmp_path, {10: ["python3", "-P", "-m", "rclonefox", "--tray"]})
    assert rf.instances(proc, uid=os.getuid() + 1) == []


def test_arrete_puis_relance_cache_dans_la_barre(tmp_path):
    proc = _proc(tmp_path, {10: ["python3", "-P", "-m", "rclonefox", "--tray"]})
    tues, lances = [], []

    def tuer(pid, sig):
        tues.append((pid, sig))
        (proc / str(pid) / "cmdline").unlink()
        (proc / str(pid)).rmdir()

    ok, msg = rf.relancer_rclonefox(home=tmp_path, proc=proc, tuer=tuer,
                                    lancer=lambda argv, **kw: lances.append((argv, kw)))
    assert ok, msg
    assert tues == [(10, signal.SIGTERM)]
    assert [a for a, _ in lances] == [["rclonefox", "--tray"]]
    assert lances[0][1]["start_new_session"] is True
    assert msg == "rclonefox relance"


def test_ne_relance_pas_tant_que_l_ancienne_tourne(tmp_path):
    proc = _proc(tmp_path, {10: ["python3", "-P", "-m", "rclonefox", "--tray"]})
    lances = []
    ok, msg = rf.relancer_rclonefox(home=tmp_path, proc=proc, tuer=lambda p, s: None,
                                    lancer=lambda argv, **kw: lances.append(argv),
                                    attente=0.2)
    assert not ok and "ne s'est pas arrete" in msg
    assert lances == []


def test_lance_si_le_demarrage_automatique_est_coche(tmp_path):
    proc = _proc(tmp_path, {})
    autostart = tmp_path / ".config" / "autostart" / "rclonefox.desktop"
    autostart.parent.mkdir(parents=True)
    autostart.write_text("[Desktop Entry]\n")
    lances = []
    ok, msg = rf.relancer_rclonefox(home=tmp_path, proc=proc,
                                    lancer=lambda argv, **kw: lances.append(argv))
    assert ok and lances == [["rclonefox", "--tray"]]


def test_ne_lance_rien_si_la_personne_l_a_retire(tmp_path):
    lances = []
    ok, msg = rf.relancer_rclonefox(home=tmp_path, proc=_proc(tmp_path, {}),
                                    lancer=lambda argv, **kw: lances.append(argv))
    assert ok and lances == []


def test_sans_rclonefox_rien(tmp_path, monkeypatch):
    monkeypatch.setattr(rf.shutil, "which", lambda nom: None)
    ok, msg = rf.relancer_rclonefox(home=tmp_path, proc=_proc(tmp_path, {}),
                                    lancer=lambda *a, **k: pytest.fail("lance"))
    assert ok and "absent" in msg


def test_un_echec_ne_bloque_pas(tmp_path):
    def lancer(argv, **kw):
        raise OSError("pas de session")
    autostart = tmp_path / ".config" / "autostart" / "rclonefox.desktop"
    autostart.parent.mkdir(parents=True)
    autostart.write_text("")
    ok, msg = rf.relancer_rclonefox(home=tmp_path, proc=_proc(tmp_path, {}), lancer=lancer)
    assert not ok and "impossible" in msg


def test_l_agent_relance_apres_les_montages():
    src = (Path(rf.__file__).parents[1] / "main.py").read_text()
    montage = src.index("apply_rclone_mount(\n                tenant")
    relance = src.index("ok, msg = relancer_rclonefox()")
    assert montage < relance
