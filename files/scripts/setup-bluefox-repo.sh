#!/usr/bin/env bash
# files/scripts/setup-bluefox-repo.sh — inscrit le depot de paquets Blue Fox
# (rclonefox, panelicious, jellyfox, bluefox-sos) comme depot DE CONFIANCE de
# l'image, puis installe les paquets nommes en arguments.
#
#     setup-bluefox-repo.sh rclonefox panelicious
#
# Execute DANS l'image, par le module `script` des recipes, APRES le module
# `files` (le demarrage automatique de rclonefox est pose dans /etc/skel ici,
# donc apres la copie de files/etc).
#
# Remplace la chaine maison du 2026-12 (scripts/build-rclonefox-rpm.sh +
# install-rclonefox-rpm.sh) : rclonefox venait de l'amont, rebati et signe par
# la cle Blue Fox OS. Le depot de paquets publie deja rclonefox, signe par sa
# propre cle, et il etait en avance (0.10.0 contre 0.8.0 dans l'image).
#
# Le depot reste inscrit sur les postes : `rpm-ostree install jellyfox` y marche
# sans rien importer. Les paquets INSTALLES ICI, eux, ne se mettent a jour qu'a
# la republication de l'image (bfos-maj-images.timer, hebdomadaire).
set -euo pipefail

KEY_SRC="$(dirname "$0")/keys/bluefox-paquets.asc"
# BFOS_RACINE : racine jetable des essais (scripts/tests/test_depot_bluefox.py),
# vide dans l'image. KEY_DST est le chemin DANS l'image, ecrit tel quel dans le
# .repo ; seuls les fichiers poses le prennent sous la racine.
RACINE="${BFOS_RACINE:-}"
KEY_DST="/etc/pki/rpm-gpg/RPM-GPG-KEY-bluefox-paquets"
REPO_FILE="${RACINE}/etc/yum.repos.d/bluefox.repo"
DEPOT_URL="https://nextcloud.bluefox.quebec/public.php/dav/files/pTRfqq6YeNSMfNB"
SKEL_AUTOSTART="${RACINE}/etc/skel/.config/autostart/rclonefox.desktop"
# Seuls noms que le depot peut servir (includepkgs) : sans cette borne, il
# pourrait livrer n'importe quel paquet (sudo, python3-pyqt6...) en version plus
# haute, et rpm l'accepterait des qu'une cle du trousseau le signe. Un paquet
# neuf publie dans le depot s'ajoute ICI avant de pouvoir etre installe.
PAQUETS_DU_DEPOT="rclonefox panelicious jellyfox bluefox-sos"

# Ancre de confiance epinglee. L'empreinte est celle que publie le LISEZMOI du
# depot (« Blue Fox - paquets Linux ») ; recoupee le 2026-12-31 contre la copie
# servie par le depot et la copie de la machine de publication (memes octets),
# et contre la signature de repodata/repomd.xml de fedora45 (bonne).
# KEY_SHA256 est ce qui est VERIFIE a coup sur (coreutils) ; l'empreinte l'est
# quand gpg peut tourner. Une rotation change les deux ensemble.
KEY_FPR="546C47E96057A946068211C8FA8DE51B53A837AD"
KEY_SHA256="d0dfb2147fbf5ad81f26811cede60f710985357fd9d1644b7782717f8e742044"
KEY_FPR_LOWER="$(printf '%s' "$KEY_FPR" | tr 'A-Z' 'a-z')"
KEY_ID_LEGACY="${KEY_FPR_LOWER: -8}"
KEY_ID16="${KEY_FPR_LOWER: -16}"

log() { echo "[bluefox-repo] $*"; }
die() { echo "[bluefox-repo] ERREUR: $*" >&2; exit 1; }

[ "$#" -gt 0 ] || die "aucun paquet nomme : l'appel de la recipe doit les lister"
for P in "$@"; do
    case "$P" in
        *[!a-z0-9._+-]*|"") die "nom de paquet refuse : « ${P} »" ;;
    esac
    case " ${PAQUETS_DU_DEPOT} " in
        *" ${P} "*) ;;
        *) die "${P} n'est pas un paquet du depot Blue Fox (${PAQUETS_DU_DEPOT})" ;;
    esac
