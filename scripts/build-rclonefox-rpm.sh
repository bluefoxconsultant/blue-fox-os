#!/usr/bin/env bash
# Build le RPM rclonefox a partir de la DERNIERE version publiee en amont.
#
# Usage : SLUG=<tenant> scripts/build-rclonefox-rpm.sh [OUT_DIR]
# Sortie : OUT_DIR/rclonefox-<version>-1.bf.fc<N>.x86_64.rpm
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
#   SLUG                locataire bati : la Fedora du rebond en est derivee,
#                       comme pour bluefox-welcome (voir build-welcome-rpm.sh).
#   BLUEFOX_RPM_GPG_NAME  signe le RPM sur l'hote a la fin (meme regle que le
#                       welcome : publish-image.sh l'exige, un build de dev non).
#
# Aucune valeur par defaut silencieuse : sans reseau pour lire la derniere
# version, le script REFUSE. Un repli sur « la derniere qu'on connaissait »
# serait precisement ce qui fait embarquer une vieille version sans le dire.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PKG_DIR="$REPO_ROOT/rclonefox"
SPEC="$PKG_DIR/rclonefox.spec"
TOPDIR="$PKG_DIR/build"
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

if [ "${BLUEFOX_RPM_IN_CONTAINER:-0}" = "1" ]; then
    # Rejoue dans le container : la version et les sources ont ete fixees par
    # l'hote, on ne relit RIEN en amont (sinon une version publiee entre les
    # deux lectures changerait le paquet en cours de route).
    [ -n "${RCLONEFOX_VERSION:-}" ] && [ -n "${RCLONEFOX_COMMIT:-}" ] \
        && [ -n "${RCLONEFOX_EPOCH:-}" ] \
        || die "container sans RCLONEFOX_VERSION/COMMIT/EPOCH fixes par l'hote"
    VERSION="$RCLONEFOX_VERSION"
    COMMIT="$RCLONEFOX_COMMIT"
    EPOCH="$RCLONEFOX_EPOCH"
else
    if [ -n "${RCLONEFOX_VERSION:-}" ]; then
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

    # --- 2. sources du tag ---------------------------------------------------
    # Clone du TAG, pas de l'archive de la page de version : le commit qu'on
    # lit ici est celui qu'on inscrit dans le paquet (VCS:) et dans l'image.
    rm -rf "$TOPDIR"
    mkdir -p "$TOPDIR"/{SOURCES,SPECS,src}
    git -c advice.detachedHead=false clone --quiet --depth 1 \
        --branch "v${VERSION}" "$AMONT_GIT" "$TOPDIR/src/${NAME}" \
        || die "tag v${VERSION} introuvable dans ${AMONT_GIT}"
    # (Le tag amont est annote : git previent « refs/tags/v… is not a commit! »
    # au clonage. Sans consequence, HEAD est bien le commit pointe par le tag.)
    COMMIT=$(git -C "$TOPDIR/src/${NAME}" rev-parse HEAD)
    # Date du commit amont comme date de construction : deux constructions de
    # la meme version donnent les memes horodatages dans le paquet.
    EPOCH=$(git -C "$TOPDIR/src/${NAME}" log -1 --format=%ct)
    git -C "$TOPDIR/src/${NAME}" archive --format=tar.gz \
        --prefix="${NAME}-${VERSION}/" -o "$TOPDIR/SOURCES/${NAME}-${VERSION}.tar.gz" HEAD
    log "sources : v${VERSION} = ${COMMIT}"
fi

sign_or_warn() {
    local rpms=("$OUT_DIR/${NAME}-${VERSION}"-*.x86_64.rpm)
    [ -f "${rpms[0]}" ] || die "aucun RPM ${NAME}-${VERSION} dans ${OUT_DIR}"
    if [ -n "${BLUEFOX_RPM_GPG_NAME:-}" ]; then
        "$REPO_ROOT/scripts/sign-welcome-rpm.sh" "${rpms[@]}"
    else
        echo "==> ⚠️  RPM NON SIGNE : BLUEFOX_RPM_GPG_NAME n'est pas definie." >&2
        echo "==>     Acceptable pour un build de dev. L'image refusera de l'installer." >&2
    fi
}

ecrire_provenance() {
    mkdir -p "$OUT_DIR"
    printf 'version=%s\ntag=v%s\ncommit=%s\n' "$VERSION" "$VERSION" "$COMMIT" \
        > "$OUT_DIR/$PROVENANCE_NOM"
}

