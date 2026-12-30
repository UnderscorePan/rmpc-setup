#!/usr/bin/env bash
# Asks for your Last.fm login and turns on scrobbling for mpd (rmpc). Nothing you type for the password is shown.
#   login.sh       log in
#   login.sh off   stop scrobbling and forget the login
set -euo pipefail
conf="${XDG_CONFIG_HOME:-$HOME/.config}/mpdscribble/mpdscribble.conf"
if [ "${1:-}" = off ]; then systemctl --user disable --now mpdscribble.service; rm -f "$conf"; echo "Last.fm is off and the login is deleted."; exit; fi
read -rp "Last.fm username: " name
read -rsp "Last.fm password (hidden): " pass; echo
[ -n "$name" ] && [ -n "$pass" ] || { echo "Nothing entered, so nothing was changed."; exit 1; }
umask 077
hash=$(printf %s "$pass" | md5sum | cut -d' ' -f1); unset pass
cat > "$conf" <<C
host = 127.0.0.1
log = -
verbose = 2

[last.fm]
url = https://post.audioscrobbler.com/
username = $name
password = $hash
journal = $HOME/.local/state/mpdscribble/lastfm.journal
C
systemctl --user add-wants mpd.service mpdscribble.service 2>/dev/null; # starts together with mpd
systemctl --user restart mpdscribble.service
echo "Saved. Checking with Last.fm..."; sleep 5
journalctl --user -u mpdscribble.service --since "-8s" -o cat --no-pager | grep -iE 'handshake|error|fail|bad' || echo "No errors so far. Play a song to the end, then look at your Last.fm page."