done

# --- 1. cle : presence + digest + empreinte -------------------------------
[ -f "$KEY_SRC" ] || die "cle absente : ${KEY_SRC}"
ACTUAL_SHA="$(sha256sum "$KEY_SRC" | cut -d' ' -f1)"
[ "$ACTUAL_SHA" = "$KEY_SHA256" ] || die \
    "digest de la cle inattendu.
  attendu : ${KEY_SHA256}
  obtenu  : ${ACTUAL_SHA}
Une rotation de la cle du depot se recoupe (LISEZMOI du depot, machine de
publication) AVANT de changer KEY_SHA256 et KEY_FPR ici."

# gpg meurt dans un container bootc sans GNUPGHOME jetable (/root -> var/roothome,
# /var vide a la construction). Jamais de 2>/dev/null : la panne doit se lire.
if command -v gpg >/dev/null 2>&1; then
    GPG_HOME="$(mktemp -d)"
    GPG_ERR="$(mktemp)"
    if GPG_FPR="$(GNUPGHOME="$GPG_HOME" gpg --show-keys --with-colons "$KEY_SRC" \
            2>"$GPG_ERR" | awk -F: '/^fpr:/ {print $10; exit}')" \
       && [ -n "$GPG_FPR" ]; then
        [ "$GPG_FPR" = "$KEY_FPR" ] || die \
            "empreinte de la cle inattendue (attendu ${KEY_FPR}, obtenu ${GPG_FPR})"
        log "empreinte verifiee : ${KEY_FPR}"
    else
        log "⚠️ gpg n'a pas pu lire la cle ; verification limitee au digest sha256 :"
        sed 's/^/    gpg: /' "$GPG_ERR" >&2
    fi
    rm -rf "$GPG_HOME" "$GPG_ERR"
else
    log "gpg absent ; verification limitee au digest sha256"
fi

# --- 2. import ------------------------------------------------------------
install -D -m 0644 "$KEY_SRC" "${RACINE}${KEY_DST}"
rpm --import "${RACINE}${KEY_DST}"
# rpm 6 nomme la cle d'apres l'empreinte COMPLETE, rpm 4/5 d'apres ses 8
# derniers hex : on accepte les deux.
rpm -q gpg-pubkey --qf '%{VERSION}\n' | grep -qiE "^(${KEY_FPR_LOWER}|${KEY_ID_LEGACY})\$" \
    || die "la cle ${KEY_FPR_LOWER} n'apparait pas dans le trousseau rpm apres import.
Trousseau actuel :
$(rpm -q gpg-pubkey --qf '  %{VERSION}\n' || true)"
log "cle importee dans le trousseau rpm"

# --- 3. depot durci -------------------------------------------------------
# $releasever reste LITTERAL dans le fichier : dnf/rpm-ostree le resout, au
# build comme sur le poste. Le depot porte fedora44 et fedora45.
install -d "$(dirname "$REPO_FILE")"
cat > "$REPO_FILE" <<EOF
# Ecrit par files/scripts/setup-bluefox-repo.sh (Blue Fox OS).
# Depot de paquets Blue Fox : rclonefox, panelicious, jellyfox, bluefox-sos.
[bluefox]
name=Blue Fox - paquets Linux
baseurl=${DEPOT_URL}/rpm/fedora\$releasever/
enabled=1
type=rpm-md
# Paquets ET metadonnees verifies contre la cle epinglee (pas de fetch de cle).
gpgcheck=1
repo_gpgcheck=1
gpgkey=file://${KEY_DST}
includepkgs=${PAQUETS_DU_DEPOT}
# skip_if_unavailable=1, pour dnf5 et pour l'ISO (rpm-ostree l'ignore) :
# - dnf5 sans reponse humaine (bluefox-refresh-md.service, chaque jour) refuse
#   d'importer la cle des metadonnees ; avec 0, TOUTE la commande echouait
#   (code 1, mesure dans fedora:45). Avec 1, seul ce depot est saute.
# - bootc-image-builder (osbuild) lit /etc/yum.repos.d de l'image mais cherche
#   la gpgkey file:// dans SON conteneur : avec 0, l'ISO ne se batissait plus
#   (RepoError, mesure, relecture adverse 2). Ne PAS repasser a 0.
# - rpm-ostree ne s'en sert pas : depot injoignable ou cle refusee = echec
#   franc, a la construction comme sur un poste qui a superpose un paquet du
#   depot (ses mises a jour attendent alors le retour du depot).
skip_if_unavailable=1
EOF
log "ecrit ${REPO_FILE}"

