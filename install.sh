#!/usr/bin/env bash
# Sets up rmpc the way the README shows. Never uses sudo, never installs packages, never deletes a file.
#   ./install.sh        install, or change your answers later
#   ./install.sh undo   put back everything it replaced
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
store=$HOME/.local/share/rmpc-setup   # "original" = your files from before, "manifest" = what was put in place
manifest=$store/manifest
now=$(date +%Y%m%d-%H%M%S)
units=.config/systemd/user
kitty=$HOME/.config/kitty/kitty.conf
kitty_note="# Added by rmpc-setup, for the rmpc icons"
kitty_line="symbol_map U+F0000-U+F1AF0 MesloLGL Nerd Font Propo"

stop() { printf '%s\n' "$@" >&2; exit 1; }
yes_to() { local reply; read -rp "$1 [y/N] " reply || stop "" "Stopped. Nothing was changed."; [[ $reply =~ ^[Yy] ]]; }
exists() { [ -e "$1" ] || [ -L "$1" ]; }
managed() { [ -f "$manifest" ] && grep -qxF -- "$1" "$manifest"; }
unit_file() { local d; for d in /etc /usr/local/lib /usr/lib /lib; do [ ! -f "$d/systemd/user/$1" ] || { echo "$d/systemd/user/$1"; return; }; done; return 1; }
has_unit() { unit_file "$1" >/dev/null; }

# Every path given to these is relative to the home folder.
keep_copy() { mkdir -p "$store/$1/$(dirname "$2")"; cp -a --remove-destination "$HOME/$2" "$store/$1/$2"; }
claim() {   # remember what was at this path before the first install
  managed "$1" && return
  if exists "$HOME/$1"; then keep_copy original "$1"; fi
  echo "$1" >> "$manifest"
}
put() {   # put <file in the repo> <path> <mode>
  local new=$store/new
  MUSIC=$music RMPC=$rmpc python3 -I -c '
import os, sys
text = open(sys.argv[1], encoding="utf-8").read()
open(sys.argv[2], "w", encoding="utf-8").write(text.replace("@MUSIC@", os.environ["MUSIC"]).replace("@RMPC@", os.environ["RMPC"]))' "$here/files/$1" "$new"
  chmod "$3" "$new"
  if managed "$2" && exists "$HOME/$2" && ! cmp -s "$new" "$HOME/$2"; then keep_copy "replaced-$now" "$2"; fi   # your changes since the last install
  claim "$2"
  mkdir -p "$HOME/$(dirname "$2")"
  mv -fT "$new" "$HOME/$2"
}
start_with_mpd() {
  local link=$units/mpd.service.wants/$1
  claim "$link"; mkdir -p "$HOME/$units/mpd.service.wants"; ln -sfn "$(unit_file "$1")" "$HOME/$link"
}
release() {   # the opposite of claim
  managed "$1" || return 0
  if exists "$HOME/$1"; then mkdir -p "$store/removed-$now/$(dirname "$1")"; mv -fT "$HOME/$1" "$store/removed-$now/$1"; fi
  if exists "$store/original/$1"; then
    mkdir -p "$HOME/$(dirname "$1")"; mv -fT "$store/original/$1" "$HOME/$1"; echo "  put back  ~/$1"
  else
    (cd "$HOME" && rmdir -p --ignore-fail-on-non-empty "$(dirname "$1")" 2>/dev/null) || true; echo "  removed   ~/$1"
  fi
  grep -vxF -- "$1" "$manifest" > "$manifest.new" || true
  mv -f "$manifest.new" "$manifest"
}

mpris_paths=("$units/mpd.service.wants/mpd-mpris.service" "$units/mpd-mpris.service.d/socket.conf")
discord_paths=("$units/mpd.service.wants/mpd-discord-rpc.service" "$units/mpd-discord-rpc.service.d/discord-covers.conf"
               "$units/discord-covers.service" .local/share/discord-covers/discord-covers.py .config/discord-rpc/config.toml)
lastfm_login=.config/mpdscribble/mpdscribble.conf
lastfm_paths=("$units/mpd.service.wants/mpdscribble.service" "$lastfm_login" .config/mpdscribble/login.sh)
release_all() { local path; for path in "$@"; do release "$path"; done; }

[ "$(id -u)" -ne 0 ] || stop "Run this as yourself, not with sudo."

