#!/bin/bash
# Install into a running Pi OS system. A model runtime is optional and separate.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $EUID == 0 ]] || { echo 'Run sudo bash appliance/install.sh on the Pi.' >&2; exit 1; }
[[ -d /run/systemd/system ]] || { echo "Requires a running systemd host." >&2; exit 1; }
python3 -I -c 'import sys, sqlite3, venv; assert sys.version_info >= (3,9)'
# Do not replace a working install if the host has no ML-KEM support.
python3 -I -B -c 'import sys; sys.path.insert(0, "."); from system import pqcrypto as p; k=p.generate(); c,s=p.encapsulate(k); assert p.decapsulate(k,c)==s'
dest=/opt/ai-os
if [[ -L "$dest" || ( -e "$dest" && ! -f "$dest/system/__main__.py" ) ]]; then
    echo 'Existing directory is not an AI OS install. Stopping.' >&2
    exit 1
fi
# Stage a fresh copy. Never recursively copy a working tree into /opt.
command -v chromium >/dev/null || { echo "Install chromium first with apt." >&2; exit 1; }
stage=$(mktemp -d /opt/ai-os-install.XXXXXXXX)
trap 'rm -rf -- "$stage"' EXIT
python3 -I appliance/image.py --stage "$stage"
if systemctl is-active --quiet ai-os.service; then systemctl stop ai-os.service; fi
if systemctl is-active --quiet ai-os-venv.service; then systemctl stop ai-os-venv.service; fi
if [[ -d "$dest" ]]; then
    backup=$(mktemp -d /opt/ai-os-backup.XXXXXXXX)
    mv "$dest" "$backup/"
    echo "Previous program files saved in $backup."
fi
mv "$stage/opt/ai-os" "$dest"
install -m 0644 "$stage"/etc/systemd/system/*.service /etc/systemd/system/
while IFS= read -r -d '' file; do
    install -D -m "$(stat -c %a "$file")" "$file" "/${file#"$stage"/}"
done < <(find "$stage/usr" -type f -print0)
systemctl daemon-reload
systemctl enable --now ai-os.service
systemctl --no-pager status ai-os.service
