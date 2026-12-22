"""Configure rclone WebDAV mount for Nextcloud as a systemd --user unit.

Writes:
- ~/.config/rclone/rclone.conf with a `bf-nc` remote (vendor=nextcloud)
- ~/.config/systemd/user/rclone-nc.service that mounts ~/Nextcloud at login

Each unit switches on rclone's remote control on a private unix socket,
$XDG_RUNTIME_DIR/rclonefox/<unit>.sock, in a folder only the user can enter
(RuntimeDirectoryMode=0700). That is how rclonefox, shipped in the image,
finds the mount and shows its upload queue: it reads `--rc-addr` from the
unit's ExecStart (rclonefox/discovery.py). Same layout as the units rclonefox
writes itself (docs/reference/mount-units.md upstream).

Then enables the unit so it starts now and on every login.

Security note: the rclone.conf contains the user's Nextcloud password in
obscured form (rclone's xor scheme, not encryption). KDE Wallet integration
is out of scope for v1 — same trust model as ~/.netrc or stored Akonadi DAV
credentials. Documented in commit message.
"""
import base64
import hashlib
import logging
import re
import shutil
import subprocess
import urllib.parse
from pathlib import Path

from ..secure_file import write_private
from ..tenant import get_service_url

LOG = logging.getLogger("bluefox-welcome.apply.rclone_mount")

TEMPLATE_DIR = Path("/usr/share/bluefox/templates")
RCLONE_CONF_TMPL = TEMPLATE_DIR / "rclone.conf.tmpl"
SYSTEMD_UNIT_TMPL = TEMPLATE_DIR / "rclone-nc.service.tmpl"

# Dossier des sockets de controle, sous $XDG_RUNTIME_DIR (%t pour systemd).
# Le nom est celui qu'attend rclonefox : sa version Flatpak ne voit QUE ce
# dossier-la.
RC_SOCKET_DIR = "rclonefox"


def rc_socket(unit_stem: str) -> str:
    """Adresse --rc-addr d'une unite : unix://%t/rclonefox/<unite>.sock.

    ⚠️ Un chemin de socket unix ne depasse pas 107 octets. Sous
    /run/user/<uid>/rclonefox/ il reste ~70 caracteres au nom : un nom de
    montage tres long est donc raccourci, avec une empreinte pour que deux
    montages ne partagent jamais une socket.
    """
    nom = unit_stem
    if len(nom) > 60:
        nom = nom[:50] + "-" + hashlib.sha1(unit_stem.encode()).hexdigest()[:8]
    return f"unix://%t/{RC_SOCKET_DIR}/{nom}.sock"


def _rc_lines(unit_stem: str) -> tuple[str, str, str]:
    """(ExecStartPre de menage, drapeaux rc, directives RuntimeDirectory)."""
    adresse = rc_socket(unit_stem)
    chemin = adresse[len("unix://"):]
    # rclone refuse de demarrer si le fichier de socket existe deja (reste
    # d'un plantage) : on le retire avant chaque demarrage.
    menage = f"ExecStartPre=/usr/bin/rm -f {chemin}\n"
    drapeaux = f" --rc --rc-addr {adresse} --rc-no-auth"
    # 0700 : seul l'usager entre dans le dossier, donc seul lui joint la
    # socket (d'ou --rc-no-auth). Preserve : sans lui, l'arret d'UN montage
    # effacerait le dossier, et les sockets des autres avec.
    runtime = ("RuntimeDirectory=rclonefox\n"
               "RuntimeDirectoryMode=0700\n"
               "RuntimeDirectoryPreserve=yes\n")
    return menage, drapeaux, runtime


def _obscure_password(password: str) -> str:
    """Le mot de passe sous la forme qu'attend rclone (`rclone obscure`).

    ⚠️ Refuse plutot que de retomber sur le clair (2026-09-23). La version
    precedente rendait le mot de passe TEL QUEL quand rclone manquait ou
    echouait, alors que sa docstring promettait du base64 : le mot de passe
    d'application Nextcloud finissait en clair dans rclone.conf, et rclone,
    qui attend une valeur obscurcie, refusait de toute facon de monter. Un
    echec franc ne coute rien de plus et ne laisse rien trainer. (Obscurcir
    n'est pas chiffrer : c'est la forme de rclone, cle publique.)
    """
    rclone = shutil.which("rclone")
    if not rclone:
        raise RuntimeError("rclone absent : mot de passe non ecrit")
    try:
        result = subprocess.run(
            [rclone, "obscure", password],
            capture_output=True, text=True, check=True, timeout=5,
        )
    except Exception as e:
        raise RuntimeError(f"rclone obscure a echoue ({e}) : mot de passe non ecrit") from e
    obscured = result.stdout.strip()
    if not obscured or obscured == password:
        raise RuntimeError("rclone obscure n'a rien rendu d'utilisable : mot de passe non ecrit")
    return obscured


