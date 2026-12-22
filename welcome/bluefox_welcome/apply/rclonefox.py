"""Relancer rclonefox une fois les montages Nextcloud poses.

rclonefox (livre dans l'image, demarre dans la barre a la connexion) ne lit les
unites ~/.config/systemd/user/*.service qu'a son lancement. A la premiere
session, il demarre en meme temps que cet agent, donc AVANT que les unites de
montage existent : sa liste restait vide jusqu'a la connexion suivante, et son
bouton « ajouter un compte Nextcloud » invitait a monter une deuxieme fois le
meme Nextcloud (relecture adverse du 2026-12-21).

rclonefox n'a pas de commande « relire » : on arrete l'instance qui tourne et on
en relance une, cachee dans la barre. Au mieux : un echec ne bloque rien.
"""
import logging
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

LOG = logging.getLogger("bluefox-welcome.apply.rclonefox")

# Ce que l'instance de barre execute (lanceur /usr/bin/rclonefox du RPM) :
#   python3 -P -m rclonefox [--tray]
# Une ACTION (« rclonefox first <chemin> », menu de Dolphin) est un processus
# court qu'il ne faut pas tuer : seules ces formes-ci sont des instances.
_ARGS_D_INSTANCE = ({b"--tray"}, set())


def _est_instance(argv: list[bytes]) -> bool:
    if b"-m" not in argv:
        return False
    i = argv.index(b"-m")
    if argv[i + 1:i + 2] != [b"rclonefox"]:
        return False
    if not os.path.basename(argv[0]).startswith(b"python"):
        return False
    return set(a for a in argv[i + 2:] if a) in _ARGS_D_INSTANCE


def instances(proc: Path = Path("/proc"), uid: int | None = None) -> list[int]:
    """PID des instances rclonefox de CET usager."""
    uid = os.getuid() if uid is None else uid
    pids = []
    for d in proc.iterdir():
        if not d.name.isdigit():
            continue
        try:
            if d.stat().st_uid != uid:
                continue
            argv = (d / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if _est_instance(argv):
            pids.append(int(d.name))
    return pids


def relancer_rclonefox(
    home: Path | None = None,
    proc: Path = Path("/proc"),
    tuer=os.kill,
    lancer=subprocess.Popen,
    attente: float = 3.0,
) -> tuple[bool, str]:
    """Arrete l'instance de barre et en relance une qui voit les montages.

    Relance aussi quand aucune instance ne tourne ENCORE mais que le demarrage
    automatique est coche (~/.config/autostart/rclonefox.desktop) : si
    l'autostart la lance ensuite, la seconde se range derriere la premiere
    (une seule instance par usager). Ni instance ni demarrage automatique :
    la personne l'a retire, on ne lance rien.
    `home`, `proc`, `tuer`, `lancer` et `attente` sont des coutures d'essai.
    """
    if not shutil.which("rclonefox"):
        return True, "rclonefox absent : rien a relancer"
    home = home or Path.home()
    autostart = home / ".config" / "autostart" / "rclonefox.desktop"
    try:
        arretees = instances(proc)
        for pid in arretees:
            try:
                tuer(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        restantes = list(arretees)
        fin = time.monotonic() + attente
        while restantes and time.monotonic() < fin:
            restantes = [p for p in restantes if (proc / str(p)).exists()]
            if restantes:
                time.sleep(0.1)
        if restantes:
            return False, f"rclonefox ne s'est pas arrete (pid {restantes})"
        if not arretees and not autostart.exists():
            return True, "rclonefox ni lance ni en demarrage automatique : laisse tel quel"
        lancer(["rclonefox", "--tray"], stdin=subprocess.DEVNULL,
               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
               start_new_session=True)
        return True, ("rclonefox relance" if arretees else "rclonefox lance")
    except Exception as e:  # au mieux, jamais bloquant
        LOG.exception("relancer_rclonefox")
        return False, f"relance de rclonefox impossible : {e}"
