#!/usr/bin/env bash
# Build le RPM rclonefox a partir de la DERNIERE version publiee en amont.
#
# Usage : SLUG=<tenant> scripts/build-rclonefox-rpm.sh [OUT_DIR]
# Sortie : OUT_DIR/rclonefox-<version>-1.bf.fc<N>.x86_64.rpm   (signe si cle)
#          OUT_DIR/rclonefox.provenance   (version=, tag=, commit=)
#          (defaut OUT_DIR = rclonefox/build/RPMS/x86_64/)
#
# Choix d'Olivier (2026-12-21) : chaque construction de l'image embarque la
# derniere version de rclonefox, sans numero a tenir dans ce depot. Le prix de
# ce choix est que deux images du meme commit peuvent porter deux versions
# differentes ; d'ou le fichier de provenance, que publish-image.sh pose en
# etiquette sur l'image (io.github.bluefoxconsultant.rclonefox.version) et
# relit apres le push.
#
# Variables :
#   RCLONEFOX_VERSION   force une version (ex. 0.7.0) au lieu de la derniere :
#                       pour rejouer une construction passee. Le dit fort.
#   RCLONEFOX_VERSION_PRECEDENTE  version portee par l'image publiee (lue par
#                       publish-image.sh) : une « derniere version » PLUS
#                       ANCIENNE est refusee, sauf version forcee.
#   SLUG                locataire bati : la Fedora du rebond en est derivee,
#                       comme pour bluefox-welcome (voir build-welcome-rpm.sh).
#   BLUEFOX_RPM_GPG_NAME  signe le RPM sur l'hote a la fin (meme regle que le
#                       welcome : publish-image.sh l'exige, un build de dev non).
#
# 🔴 FRONTIERE DE CONFIANCE (relecture adverse du 2026-12-21). Le code amont
# n'est pas le notre et n'est pas epingle : son build.sh et son import tournent
# pendant rpmbuild. Ici, contrairement au welcome, le container ne voit donc
# PAS le depot : il recoit en lecture seule la tarball et le spec, et n'ecrit
# que dans un dossier de sortie vide. Monte en ecriture, il pouvait reecrire
# sign-welcome-rpm.sh ou publish-image.sh, que l'hote execute ensuite avec la
# cle GPG, COSIGN_PRIVATE_KEY et le jeton du registre. Et rien de ce qu'il rend
# n'est signe sans controle : un seul fichier, au nom attendu, sans scriptlet,
# sans setuid, aux seuls chemins prevus (verifier_paquet).
#
# Aucune valeur par defaut silencieuse : sans reseau pour lire la derniere
# version, le script REFUSE. Un repli sur « la derniere qu'on connaissait »
# serait precisement ce qui fait embarquer une vieille version sans le dire.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PKG_DIR="$REPO_ROOT/rclonefox"
SPEC="$PKG_DIR/rclonefox.spec"
# Dossier de travail (ignore par git) ; RCLONEFOX_BUILD_DIR sert aux essais, qui
# ne doivent pas toucher a une construction en cours dans le depot.
TOPDIR="${RCLONEFOX_BUILD_DIR:-$PKG_DIR/build}"
ENTREE="$TOPDIR/entree"
SORTIE="$TOPDIR/sortie"
OUT_DIR="${1:-$TOPDIR/RPMS/x86_64}"
NAME="rclonefox"
AMONT="bluefoxconsultant/rclonefox"
AMONT_GIT="https://github.com/${AMONT}.git"
PROVENANCE_NOM="rclonefox.provenance"

log() { echo "==> $*"; }
die() { echo "build-rclonefox-rpm: $*" >&2; exit 1; }

# Une version RPM ne porte ni tiret ni espace ; le tag amont est « v<version> ».
version_valide() { [[ "$1" =~ ^[0-9]+(\.[0-9]+)*$ ]]; }

