# rclonefox pour Blue Fox OS : l'appli de barre systeme qui montre et pilote
# les files d'envoi des montages rclone (https://github.com/bluefoxconsultant/rclonefox).
#
# ⚠️ La version n'est PAS dans ce fichier. scripts/build-rclonefox-rpm.sh lit la
# derniere version publiee a chaque construction de l'image et la passe par
# --define rclonefox_version / rclonefox_commit. Un rpmbuild lance sans elles
# echoue des le parsing (les deux lignes d'erreur ci-dessous) : un numero par
# defaut serait exactement ce qui reste vert et faux.
#
# Paquet x86_64 et non noarch : il porte les deux greffons C++ de Dolphin
# (emblemes d'etat et menu contextuel), batis ici contre les KF6 de la Fedora
# de l'image.

%{!?rclonefox_version:%{error:rclonefox_version non defini : passer par scripts/build-rclonefox-rpm.sh}}
%{!?rclonefox_commit:%{error:rclonefox_commit non defini : passer par scripts/build-rclonefox-rpm.sh}}

%global appid io.github.bluefoxconsultant.rclonefox
# Les greffons sont compiles par le build.sh amont dans un dossier temporaire
# qu'il efface : find-debuginfo n'aurait aucune source a rattacher.
%global debug_package %{nil}

Name:           rclonefox
Version:        %{rclonefox_version}
Release:        1.bf%{?dist}
Summary:        Tray app for rclone mounts: upload queue, free up space, keep on device

License:        GPL-3.0-or-later
URL:            https://github.com/bluefoxconsultant/rclonefox
VCS:            git+https://github.com/bluefoxconsultant/rclonefox#%{rclonefox_commit}
Source0:        %{name}-%{version}.tar.gz

ExclusiveArch:  x86_64

BuildRequires:  gcc-c++
BuildRequires:  python3-devel
BuildRequires:  qt6-qtbase-devel
BuildRequires:  kf6-kio-devel
BuildRequires:  kf6-kcoreaddons-devel

Requires:       python3 >= 3.11
Requires:       python3-pyqt6
Requires:       qt6-qtsvg
Requires:       rclone >= 1.68
Requires:       fuse3
Requires:       openssl
Recommends:     libnotify

%description
rclonefox shows and steers what rclone mounts are uploading: a queue you can
see, pause and reorder, free up local space, keep files on this device, and
status emblems plus a right-click menu in Dolphin.

Built for Blue Fox OS from upstream commit %{rclonefox_commit}.

%prep
%autosetup -n %{name}-%{version}

%build
# Rien a compiler cote Python ; les greffons Dolphin sont batis a l'install,
# par le script amont, comme le fait le PKGBUILD.

%install
install -d %{buildroot}%{_datadir}/rclonefox %{buildroot}%{_bindir}
cp -r rclonefox %{buildroot}%{_datadir}/rclonefox/rclonefox
cp -r dolphin-plugin %{buildroot}%{_datadir}/rclonefox/dolphin-plugin
find %{buildroot}%{_datadir}/rclonefox -name __pycache__ -type d -prune -exec rm -rf {} +

install -Dm644 rclonefox/assets/rclonefox.svg %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/%{appid}.svg
install -m644 rclonefox/assets/rclonefox.svg %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/rclonefox.svg
install -Dm644 data/%{appid}.desktop %{buildroot}%{_datadir}/applications/%{appid}.desktop
install -Dm644 data/%{appid}.metainfo.xml %{buildroot}%{_metainfodir}/%{appid}.metainfo.xml

# Meme lanceur que le PKGBUILD amont. -P : le dossier courant n'entre pas dans
# sys.path (un rclonefox lance depuis un dossier qui contiendrait un json.py ne
# l'importerait pas).
cat > %{buildroot}%{_bindir}/rclonefox <<'LANCEUR'
#!/bin/sh
PYTHONPATH="/usr/share/rclonefox${PYTHONPATH:+:$PYTHONPATH}" exec python3 -P -m rclonefox "$@"
LANCEUR
chmod 755 %{buildroot}%{_bindir}/rclonefox

