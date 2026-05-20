# Flathub Readiness Checklist

## Ready
- [x] App ID in reverse-DNS format
- [x] Description, summary, license, OARS rating, releases in metainfo
- [x] Desktop file
- [x] Icons: 128, 256, 512px PNG + scalable SVG
- [x] Open source (GPL-3.0)
- [x] Screenshots added

## Needs fixing
- [x] Add `X-GNOME-UsesNotifications=true` to desktop file (app sends notifications)
- [x] `--filesystem=home` in Flatpak manifest — justification: Gazan lets users choose arbitrary local directories as sync targets and mount points; restricting to a specific XDG folder would break the core use case of syncing to user-chosen paths. Include this in the Flathub submission PR description.
- [x] Add captions to screenshots in metainfo
- [x] Change `<requires><internet>always</internet></requires>` to `<recommends>`
- [x] Verify bundled provider logos (Google, Microsoft, Dropbox, etc.) comply with trademark guidelines — icons sourced from [dashboard-icons](https://github.com/homarr-labs/dashboard-icons) (Apache 2.0); used for nominative identification only, no brand modification. Add attribution to dashboard-icons in README or About page to satisfy Apache 2.0 requirements.
- [ ] Run `appstream-util validate` locally and get a clean pass before submitting