def _render_rclone_conf(nc_url: str, user: str, obscured_password: str) -> str:
    if RCLONE_CONF_TMPL.exists():
        tmpl = RCLONE_CONF_TMPL.read_text()
    else:
        tmpl = (
            "[bf-nc]\n"
            "type = webdav\n"
            "url = {webdav_url}\n"
            "vendor = nextcloud\n"
            "user = {user}\n"
            "pass = {password}\n"
        )
    webdav_url = nc_url.rstrip("/") + "/remote.php/dav/files/" + \
        urllib.parse.quote(user, safe="")
    return tmpl.format(
        webdav_url=webdav_url,
        user=user,
        password=obscured_password,
    )


def _render_systemd_unit(mount_point: str) -> str:
    if SYSTEMD_UNIT_TMPL.exists():
        tmpl = SYSTEMD_UNIT_TMPL.read_text()
    else:
        tmpl = (
            "[Unit]\n"
            "Description=Blue Fox OS - Nextcloud rclone mount\n"
            "After=network-online.target\n"
            "Wants=network-online.target\n"
            "\n"
            "[Service]\n"
            "Type=notify\n"
            "ExecStartPre=/usr/bin/mkdir -p {mount_point}\n"
            "ExecStartPre=/usr/bin/rm -f %t/rclonefox/rclone-nc.sock\n"
            "ExecStart=/usr/bin/rclone mount bf-nc: {mount_point} "
            "--vfs-cache-mode writes --vfs-cache-max-age 24h "
            "--dir-cache-time 5m --poll-interval 30s "
            "--rc --rc-addr unix://%t/rclonefox/rclone-nc.sock --rc-no-auth\n"
            "ExecStop=/bin/fusermount3 -u {mount_point}\n"
            "Restart=on-failure\n"
            "RestartSec=10\n"
            "RuntimeDirectory=rclonefox\n"
            "RuntimeDirectoryMode=0700\n"
            "RuntimeDirectoryPreserve=yes\n"
            "\n"
            "[Install]\n"
            "WantedBy=default.target\n"
        )
    return tmpl.format(mount_point=mount_point)


def apply_rclone_mount(
    tenant: dict,
    user: str,
    password: str,
    home: Path | None = None,
    run_systemctl: bool = True,
) -> tuple[bool, str]:
    """Write rclone.conf + systemd --user unit, then enable+start it.

    `home` and `run_systemctl` are seams for tests.
    """
    if not user or not password:
        return False, "user/password manquant"
    nc_url = get_service_url(tenant, "nextcloud")
    if not nc_url:
        return False, "URL Nextcloud absente du tenant"

    home = home or Path.home()
    rclone_dir = home / ".config" / "rclone"
    systemd_user_dir = home / ".config" / "systemd" / "user"
    mount_point = home / "Nextcloud"

    try:
        rclone_dir.mkdir(parents=True, exist_ok=True)
        systemd_user_dir.mkdir(parents=True, exist_ok=True)
        mount_point.mkdir(parents=True, exist_ok=True)

        obscured = _obscure_password(password)
        write_private(rclone_dir / "rclone.conf",
                      _render_rclone_conf(nc_url, user, obscured))

        unit_path = systemd_user_dir / "rclone-nc.service"
        unit_path.write_text(_render_systemd_unit(str(mount_point)))

        if run_systemctl:
            subprocess.run(
                ["systemctl", "--user", "daemon-reload"],
                check=False, timeout=10,
            )
            subprocess.run(
                ["systemctl", "--user", "enable", "--now", "rclone-nc.service"],
                check=False, timeout=15,
            )
        return True, f"Nextcloud monté sur {mount_point}"
    except Exception as e:
        LOG.exception("apply_rclone_mount failed")
        return False, f"erreur rclone : {e}"


def _slugify(name: str) -> str:
    """systemd-unit-safe slug for a mount name."""
    s = re.sub(r"[^a-z0-9-]+", "-", (name or "").lower()).strip("-")
    return s or "mount"


_PREFIXES_DAV = ("remote.php/dav/files", "remote.php/webdav")


