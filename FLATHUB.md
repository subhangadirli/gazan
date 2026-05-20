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
- [ ] `--filesystem=home` in Flatpak manifest is broad — prepare justification for reviewers
- [ ] Add captions to screenshots in metainfo
- [ ] Change `<requires><internet>always</internet></requires>` to `<recommends>`
- [ ] Verify bundled provider logos (Google, Microsoft, Dropbox, etc.) comply with trademark guidelines
- [ ] Run `appstream-util validate` locally and get a clean pass before submitting