# --- 1. quelle version ------------------------------------------------------
# « Derniere » = la derniere VERSION PUBLIEE (releases/latest), pas le dernier
# tag : GitHub en exclut les brouillons et les pre-versions, et un tag pousse
# sans sa page de version n'est pas encore livre.
derniere_version() {
    local brut=""
    if command -v curl >/dev/null 2>&1; then
        brut=$(curl -fsSL --retry 3 --max-time 30 \
            -H 'Accept: application/vnd.github+json' \
            "https://api.github.com/repos/${AMONT}/releases/latest" 2>/dev/null) || brut=""
    fi
    if [ -z "$brut" ] && command -v gh >/dev/null 2>&1; then
        # Repli authentifie : l'API anonyme plafonne a 60 appels par heure.
        brut=$(gh api "repos/${AMONT}/releases/latest" 2>/dev/null) || brut=""
    fi
    [ -n "$brut" ] || return 1
    printf '%s' "$brut" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("tag_name",""))'
}

FORCEE=0
if [ -n "${RCLONEFOX_VERSION:-}" ]; then
    FORCEE=1
    VERSION="${RCLONEFOX_VERSION#v}"
    echo "==> ⚠️  rclonefox FORCE en ${VERSION} par RCLONEFOX_VERSION :" >&2
    echo "==>     la derniere version publiee n'est PAS consultee." >&2
else
    TAG=$(derniere_version) || TAG=""
    [ -n "$TAG" ] || die "impossible de lire la derniere version publiee de ${AMONT}
(ni l'API GitHub anonyme ni \`gh api\` n'ont repondu). Refus plutot qu'une
version supposee. Rejouer, ou forcer explicitement RCLONEFOX_VERSION=<x.y.z>."
    VERSION="${TAG#v}"
    log "derniere version publiee de rclonefox : ${TAG}"
fi
version_valide "$VERSION" || die "version « ${VERSION} » inutilisable comme version RPM"

# Une « derniere version » remise a la main sur une version plus ancienne
# ferait reculer le parc sans un mot.
PRECEDENTE="${RCLONEFOX_VERSION_PRECEDENTE:-}"
if [ -n "$PRECEDENTE" ] && [ "$FORCEE" = 0 ] && version_valide "$PRECEDENTE" \
   && [ "$VERSION" != "$PRECEDENTE" ] \
   && [ "$(printf '%s\n%s\n' "$VERSION" "$PRECEDENTE" | sort -V | tail -1)" = "$PRECEDENTE" ]; then
    die "la derniere version publiee (${VERSION}) est PLUS ANCIENNE que celle de
l'image en ligne (${PRECEDENTE}). Refus d'un retour en arriere silencieux ;
le forcer explicitement avec RCLONEFOX_VERSION=${VERSION}."
fi

# --- 2. sources du TAG ------------------------------------------------------
# ⚠️ Pas `git clone --branch v<x>` : il prend une BRANCHE du meme nom avant le
# tag (relecture adverse, reproduit). On va chercher refs/tags/ explicitement,
# et on recoupe le commit avec ce que le serveur annonce pour ce tag.
rm -rf "$TOPDIR"
mkdir -p "$ENTREE" "$SORTIE" "$TOPDIR/src"
SRC="$TOPDIR/src/${NAME}"
git init --quiet "$SRC" || die "git init impossible dans ${SRC}"
git -C "$SRC" fetch --quiet --depth 1 "$AMONT_GIT" \
    "+refs/tags/v${VERSION}:refs/tags/v${VERSION}" \
    || die "tag v${VERSION} introuvable dans ${AMONT_GIT}"
COMMIT=$(git -C "$SRC" rev-parse --verify "refs/tags/v${VERSION}^{commit}") \
    || die "le tag v${VERSION} ne designe aucun commit"
ANNONCE=$(git -C "$SRC" ls-remote "$AMONT_GIT" "refs/tags/v${VERSION}" "refs/tags/v${VERSION}^{}" \
    | awk -v t="refs/tags/v${VERSION}" '$2 == t "^{}" {p=$1} $2 == t {l=$1} END {print (p ? p : l)}') \
    || die "git ls-remote ${AMONT_GIT} a echoue"
