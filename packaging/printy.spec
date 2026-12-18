Name:           printy
Version:        1.1.0
Release:        10%{?dist}
Summary:        Flameshot-style screenshot tool for GNOME Wayland

License:        MIT
URL:            https://fedoraproject.org/
Source0:        %{name}-%{version}.tar.gz
BuildArch:      noarch

Requires:       python3 >= 3.10
Requires:       python3-gobject
Requires:       python3-cairo
Requires:       gtk4 >= 4.10
Requires:       libadwaita >= 1.5
Requires:       gdk-pixbuf2
Requires:       librsvg2
Requires:       wl-clipboard
Requires:       xdg-desktop-portal
Requires:       gstreamer1
Requires:       gstreamer1-plugins-base
Requires:       gstreamer1-plugins-good
Requires:       gstreamer1-plugins-bad-free
Requires:       pipewire-gstreamer
Requires:       pulseaudio-utils
Recommends:     gstreamer1-plugin-openh264

%description
Printy brings a Flameshot-style capture flow (select an area, then use a
floating toolbar) together with rich
Flameshot-style annotation tools (arrows, freehand drawing, highlighter,
shapes, text, solid blackout redaction, and numbered callouts) for Fedora Workstation.

%prep
%autosetup

%build
# Pure Python + GTK4/Libadwaita, no compilation step required.

%install
install -d %{buildroot}%{_datadir}/%{name}/printy
install -m 0644 printy/*.py %{buildroot}%{_datadir}/%{name}/printy/

install -d %{buildroot}%{_bindir}
cat << 'EOF' > %{buildroot}%{_bindir}/printy
#!/usr/bin/python3
import sys
sys.path.insert(0, "/usr/share/printy")
from printy.main import main
raise SystemExit(main())
EOF
chmod 0755 %{buildroot}%{_bindir}/printy

install -D -m 0644 data/io.github.printy.Printy.desktop \
    %{buildroot}%{_datadir}/applications/io.github.printy.Printy.desktop
install -D -m 0644 data/io.github.printy.Printy.svg \
    %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/printy.svg

%files
%license LICENSE
%doc README.md
%{_bindir}/printy
%{_datadir}/%{name}/
%{_datadir}/applications/io.github.printy.Printy.desktop
%{_datadir}/icons/hicolor/scalable/apps/printy.svg

%changelog
* Sun Dec 13 2026 Printy <printy@localhost> - 1.1.0-10
- Fix oversized color button: fixed-size, centred color dot in the toolbar
* Sun Dec 13 2026 Printy <printy@localhost> - 1.1.0-9
- Flameshot-style UI: select the area first, then a floating toolbar placed
  below/above/inside the selection and kept within the active monitor
* Thu Dec 10 2026 Printy <printy@localhost> - 1.1.0-8
- Use Wayland Gdk.Surface enter-monitor signal to automatically crop to the
  active (mouse) monitor on multi-monitor setups, plus a quick monitor switcher bar

* Wed Dec 09 2026 Printy <printy@localhost> - 1.1.0-7
- Fix inline text entry overwriting previous character on each keypress (GTK4 Entry delegate focus)

* Wed Dec 09 2026 Printy <printy@localhost> - 1.1.0-6
- Propagate active monitor geometry to recorder so choosing a different monitor
  (even with identical resolution) never crops the wrong screen, and preserve
  user selection across monitor crop

* Wed Dec 09 2026 Printy <printy@localhost> - 1.1.0-5
- Automatically crop multi-monitor screenshots to the active monitor (where the mouse is)

* Wed Dec 09 2026 Printy <printy@localhost> - 1.1.0-4
- Use fragmented MP4 (crash-safe), keep non-trivial partial files on error,
  and handle multi-monitor crop via ScreenCast stream position

* Wed Dec 09 2026 Printy <printy@localhost> - 1.1.0-3
- Add gstreamer1-plugins-bad-free dependency, cancel EOS timeout cleanly (30s),
  delete broken partial MP4 on error, warn when audio is unavailable, use monotonic timer

* Wed Dec 09 2026 Printy <printy@localhost> - 1.1.0-2
- Use icon theme name 'printy' in desktop entry, window icon, and hicolor fallback

* Wed Dec 09 2026 Printy <printy@localhost> - 1.1.0-1
- Add GNOME-style MP4 screen recording with PipeWire ScreenCast and system/mic audio

* Wed Dec 09 2026 Printy <printy@localhost> - 1.0.0-3
- Require libadwaita >= 1.5 for Adw.AlertDialog and fail-safe wl-copy timeout fallback

* Wed Dec 09 2026 Printy <printy@localhost> - 1.0.0-2
- Harden redaction (solid blackout), shortcut backup/restore, clipboard persistence,
  save error handling, uniform multi-monitor scaling, HiDPI icons, and accessibility

* Wed Dec 09 2026 Printy <printy@localhost> - 1.0.0-1
- Initial Fedora RPM release with GNOME Screenshot UI and annotation toolbar