if [ "${1:-}" = undo ]; then
  [ -f "$manifest" ] || stop "Nothing to undo: rmpc-setup is not installed."
  systemctl --user stop mpd-discord-rpc discord-covers mpdscribble mpd-mpris mpd 2>/dev/null || true
  mapfile -t paths < "$manifest"
  release_all "${paths[@]}"
  mkdir -p "$store/removed-$now"
  mv -f "$manifest" "$store/removed-$now/manifest"
  if [ -f "$kitty" ] && grep -qxF "$kitty_note" "$kitty"; then
    python3 -I - "$kitty" "$kitty_note"$'\n'"$kitty_line"$'\n' <<'P'
import sys
path, ours = sys.argv[1:]
text = open(path, encoding="utf-8").read()
open(path, "w", encoding="utf-8").write(text.replace(ours, ""))
P
    echo "  took the icon line out of ~/.config/kitty/kitty.conf"
  fi
  systemctl --user daemon-reload 2>/dev/null || true
  echo "Done. Your music, lyrics, playlists and song list were not touched."
  echo "What was removed is in $store. You can delete that folder."
  if exists "$store/removed-$now/$lastfm_login"; then echo "Your Last.fm login is in there too, so do delete it."; fi
  exit
fi
[ $# -eq 0 ] || stop "Use: ./install.sh   or   ./install.sh undo"

# ---- Questions
echo "This sets up rmpc with lyrics, album art and a sound wave. Nothing changes until you say yes at the end."
echo
default=
if [ -d "$HOME/Music" ]; then default=$HOME/Music; fi
read -rp "Where is your music?${default:+ [$default]} " music || stop "" "Stopped. Nothing was changed."
music=${music:-$default}
music=${music/#\~/$HOME}
[ "$music" = / ] || music=${music%/}
case $music in /*) ;; *) stop "Please give the full path, starting with / or ~. Nothing was changed." ;; esac
case $music in *[\"\\@]*) stop "The path has a character that does not work here (\" \\ or @). Nothing was changed." ;; esac
[ -d "$music" ] || stop "There is no folder at '$music'. Nothing was changed."
mpris=no discord=no lastfm=no
if yes_to "Media keys and player controls in your desktop's bar?"; then mpris=yes; fi
if yes_to "Show the song and its cover on your Discord profile?"; then discord=yes; fi
if yes_to "Send what you play to Last.fm?"; then lastfm=yes; fi

# ---- What is missing
command -v systemctl >/dev/null || stop "This setup needs systemd."
rmpc=
while IFS= read -r found; do
  if ! [ "$found" -ef "$HOME/.local/bin/rmpc" ]; then rmpc=$found; break; fi
done < <(type -ap rmpc || true)
if [ -z "$rmpc" ] && [ -f "$HOME/.local/bin/rmpc" ] && ! managed .local/bin/rmpc; then
  stop "Your rmpc is in ~/.local/bin, where this setup puts its start script. Move it to another folder in your PATH first."
fi
case $rmpc in *[[:space:]]*) stop "The path of rmpc has a space in it, which does not work here: $rmpc" ;; esac
needed=() aur=()
[ -n "$rmpc" ] || needed+=(rmpc)
has_unit mpd.service || needed+=(mpd)
command -v cava >/dev/null || needed+=(cava)
command -v ffprobe >/dev/null || needed+=(ffmpeg)
command -v python3 >/dev/null || needed+=(python)
fc-list : family 2>/dev/null | grep "MesloLGL Nerd Font Propo" >/dev/null || needed+=(ttf-meslo-nerd)
if [ $mpris = yes ]; then has_unit mpd-mpris.service || needed+=(mpd-mpris); fi
if [ $lastfm = yes ]; then has_unit mpdscribble.service || needed+=(mpdscribble); fi
if [ $discord = yes ]; then has_unit mpd-discord-rpc.service || aur+=(mpd-discord-rpc); fi
if [ $((${#needed[@]} + ${#aur[@]})) -gt 0 ]; then
  echo; echo "These are missing. Install them, then run this again. On Arch or CachyOS:"
  if [ ${#needed[@]} -gt 0 ]; then echo "  sudo pacman -S --needed ${needed[*]}"; fi
  if [ ${#aur[@]} -gt 0 ]; then echo "  paru -S ${aur[*]}      (from the AUR)"; fi
  echo "Nothing was changed."
  exit 1
fi

# ---- The plan
files=("rmpc/config.ron .config/rmpc/config.ron 644" "rmpc/themes/side-card.ron .config/rmpc/themes/side-card.ron 644"
       "rmpc/lyrics.py .config/rmpc/lyrics.py 755" "bin/rmpc .local/bin/rmpc 755" "mpd/mpd.conf .config/mpd/mpd.conf 644")
if [ $mpris = yes ]; then files+=("systemd/mpd-mpris.conf ${mpris_paths[1]} 644"); fi
if [ $discord = yes ]; then
  files+=("discord/config.toml .config/discord-rpc/config.toml 644" "discord/discord-covers.py .local/share/discord-covers/discord-covers.py 755"
          "systemd/discord-covers.service $units/discord-covers.service 644" "systemd/mpd-discord-rpc.conf ${discord_paths[1]} 644")
fi
if [ $lastfm = yes ]; then files+=("lastfm/login.sh .config/mpdscribble/login.sh 700"); fi

echo; echo "Music folder:  $music"; echo "Files:"
for row in "${files[@]}"; do
  read -r _ path _ <<< "$row"
  if exists "$HOME/$path"; then echo "  replace  ~/$path  (a copy is kept)"; else echo "  new      ~/$path"; fi
done
add_kitty=no
if command -v kitty >/dev/null && ! { [ -f "$kitty" ] && grep -qxF "$kitty_line" "$kitty"; }; then
  add_kitty=yes; echo "  2 lines added to ~/.config/kitty/kitty.conf, for the icons"
fi
echo
echo "When a song without lyrics plays, its title and artist go to lyrics sites, and the lyrics are saved next to the song."
echo "Album pictures get the name mpd looks for: Cover.jpg is renamed to cover.jpg, folder.jpg gets a link called cover.jpg."
echo
yes_to "Go ahead?" || stop "Nothing was changed."

# ---- Do it
mkdir -p "$store" "$HOME/.local/share/mpd/playlists"
for row in "${files[@]}"; do read -r from path mode <<< "$row"; put "$from" "$path" "$mode"; done
if [ $mpris = yes ]; then start_with_mpd mpd-mpris.service; else release_all "${mpris_paths[@]}"; fi
if [ $discord = yes ]; then start_with_mpd mpd-discord-rpc.service; else release_all "${discord_paths[@]}"; fi
if [ $lastfm = yes ]; then
  mkdir -p "$HOME/.local/state/mpdscribble"
  if [ -f "$HOME/$lastfm_login" ]; then start_with_mpd mpdscribble.service   # already logged in
  else claim "$lastfm_login"; claim "${lastfm_paths[0]}"; fi   # login.sh makes these two
else release_all "${lastfm_paths[@]}"; fi
if [ $add_kitty = yes ]; then
  mkdir -p "$(dirname "$kitty")"
  if [ -s "$kitty" ] && [ -n "$(tail -c1 "$kitty")" ]; then echo >> "$kitty"; fi
  printf '%s\n%s\n' "$kitty_note" "$kitty_line" >> "$kitty"
fi
# lyrics.py also links translated songs for Noctalia's lyrics box. Without Noctalia that is switched off.
box_off=.local/share/media-lyrics/off
if ! command -v noctalia >/dev/null && ! exists "$HOME/$box_off"; then
  claim "$box_off"; mkdir -p "$HOME/$(dirname "$box_off")"; touch "$HOME/$box_off"
fi
systemctl --user daemon-reload 2>/dev/null || true

echo; echo "Done. Close rmpc and kitty if they are open, then type:  rmpc"
if ! [ "$(type -P rmpc)" -ef "$HOME/.local/bin/rmpc" ]; then
  echo; echo "One more step: ~/.local/bin has to come first in your PATH, or plain rmpc starts without the music services."
  echo "  fish:         fish_add_path ~/.local/bin"
  echo "  bash or zsh:  add this line to ~/.bashrc or ~/.zshrc:  export PATH=\"\$HOME/.local/bin:\$PATH\""
fi
if [ $lastfm = yes ] && ! [ -f "$HOME/$lastfm_login" ]; then echo; echo "Log in to Last.fm with:  ~/.config/mpdscribble/login.sh"; fi
echo; echo "Want English lines under Japanese lyrics? The README says how to add a Gemini key."
if systemctl is-active --quiet mpd.service || systemctl is-active --quiet mpd.socket; then
  echo; echo "Watch out: mpd also runs for the whole system and will be in the way. Turn it off:  sudo systemctl disable --now mpd.service mpd.socket"
fi
if systemctl --user is-enabled --quiet mpd.socket 2>/dev/null; then
  echo; echo "Watch out: mpd.socket is on and will be in the way. Turn it off:  systemctl --user disable --now mpd.socket"
fi