[ "$COMMIT" = "$ANNONCE" ] || die "commit du tag v${VERSION} incoherent :
  recu    : ${COMMIT}
  annonce : ${ANNONCE:-<rien>}"
# Date du commit amont comme date de construction : deux constructions de la
# meme version donnent les memes horodatages dans le paquet.
EPOCH=$(git -C "$SRC" log -1 --format=%ct "$COMMIT") || die "date du commit ${COMMIT} illisible"
git -C "$SRC" archive --format=tar.gz --prefix="${NAME}-${VERSION}/" \
    -o "$ENTREE/${NAME}-${VERSION}.tar.gz" "$COMMIT" || die "git archive ${COMMIT} a echoue"
cp "$SPEC" "$ENTREE/"
log "sources : v${VERSION} = ${COMMIT}"

# --- 3. rpmbuild dans fedora:<N>, sans le depot -----------------------------
# Toujours en container, meme sur un hote Fedora : le code amont ne tourne
# jamais la ou sont les cles. <N> est celle de l'IMAGE (les greffons Dolphin se
# lient a ses KF6, et le python(abi) du paquet doit s'y resoudre) ; sa
# derivation vit dans build-welcome-rpm.sh, interrogee par sa couture plutot
# que recopiee.
command -v podman >/dev/null 2>&1 || die "podman introuvable : le RPM ne se bati qu'en container."
FEDORA_N=$(BLUEFOX_RPM_DIRE_SOCLE=complet "$REPO_ROOT/scripts/build-welcome-rpm.sh" \
    | sed -n 's/^fedora=//p')