# --- 3. rebond dans fedora:<N> ---------------------------------------------
# Meme raison que le welcome : les macros Qt 6 de Fedora (%_qt6_plugindir…) et
# les en-tetes KF6 n'existent pas sur la machine de build (Garuda). Et <N> doit
# etre celle de l'IMAGE : les greffons Dolphin se lient aux KF6 de la Fedora
# batie, et le python(abi) du paquet doit s'y resoudre.
native_rpm_stack() {
    command -v rpmbuild >/dev/null 2>&1 || return 1
    [ "$(rpm --eval '%{_qt6_plugindir}' 2>/dev/null)" != '%{_qt6_plugindir}' ]
}

if [ "${BLUEFOX_RPM_IN_CONTAINER:-0}" != "1" ] && ! native_rpm_stack; then
    [ "${BLUEFOX_RPM_NO_CONTAINER:-0}" = "1" ] \
        && die "macros Qt 6 de Fedora absentes et container interdit."
    command -v podman >/dev/null 2>&1 || die "ni macros Qt 6 de Fedora, ni podman."
    # La derivation de <N> vit dans build-welcome-rpm.sh (deux temoins de
    # l'image de base, refus s'ils divergent) : on l'interroge par sa couture
    # au lieu d'en tenir une deuxieme copie qui finirait par deriver.
    FEDORA_N=$(BLUEFOX_RPM_DIRE_SOCLE=complet "$REPO_ROOT/scripts/build-welcome-rpm.sh" \
        | sed -n 's/^fedora=//p')
    [ -n "$FEDORA_N" ] || die "Fedora de l'image illisible (voir build-welcome-rpm.sh)."
    log "rebond dans fedora:${FEDORA_N} via podman (version derivee de l'image de base)"
    # Dossiers de sortie crees cote hote, avant le container : ils restent a
    # l'usager de la machine de build quel que soit l'usager du container.
    mkdir -p "$OUT_DIR" "$TOPDIR/RPMS/x86_64"
    # La cle privee n'entre pas dans le container : aucune variable GPG ici,
    # la signature est faite sur l'hote juste apres.
    podman run --rm \
        -v "${REPO_ROOT}:/src:z" \
        -w /src \
        -e BLUEFOX_RPM_IN_CONTAINER=1 \
        -e RCLONEFOX_VERSION="$VERSION" \
        -e RCLONEFOX_COMMIT="$COMMIT" \
        -e RCLONEFOX_EPOCH="$EPOCH" \
        "fedora:${FEDORA_N}" \
        bash -c '
            set -euo pipefail
            dnf -y -q install rpm-build gcc-c++ python3-devel \
                qt6-qtbase-devel kf6-kio-devel kf6-kcoreaddons-devel
            exec scripts/build-rclonefox-rpm.sh "$@"
        ' _ "$@"
    ecrire_provenance
    sign_or_warn
    exit 0
fi

# --- 4. rpmbuild ------------------------------------------------------------
log "build ${NAME}-${VERSION}"
mkdir -p "$TOPDIR"/{BUILD,BUILDROOT,RPMS,SRPMS,SPECS}
cp "$SPEC" "$TOPDIR/SPECS/"
SOURCE_DATE_EPOCH="$EPOCH" rpmbuild -bb "$TOPDIR/SPECS/$(basename "$SPEC")" \
    --define "_topdir $TOPDIR" \
    --define "source_date_epoch_from_changelog 0" \
    --define "_sourcedir $TOPDIR/SOURCES" \
    --define "rclonefox_version $VERSION" \
    --define "rclonefox_commit $COMMIT"

mkdir -p "$OUT_DIR"
RPM_BUILT_DIR="$TOPDIR/RPMS/x86_64"
if [[ "$(realpath "$RPM_BUILT_DIR")" != "$(realpath "$OUT_DIR")" ]]; then
    cp "$RPM_BUILT_DIR/${NAME}-${VERSION}"-*.x86_64.rpm "$OUT_DIR/"
fi
log "RPM dans $OUT_DIR :"
ls -la "$OUT_DIR/${NAME}-${VERSION}"-*.x86_64.rpm

if [ "${BLUEFOX_RPM_IN_CONTAINER:-0}" = "1" ]; then
    log "signature deleguee a l'hote (la cle privee n'entre pas dans le container)"
else
    ecrire_provenance
    sign_or_warn
fi