def chemin_distant(remote_path: str, user: str) -> str:
    """Chemin d'un montage, RELATIF a la racine WebDAV de la personne.

    ⚠️ bf_policy (Odoo) decrit un montage par son chemin SERVEUR, et son
    defaut est « /remote.php/dav/files/ ». Le remote bf-nc pointe deja sur
    .../remote.php/dav/files/<user> : recopier ce chemin montait
    .../files/<user>/remote.php/dav/files, un dossier qui n'existe pas
    (#26870, 2026-10-24 : rien dans Dolphin). On retire donc le prefixe DAV,
    puis le nom de la personne s'il suit."""
    p = (remote_path or "").strip().strip("/")
    for prefixe in _PREFIXES_DAV:
        if p == prefixe or p.startswith(prefixe + "/"):
            p = p[len(prefixe):].strip("/")
            if prefixe.endswith("files"):
                premier, _, reste = p.partition("/")
                if premier and urllib.parse.unquote(premier) == user:
                    p = reste
            break
    return p


def _render_session_unit(remote_path: str, mount_point: str,
                         unit_stem: str = "rclone-nc") -> str:
    """Render a per-mount systemd --user unit for a bf-nc:<remote_path> mount.

    `unit_stem` (the unit file name without .service) names the rc socket.
    """
    remote = "bf-nc:" + remote_path.strip("/")
    menage, drapeaux, runtime = _rc_lines(unit_stem)
    return (
        "[Unit]\n"
        "Description=Blue Fox OS - Nextcloud rclone mount ({mp})\n"
        "After=network-online.target\n"
        "Wants=network-online.target\n"
        "\n"
        "[Service]\n"
        "Type=notify\n"
        "ExecStartPre=/usr/bin/mkdir -p {mp}\n"
        "{menage}"
        "ExecStart=/usr/bin/rclone mount {remote} {mp} "
        "--vfs-cache-mode writes --vfs-cache-max-age 24h "
        "--dir-cache-time 5m --poll-interval 30s{drapeaux}\n"
        "ExecStop=/bin/fusermount3 -u {mp}\n"
        "Restart=on-failure\n"
        "RestartSec=10\n"
        "{runtime}"
        "\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    ).format(remote=remote, mp=mount_point, menage=menage,
             drapeaux=drapeaux, runtime=runtime)


def apply_session_mounts(
    tenant: dict,
    user: str,
    password: str,
    mounts: list[dict],
    home: Path | None = None,
    run_systemctl: bool = True,
) -> tuple[bool, str]:
    """Mount each bf-policy/v2 session mount as its own systemd --user unit.

    Each entry is {name, remote_path, mount_point}. All units share the single
    `bf-nc` rclone remote (written here from the Login-Flow-v2 credentials);
    each mounts bf-nc:<remote_path> at <mount_point> (relative paths resolved
    under $HOME). Unit names are rclone-nc-<slug>.service.

    `home` and `run_systemctl` are seams for tests.
    """
    if not user or not password:
        return False, "user/password manquant"
    if not mounts:
        return False, "aucun mount défini"
    nc_url = get_service_url(tenant, "nextcloud")
    if not nc_url:
        return False, "URL Nextcloud absente du tenant"

    home = home or Path.home()
    rclone_dir = home / ".config" / "rclone"
    systemd_user_dir = home / ".config" / "systemd" / "user"

    try:
        rclone_dir.mkdir(parents=True, exist_ok=True)
        systemd_user_dir.mkdir(parents=True, exist_ok=True)

        obscured = _obscure_password(password)
        write_private(rclone_dir / "rclone.conf",
                      _render_rclone_conf(nc_url, user, obscured))

        units: list[str] = []
        applied: list[str] = []
        seen: set[str] = set()
        for m in mounts:
            slug = _slugify(m.get("name") or m.get("mount_point") or "mount")
            # Disambiguate collisions so two mounts never overwrite one unit.
            base = slug
            i = 2
            while slug in seen:
                slug = f"{base}-{i}"
                i += 1
            seen.add(slug)

            remote_path = chemin_distant(m.get("remote_path") or "", user)
            mp = Path(m.get("mount_point") or (home / "Nextcloud" / slug)).expanduser()
            if not mp.is_absolute():
                mp = home / mp
            mp.mkdir(parents=True, exist_ok=True)

            unit_name = f"rclone-nc-{slug}.service"
            (systemd_user_dir / unit_name).write_text(
                _render_session_unit(remote_path, str(mp),
                                     unit_name.removesuffix(".service")))
            units.append(unit_name)
            applied.append(f"{slug}→{mp}")

        if run_systemctl:
            subprocess.run(
                ["systemctl", "--user", "daemon-reload"],
                check=False, timeout=10,
            )
            for unit_name in units:
                subprocess.run(
                    ["systemctl", "--user", "enable", "--now", unit_name],
                    check=False, timeout=15,
                )
        return True, f"{len(units)} montage(s) Nextcloud : " + ", ".join(applied)
    except Exception as e:
        LOG.exception("apply_session_mounts failed")
        return False, f"erreur rclone : {e}"
