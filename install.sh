#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
BIN_DIR="${HOME}/.local/bin"
APP_DIR="${HOME}/.local/share/applications"
HICOLOR_DIR="${HOME}/.local/share/icons/hicolor"

mkdir -p "$BIN_DIR" "$APP_DIR" "${HICOLOR_DIR}/scalable/apps"

ln -sf "${SCRIPT_DIR}/run.sh" "${BIN_DIR}/arc7"
cp "${SCRIPT_DIR}/assets/arc7.svg" "${HICOLOR_DIR}/scalable/apps/arc7.svg"

for size in 32 48 64 128 256 512; do
    SRC_PNG="${SCRIPT_DIR}/assets/icons/hicolor/${size}x${size}/apps/arc7.png"
    if [[ -f "$SRC_PNG" ]]; then
        mkdir -p "${HICOLOR_DIR}/${size}x${size}/apps"
        cp "$SRC_PNG" "${HICOLOR_DIR}/${size}x${size}/apps/arc7.png"
    fi
done

sed "s|@EXEC_PATH@|${BIN_DIR}/arc7|g" "${SCRIPT_DIR}/assets/io.github.arc7.FileManager.desktop" > "${APP_DIR}/io.github.arc7.FileManager.desktop"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APP_DIR" || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -t "$HICOLOR_DIR" || true
fi

echo "Đã cài đặt Arc7 vào ~/.local/bin/arc7 và menu ứng dụng GNOME (kèm bộ icon 32–512px & SVG)."
echo "Bạn có thể chạy bằng lệnh: arc7 [đường_dẫn_tệp_nén]"