# Greffons Dolphin. build.sh cherche `moc6` dans le PATH, puis /usr/lib/qt6/moc
# (chemin Arch) : Fedora range moc dans %%{_qt6_libexecdir}, d'ou le lien.
# Il appelle aussi `g++` avec ses seuls drapeaux (-O2 -fPIC) : le relais
# ci-dessous y ajoute ceux de durcissement de Fedora, ces greffons etant charges
# dans Dolphin.
mkdir -p .bin
ln -sf %{_qt6_libexecdir}/moc .bin/moc6
cat > .bin/g++ <<'RELAIS'
#!/bin/sh
exec /usr/bin/g++ %{build_cxxflags} %{build_ldflags} "$@"
RELAIS
chmod 755 .bin/g++
PATH="$PWD/.bin:$PATH" SYSTEM=1 \
    PLUGINS=%{buildroot}%{_qt6_plugindir} \
    DATA=%{buildroot}%{_datadir} \
    BINDIR=%{buildroot}%{_bindir} \
    QT_INC=%{_qt6_headerdir} \
    KF_INC=%{_includedir}/KF6 \
    QT_MKSPEC=%{_qt6_archdatadir}/mkspecs/linux-g++ \
    sh dolphin-plugin/build.sh

# Demarrage dans la barre systeme a l'ouverture de session, par defaut sur
# Blue Fox OS. Depose dans /etc/skel et NON dans /etc/xdg/autostart : rclonefox
# lit son reglage « demarrer a la connexion » dans ~/.config/autostart/rclonefox.desktop
# (ctl.AUTOSTART). Une entree systeme le ferait demarrer sans que la case soit
# cochee, et la decocher ne l'arreterait pas. Contenu identique a celui que
# l'appli ecrit elle-meme quand on coche la case.
install -d %{buildroot}%{_sysconfdir}/skel/.config/autostart
cat > %{buildroot}%{_sysconfdir}/skel/.config/autostart/rclonefox.desktop <<'DEMARRAGE'
[Desktop Entry]
Type=Application
Name=rclonefox
Comment=Upload queue monitor for rclone mounts
Exec=rclonefox --tray
Icon=io.github.bluefoxconsultant.rclonefox
X-KDE-autostart-phase=2
DEMARRAGE

%py_byte_compile %{python3} %{buildroot}%{_datadir}/rclonefox/rclonefox

%check
# Le paquet doit porter la version qu'il annonce : un tag dont le code dirait
# autre chose est refuse ici plutot que publie sous un faux numero.
PYTHONPATH=%{buildroot}%{_datadir}/rclonefox %{python3} -c \
    'import rclonefox, sys; v = rclonefox.__version__; sys.exit(0 if v == "%{version}" else "version du code : " + v)'
test -f %{buildroot}%{_qt6_plugindir}/kf6/overlayicon/rclonefoxoverlay.so
test -f %{buildroot}%{_qt6_plugindir}/kf6/kfileitemaction/rclonefoxmenu.so

%files
%license LICENSE
%doc README.md CHANGELOG.md
%{_bindir}/rclonefox
%{_bindir}/rclonefox-overlay-probe
%{_datadir}/rclonefox/
%{_qt6_plugindir}/kf6/overlayicon/rclonefoxoverlay.so
%{_qt6_plugindir}/kf6/kfileitemaction/rclonefoxmenu.so
%{_datadir}/icons/hicolor/scalable/apps/%{appid}.svg
%{_datadir}/icons/hicolor/scalable/apps/rclonefox.svg
%{_datadir}/icons/hicolor/scalable/emblems/rclonefox-*.svg
%{_datadir}/applications/%{appid}.desktop
%{_metainfodir}/%{appid}.metainfo.xml
%config(noreplace) %{_sysconfdir}/skel/.config/autostart/rclonefox.desktop
