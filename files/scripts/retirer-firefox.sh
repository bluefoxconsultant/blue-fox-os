#!/usr/bin/env bash
# files/scripts/retirer-firefox.sh — retire firefox de l'image S'IL Y EST.
# Execute DANS l'image, par le module `script` des trois recettes (#28637).
#
# 🔴 POURQUOI CE N'EST PLUS DANS LE `remove:` DU MODULE rpm-ostree.
# Entre le 2026-12-13 et le 2026-12-18, ghcr.io/ublue-os/kinoite-main:latest a
# cesse de livrer firefox et firefox-langpacks (Fedora 45 ; mesure par `rpm -q`
# dans les deux bases : firefox-162.0-1.fc45 dans 7ce7b75a, absent de 08cc3f3e).
# Or `rpm-ostree override remove` sort en erreur sur un paquet absent
# (« No installed package matches 'firefox' ») et emporte toute la
# construction : bf-surface n'a plus ete publiee, bf et factice auraient suivi
# au tir suivant. Le retrait devient donc conditionnel, et tient dans les deux
# cas : base qui livre firefox (on le retire) ou non (rien a faire).
#
# ⚠️ Le but reste le meme : Brave (Flatpak) seul navigateur. Le script finit
# donc par l'AFFIRMER : si firefox est encore la apres coup, la construction
# s'arrete, plutot que de publier une image a deux navigateurs.
set -euo pipefail

log() { echo "[retirer-firefox] $*"; }
die() { echo "[retirer-firefox] ERREUR: $*" >&2; exit 1; }

PRESENTS=()
for p in firefox firefox-langpacks; do
    if rpm -q "$p" >/dev/null 2>&1; then
        PRESENTS+=("$p")
    fi
done

if [ "${#PRESENTS[@]}" -eq 0 ]; then
    log "firefox absent de la base : rien a retirer"
else
    log "retrait : ${PRESENTS[*]}"
    rpm-ostree override remove "${PRESENTS[@]}"
fi

for p in firefox firefox-langpacks; do
    if rpm -q "$p" >/dev/null 2>&1; then
        die "$p toujours installe apres le retrait"
    fi
done
log "ok : ni firefox ni firefox-langpacks dans l'image"
