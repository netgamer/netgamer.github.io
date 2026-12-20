#!/usr/bin/env bash
# WZD Music 발매 원클릭 스위치 (switch_release.py 래퍼)
#   ./switch_release.sh status
#   ./switch_release.sh on --spotify "https://open.spotify.com/track/..." --audio-url "https://.../preview.mp3"
#   ./switch_release.sh off
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$DIR/switch_release.py" "$@"