[[ "$FEDORA_N" =~ ^[0-9]+$ ]] || die "Fedora de l'image illisible (voir build-welcome-rpm.sh)."
log "rpmbuild dans fedora:${FEDORA_N} (depot NON monte ; entree en lecture seule)"
# La cle privee n'entre pas dans le container : aucune variable GPG, aucun
# trousseau monte, et la signature est faite sur l'hote, apres controle.
podman run --rm \
    -v "${ENTREE}:/entree:ro,z" \
    -v "${SORTIE}:/sortie:z" \
    -e VERSION="$VERSION" \
    -e COMMIT="$COMMIT" \
    -e SOURCE_DATE_EPOCH="$EPOCH" \
    "fedora:${FEDORA_N}" \
    bash -c '
        set -euo pipefail
        dnf -y -q install rpm-build gcc-c++ python3-devel \
            qt6-qtbase-devel kf6-kio-devel kf6-kcoreaddons-devel
        rpmbuild -bb /entree/rclonefox.spec \
            --define "_topdir /tmp/top" \
            --define "_sourcedir /entree" \
            --define "source_date_epoch_from_changelog 0" \
            --define "rclonefox_version $VERSION" \
            --define "rclonefox_commit $COMMIT"
        cp /tmp/top/RPMS/x86_64/*.rpm /sortie/
    '

# --- 4. controle de ce que le container a rendu ------------------------------
ATTENDU="${NAME}-${VERSION}-1.bf.fc${FEDORA_N}.x86_64.rpm"
mapfile -t RENDUS < <(find "$SORTIE" -mindepth 1 -printf '%f\n')
[ "${#RENDUS[@]}" = 1 ] && [ "${RENDUS[0]}" = "$ATTENDU" ] || die \
    "le container devait rendre ${ATTENDU} et rien d'autre ; il a rendu :
$(printf '  %s\n' "${RENDUS[@]}")"
RPM_RENDU="$SORTIE/$ATTENDU"
[ -f "$RPM_RENDU" ] && [ ! -L "$RPM_RENDU" ] || die "${ATTENDU} n'est pas un fichier ordinaire"

verifier_paquet() {  # <rpm> : en-tete, scriptlets, dependances, fichiers
    # Le fichier rendu est FORGE par l'amont s'il le veut : son build.sh tourne
    # en root dans le container et peut remplacer cp ou rpmbuild. Le spec en
    # lecture seule ne contraint donc rien ; ce controle est la seule barriere
    # avant la signature Blue Fox (relectures adverses 1 et 2, 2026-12-21).
    local rpm="$1" db
    # Base jetable : sur Arch, toute commande rpm meurt sans elle (« can't
    # create transaction lock »), et l'erreur avalee lirait une chaine vide.
    db="$(mktemp -d)"
    rpm --dbpath "$db" --initdb
    local tete
    tete=$(rpm --dbpath "$db" -qp --qf '%{NAME} %{VERSION} %{RELEASE} %{ARCH} %{VCS}' "$rpm")
    [ "$tete" = "${NAME} ${VERSION} 1.bf.fc${FEDORA_N} x86_64 git+https://github.com/${AMONT}#${COMMIT}" ] \
        || { rm -rf "$db"; die "en-tete inattendu : ${tete}"; }
    # Scriptlets (%pre, %post, %pretrans Lua…), declencheurs de paquet ET
    # declencheurs de fichiers (%filetriggerin, %transfiletriggerin) : tous
    # tourneraient en root a l'installation. ⚠️ --triggers ne liste PAS les
    # declencheurs de fichiers, il faut --filetriggers (relecture 2).
    local scripts
    scripts=$(rpm --dbpath "$db" -qp --scripts --triggers --filetriggers "$rpm")
    [ -z "$scripts" ] || { rm -rf "$db"; die "scriptlets inattendus :
${scripts}"; }
    # Dependances : un Obsoletes retirerait un paquet de l'image (firewalld…),
    # un Provides se ferait passer pour un autre (tailscale = 99), un Conflicts
    # casserait la construction.
    local deps
    deps=$(rpm --dbpath "$db" -qp --qf '[O %{OBSOLETES}\n][C %{CONFLICTS}\n][S %{SUPPLEMENTS}\n][E %{ENHANCES}\n][P %{PROVIDENAME}\n]' "$rpm")
    printf '%s\n' "$deps" > "$TOPDIR/dependances.txt"
    # Une ligne par fichier, champs separes par des tabulations : un nom piege
    # (tabulation, saut de ligne) casse le decoupage et fait REFUSER.
    rpm --dbpath "$db" -qp \
        --qf '[%{FILEMODES:octal}\t%{FILEUSERNAME}\t%{FILEGROUPNAME}\t%{FILECAPS}\t%{FILENAMES}\n]' \
        "$rpm" > "$TOPDIR/fichiers.txt"
    rm -rf "$db"
    python3 -I - "$TOPDIR/dependances.txt" <<'PY' || die "dependances inattendues dans l'en-tete"
import re, sys
FOURNIS = [r"rclonefox", r"rclonefox\(x86-64\)", r"config\(rclonefox\)",
           r"application\(\)", r"application\(io\.github\.bluefoxconsultant\.rclonefox\.desktop\)",
           r"metainfo\(\)", r"metainfo\(io\.github\.bluefoxconsultant\.rclonefox\.metainfo\.xml\)"]
mauvais = []
for ligne in open(sys.argv[1]).read().splitlines():
    if not ligne:
        continue
    genre, _, valeur = ligne.partition(" ")
    if genre != "P" or not any(re.fullmatch(f, valeur) for f in FOURNIS):
        mauvais.append(ligne)
for x in mauvais:
    print("  " + x, file=sys.stderr)
sys.exit(1 if mauvais else 0)
PY
    python3 -I - "$TOPDIR/fichiers.txt" <<'PY' || die "contenu du paquet hors des chemins prevus"
import re, sys
PERMIS = [
    r"/usr/bin/rclonefox", r"/usr/bin/rclonefox-overlay-probe",
    r"/usr/share/rclonefox(/.*)?",
    r"/usr/lib64/qt6/plugins/kf6/overlayicon/rclonefoxoverlay\.so",
    r"/usr/lib64/qt6/plugins/kf6/kfileitemaction/rclonefoxmenu\.so",
    r"/usr/share/icons/hicolor/scalable/apps/(io\.github\.bluefoxconsultant\.)?rclonefox\.svg",
    r"/usr/share/icons/hicolor/scalable/emblems/rclonefox-[a-z]+\.svg",
    r"/usr/share/applications/io\.github\.bluefoxconsultant\.rclonefox\.desktop",
    r"/usr/share/metainfo/io\.github\.bluefoxconsultant\.rclonefox\.metainfo\.xml",
    r"/usr/share/(doc|licenses)/rclonefox(/[^/]+)*",
    r"/usr/lib/\.build-id(/[0-9a-f]{2}(/[0-9a-f]+)?)?",
    r"/etc/skel/\.config/autostart/rclonefox\.desktop",
]
ORDINAIRE, DOSSIER, LIEN = 0o100000, 0o040000, 0o120000
lignes = open(sys.argv[1]).read().split("\n")[:-1]
# Sans aucune capacite, l'etiquette FILECAPS est ABSENTE et rpm rend « (none) »
# pour chaque fichier. « (none) » ne vaut « aucune » que s'il vaut pour tous :
# une etiquette presente doit etre vide partout.
sans_etiquette = all(l.split("\t")[3:4] == ["(none)"] for l in lignes)
mauvais = []
for ligne in lignes:
    champs = ligne.split("\t")
    if len(champs) != 5:
        mauvais.append(f"ligne illisible : {ligne!r}")
        continue
    mode, usager, groupe, caps, chemin = champs
    try:
        m = int(mode, 8)
    except ValueError:
        mauvais.append(f"mode illisible : {ligne!r}")
        continue
    genre = m & 0o170000
    if genre not in (ORDINAIRE, DOSSIER, LIEN):
        mauvais.append(f"type {oct(genre)} : {chemin}")      # peripherique, fifo, socket
    elif genre != LIEN and (m & 0o7000 or m & 0o022):
        mauvais.append(f"mode {mode} : {chemin}")            # setuid/gid, sticky, g+w, o+w
    elif (usager, groupe) != ("root", "root"):
        mauvais.append(f"proprietaire {usager}:{groupe} : {chemin}")
    elif caps and not (sans_etiquette and caps == "(none)"):
        mauvais.append(f"capacites {caps} : {chemin}")        # %caps(...) = setuid sans le bit
    elif ".." in chemin.split("/") or not any(re.fullmatch(p, chemin) for p in PERMIS):
        mauvais.append(f"chemin : {chemin}")
for x in mauvais:
    print("  " + x, file=sys.stderr)
sys.exit(1 if mauvais else 0)
PY
}
verifier_paquet "$RPM_RENDU"
log "paquet controle : un fichier, aucun scriptlet ni declencheur, dependances et fichiers bornes"

mkdir -p "$OUT_DIR"
rm -f "$OUT_DIR/${NAME}"-*.rpm "$OUT_DIR/$PROVENANCE_NOM"
cp "$RPM_RENDU" "$OUT_DIR/$ATTENDU"
printf 'version=%s\ntag=v%s\ncommit=%s\n' "$VERSION" "$VERSION" "$COMMIT" \
    > "$OUT_DIR/$PROVENANCE_NOM"

# --- 5. signature, de CE fichier seulement ----------------------------------
if [ -n "${BLUEFOX_RPM_GPG_NAME:-}" ]; then
    "$REPO_ROOT/scripts/sign-welcome-rpm.sh" "$OUT_DIR/$ATTENDU"
else
    echo "==> ⚠️  RPM NON SIGNE : BLUEFOX_RPM_GPG_NAME n'est pas definie." >&2
    echo "==>     Acceptable pour un build de dev. L'image refusera de l'installer." >&2
fi
log "RPM : $OUT_DIR/$ATTENDU"
