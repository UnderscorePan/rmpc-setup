# rmpc-setup

My [rmpc](https://github.com/mierak/rmpc) setup: a music player in the terminal, with the cover and the lyrics always in view.

![The queue, with the cover on the right and a sound wave above the progress bar](pictures/queue.png)

![The albums tab, with the cover still in view](pictures/albums.png)

![Browsing folders, with moving lyrics and an English line under each Japanese one](pictures/lyrics.png)

*The songs and lyrics in the last picture are made up.*

## What it does

- The cover and moving lyrics stay on the right in every tab, also while you browse folders.
- A sound wave stands on the progress bar. Volume, shuffle, repeat, single and consume are at the bottom right.
- Missing lyrics download by themselves when a song starts. It also finds Japanese songs whose title is written in English letters.
- The colours are your terminal's own. The main one is the terminal's green.
- The music services run only while you use rmpc. If you close it in the middle of a song, the music plays on, and everything turns off once it has been quiet for 5 minutes.

You can also turn on:

- **Media keys** and player controls in your desktop's bar.
- **Discord**: the song and its cover on your profile.
- **Last.fm**: keeps track of what you play.
- **English lines** under Japanese lyrics, made by Gemini with your own key.

## What you need

Made and used on CachyOS (Arch) with rmpc 0.12.0, mpd 0.25.3 and kitty. It needs systemd and PipeWire.

```bash
sudo pacman -S --needed rmpc mpd cava ffmpeg python ttf-meslo-nerd kitty
```

For the extras: `mpd-mpris` (media keys), `mpdscribble` (Last.fm), `libsecret` (Gemini key), and `mpd-discord-rpc` from the AUR (Discord).

## Install

```bash
git clone https://github.com/UnderscorePan/rmpc-setup.git
cd rmpc-setup
./install.sh
```

It asks for your music folder and which extras you want. Then it shows every file it will add or replace, and waits for your yes.

- It never uses sudo and does not install packages. If something is missing, it shows the command and stops.
- It keeps a copy of every file it replaces.
- Run it again to change your answers. Keep the folder, because undo is in it.

Then type `rmpc`. In the player, press `5` and `A` to add all your music, `1` to go to the queue, and Enter to play.

## Undo

```bash
./install.sh undo
```

This puts your old files back. Your music, downloaded lyrics and playlists stay. If you used the English lines and want them out, run `~/.config/rmpc/lyrics.py restore` first.

## Keys

| Key | What it does |
| --- | --- |
| `1` to `7` | Queue, folders, artists, album artists, albums, playlists, search |
| `Enter` | Play the highlighted song (in the queue) |
| `a` / `A` | Add this one / the whole list to the queue |
| `p` | Pause or play |
| `<` / `>` | Previous / next song |
| `b` / `f` | Skip back / forward |
| `,` / `.` | Volume down / up |
| `x` `z` `v` `c` | Shuffle, repeat, single, consume |
| `u` | Look for new songs |
| `?` | Every shortcut |
| `q` | Close |

All of them, with explanations, are in the [cheat sheet](cheatsheet.txt).

## Setting up the extras

**Last.fm:** say yes in the installer, then log in. Your password is saved as an MD5 hash, as mpdscribble needs it, in a file only you can read. `login.sh off` deletes it.

```bash
~/.config/mpdscribble/login.sh
```

**English lines:** make a key at [Google AI Studio](https://aistudio.google.com/apikey), then save it in your desktop's password store (KWallet or GNOME Keyring). It asks for the key without showing it.

```bash
secret-tool store --label="Gemini key for rmpc lyrics" service rmpc-lyrics
```

**Discord:** say yes in the installer and have the Discord app open. The Flatpak and Snap versions of Discord keep their connection in another place, so they probably won't work.

## What it sends to the internet

Every site also sees your IP address, as with any website. No song, picture or file is ever uploaded.

| Part | Sent to | What |
| --- | --- | --- |
| Lyrics, when a song has none | KuGou, LRCLIB, NetEase, LyricsPlus, one after another until one has them | Title and artist. LyricsPlus also gets the length |
| | VocaDB and MusicBrainz, for titles in English letters | Title (VocaDB), or the MusicBrainz ID in your file |
| English lines, only with a key | Google Gemini | Title, artist, the lyrics and your key |
| Discord, only if turned on | Discord | Title, artist, times and a link to a cover. People who can see your profile see this |
| | Cover Art Archive, Deezer, iTunes, VocaDB, MusicBrainz, until one has the cover | Title, artist, album, and the IDs in your file |
| Last.fm, only if turned on | Last.fm | Your login, and the songs you play |

KuGou, NetEase and LyricsPlus are not official services for this, so they may stop working one day.

## What it changes in your music folder

- Lyrics are saved as `.lrc` files next to the songs. Before English lines go in, the untouched file is copied to `~/.local/share/rmpc-lyrics-backup`.
- mpd only finds covers named exactly `cover.jpg`, `cover.png` or `cover.webp`. So `Cover.jpg` is renamed to `cover.jpg`, and `folder.jpg`, `front.png` and similar get a link with the right name. This only happens in folders with FLAC files. Undo does not reverse it.

## Good to know

- **New songs missing?** Press `u`. rmpc does not notice songs you added while it was closed.
- **No lyrics?** The song needs a title and an artist tag. Instrumentals are skipped on purpose.
- **Wrong lyrics?** Delete the `.lrc` file next to the song.
- **Lyrics for your whole library:** `~/.config/rmpc/lyrics.py all`. This one only does FLAC files. Songs you play can be any format.
- **Squares instead of icons?** The icons need MesloLGL Nerd Font. The installer sets this up for kitty only.
- **[Noctalia](https://github.com/noctalia-dev/noctalia)**: translated songs are also linked into `~/.local/share/media-lyrics` for its lyrics box. Without Noctalia this is off.

## Not tested

Installing, playing, closing and undo were tested on CachyOS with kitty. These were not:

- Other distros and other terminals. Pictures and icons may look different there.
- A new Last.fm login or a new Gemini key made through these steps. Both are in daily use on my own PC.
- Flatpak and Snap versions of rmpc, mpd or Discord.

## Credits

- [rmpc](https://github.com/mierak/rmpc) by mierak. The config and theme started from its defaults (BSD 3-Clause).
- [mpd](https://www.musicpd.org), [cava](https://github.com/karlstav/cava), [mpd-mpris](https://github.com/natsukagami/mpd-mpris), [mpdscribble](https://www.musicpd.org/clients/mpdscribble/) and [mpd-discord-rpc](https://github.com/JakeStanger/mpd-discord-rpc) do the rest of the work. They are not included here.
- Lyrics and covers, also the album covers in the pictures, belong to their owners.

My own parts are under the [MIT licence](LICENSE).
