#!/usr/bin/env bash
# files/scripts/install-rclonefox-rpm.sh — verifie la signature du RPM
# rclonefox, puis l'installe. Execute DANS l'image, par le module `script` des
# recipes, APRES install-welcome-rpm.sh.
#
# Le paquet est bati par scripts/build-rclonefox-rpm.sh (derniere version
# publiee en amont) et signe par la cle Blue Fox sur la machine de build, comme
# bluefox-welcome. `rpm-ostree install <chemin>` ne verifie rien sur un fichier
# local : la verification est faite ici, avant, et un paquet non signe ou signe
# par une autre cle fait echouer la construction.
set -euo pipefail

KEY_SRC="/usr/share/bluefox/keys/RPM-GPG-KEY-blue-fox-os"
KEY_DST="/etc/pki/rpm-gpg/RPM-GPG-KEY-blue-fox-os"
RPM="/usr/share/bluefox/rpm-staging/rclonefox.rpm"

log() { echo "[rclonefox-rpm] $*"; }
die() { echo "[rclonefox-rpm] ERREUR: $*" >&2; exit 1; }

[ -f "$RPM" ] || die "RPM absent : ${RPM}
scripts/publish-image.sh le construit et le stage a l'etape 2c ; un
\`bluebuild build\` lance a la main saute cette etape."
[ -f "$KEY_SRC" ] || die "cle publique de signature absente : ${KEY_SRC}"

# install-welcome-rpm.sh a deja importe la cle ; on ne s'y fie pas (l'ordre des
# snippets peut changer) et on la reimporte si elle manque seulement.
install -D -m 0644 "$KEY_SRC" "$KEY_DST"
if ! rpm -q gpg-pubkey --qf '%{SUMMARY}\n' | grep -qi 'blue fox'; then
    rpm --import "$KEY_DST"
fi

# Identifiant LU dans la base, jamais code en dur : rpm 6 nomme la cle d'apres
# l'empreinte complete, rpm 4/5 d'apres ses 8 derniers hex.
KEY_RPM_ID="$(rpm -q gpg-pubkey --qf '%{VERSION} %{SUMMARY}\n' \
    | grep -i 'blue fox' | awk '{print $1}' | head -1)"
[ -n "$KEY_RPM_ID" ] || die "la cle Blue Fox n'apparait pas dans la base rpm apres import"

# Deux controles, et il faut les deux : un paquet non signe ne fait PAS
# echouer `rpm -K`, il n'affiche simplement aucune ligne de signature. Et
# rpm 6 laisse les anciens tags de signature vides : la signature vit dans
# %{OPENPGP}.
SIG="$(rpm -qp --qf '%{OPENPGP}' "$RPM")"
case "$SIG" in
    ""|"(none)")
        die "le RPM rclonefox n'est pas signe.
Publier avec BLUEFOX_RPM_GPG_NAME definie (scripts/publish-image.sh l'exige)." ;;
esac

KOUT="$(rpm -Kv "$RPM" 2>&1)" || die "rpm -Kv a echoue :
${KOUT}"
echo "$KOUT" | grep -Eqi "signature.*${KEY_RPM_ID}.*: OK" || die \
    "signature non verifiable contre la cle Blue Fox :
${KOUT}
Un NOKEY signale un RPM signe par une AUTRE cle que celle commitee dans
files/usr/share/bluefox/keys/."

log "signature verifiee — $(echo "$KOUT" | grep -i 'signature' | grep -i ': OK' | sed 's/^ *//' | head -1)"
log "version : $(rpm -qp --qf '%{VERSION}-%{RELEASE} (%{VCS})' "$RPM")"

rpm-ostree install "$RPM"
# Notre paquet SEUL, jamais le dossier : il est partage avec les autres RPM
# stages (#25854).
rm -f "$RPM"
rmdir --ignore-fail-on-non-empty /usr/share/bluefox/rpm-staging
log "installe, paquet retire du staging"
