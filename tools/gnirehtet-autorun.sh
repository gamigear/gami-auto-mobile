#!/bin/bash
# Reverse tethering bằng gnirehtet CHỈ cho các máy trong danh sách (máy không có wifi/4G riêng).
#
# `gnirehtet autorun` bật client trên MỌI máy Android cắm vào, mà Android chỉ chạy 1 VPN một lúc:
# nó cướp VPN sing-box mà Gami dùng cho proxy (gami/proxy.py). Script này thay cho autorun:
# chạy relay, và chỉ bật client cho các serial trong GNIREHTET_SERIALS (cách nhau bởi dấu cách).
#
# Chạy bằng LaunchAgent com.gami.gnirehtet. Chép script ra chỗ cố định rồi trỏ LaunchAgent tới đó:
#   cp tools/gnirehtet-autorun.sh ~/Library/Application\ Support/gami/gnirehtet-autorun.sh
#   launchctl kickstart -k gui/$(id -u)/com.gami.gnirehtet
set -u
SERIALS="${GNIREHTET_SERIALS:?Đặt GNIREHTET_SERIALS=\"<serial1> <serial2>\" (xem adb devices)}"

gnirehtet relay &
RELAY=$!
trap 'kill "$RELAY" 2>/dev/null' EXIT INT TERM
echo "$(date '+%F %T') relay pid $RELAY, chỉ bật client cho: $SERIALS"

started=" "
while kill -0 "$RELAY" 2>/dev/null; do
    online=" $(adb devices 2>/dev/null | awk 'NR > 1 && $2 == "device" { printf "%s ", $1 }')"
    for s in $SERIALS; do
        case "$online" in
            *" $s "*)
                case "$started" in
                    *" $s "*) ;;
                    *) echo "$(date '+%F %T') bật client gnirehtet trên $s"
                       gnirehtet start "$s" && started="$started$s " ;;
                esac ;;
            *) started="${started/ $s / }" ;;     # rút cáp → lần cắm sau bật lại
        esac
    done
    sleep 3
done