# --- 4. joignabilite ------------------------------------------------------
# rpm-ostree echouerait aussi, mais sans nommer la cause. Un 404 ici = l'arbre
# fedora<N> de cette Fedora n'est pas encore publie dans le depot.
RELEASEVER="$(rpm -E %fedora)"
REPOMD="${DEPOT_URL}/rpm/fedora${RELEASEVER}/repodata/repomd.xml"
if ! CURL_ERR="$(curl -fsS -o /dev/null --retry 5 --retry-all-errors --max-time 60 "$REPOMD" 2>&1)"; then
    die "depot de paquets Blue Fox injoignable pour Fedora ${RELEASEVER} : ${REPOMD}
${CURL_ERR}
Un 404 dit que le depot ne publie pas encore pour Fedora ${RELEASEVER}."
fi
log "depot joignable pour Fedora ${RELEASEVER}"

# --- 5. installation ------------------------------------------------------
rpm-ostree install "$@"
for P in "$@"; do
    rpm -q "$P" >/dev/null || die "${P} absent apres rpm-ostree install"
    # Le paquet installe doit etre signe par NOTRE cle, et par elle seule.
    # gpgcheck=1 ne le garantit pas : mesure sous rpm-ostree (relecture
    # adverse 2), un paquet signe par N'IMPORTE QUELLE cle du trousseau est
    # accepte, quelle que soit la ligne gpgkey= de son depot. Ce controle est
    # donc la seule liaison paquet -> cle du depot, a la construction.
    # %{OPENPGP:pgpsig} rend une ligne par signature, avec la cle qui a servi
    # a la verifier (« RSA/SHA512, <date>, Key ID fa8de51b53a837ad », rpm 6.1,
    # mesure le 2026-12-31). Aucune ligne, ou une seule ligne qui ne finit pas
    # par NOTRE Key ID (autre cle, format inconnu) = refus.
    SIGS="$(rpm -q --qf '[%{OPENPGP:pgpsig}\n]' "$P")" || die "signature de ${P} illisible"
    [ -n "$SIGS" ] || die "${P} n'est pas signe par la cle du depot Blue Fox (aucune signature)"
    if printf '%s\n' "$SIGS" | grep -qvE "Key ID ${KEY_ID16}\$"; then
        die "${P} n'est pas signe par la cle du depot Blue Fox (${KEY_FPR}) :
${SIGS}"
    fi
    log "installe, signe par la cle du depot : $(rpm -q --qf '%{NAME} %{VERSION}-%{RELEASE}' "$P")"
done

# --- 6. demarrage automatique de rclonefox --------------------------------
# rclonefox lit son reglage « demarrer a la connexion » dans
# ~/.config/autostart/rclonefox.desktop : une entree /etc/xdg/autostart le
# lancerait sans que la case soit cochee. Le paquet maison posait ce fichier
# dans /etc/skel ; celui du depot ne le fait pas, et
# bluefox-rclonefox-migrer le copie depuis /etc/skel sur les postes deja
# installes. Contenu identique a celui que l'appli ecrit quand on coche la case.
case " $* " in
    *" rclonefox "*)
        install -d "$(dirname "$SKEL_AUTOSTART")"
        cat > "$SKEL_AUTOSTART" <<'DEMARRAGE'
[Desktop Entry]
Type=Application
Name=rclonefox
Comment=Upload queue monitor for rclone mounts
Exec=rclonefox --tray
Icon=io.github.bluefoxconsultant.rclonefox
X-KDE-autostart-phase=2
DEMARRAGE
        log "demarrage automatique de rclonefox pose dans ${SKEL_AUTOSTART}"
        ;;
esac
