#!/usr/bin/env python3
"""Finds album cover links for Discord. mpd-discord-rpc talks to Discord through this program (see the file
mpd-discord-rpc.service.d/discord-covers.conf), which only replaces the picture; texts and settings stay mpd-discord-rpc's own.

Where it looks, until a picture fits:  links that worked before, Cover Art Archive (by the IDs in the file), Deezer,
iTunes, VocaDB, and MusicBrainz's search. A picture counts only when it looks like the one in the song's file. If no site has
that one, the picture filed under the album's own ID is used. Otherwise Discord keeps the music notes. Nothing is uploaded.
Look up every song now:  discord-covers.py all"""
import json, os, re, select, socket, struct, subprocess, sys, threading, time, unicodedata, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HOME = Path.home()
MUSIC = Path(os.environ.get("LYRICS_MUSIC", "@MUSIC@"))
LINKS = Path(os.environ.get("COVER_LINKS", HOME / ".local/share/discord-covers/links.json"))
MPD = os.environ.get("LYRICS_MPD", str(HOME / ".local/share/mpd/socket"))
RUN = Path(os.environ["XDG_RUNTIME_DIR"]) if "XDG_RUNTIME_DIR" in os.environ else Path("/tmp")
FITS = 0.85      # in the test the right pictures scored 0.94 or more, wrong ones 0.58 or less
SAVING = threading.Lock()
RETRY = (0, 10, 30, 60, 120)   # seconds between tries while a site is busy and the song still plays


class Busy(Exception):
    pass


def fetch(url, raw=False):
    request = urllib.request.Request(url, headers={"User-Agent": "discord-covers/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=8) as reply:
            body = reply.read()
        return body if raw else json.loads(body)
    except urllib.error.HTTPError as error:
        if error.code in (400, 404, 422):
            return None
        raise Busy(url.split("/")[2]) from error
    except (OSError, ValueError) as error:
        raise Busy(url.split("/")[2]) from error


def thumbnail(*source, data=None):
    out = subprocess.run(["ffmpeg", "-v", "error", *source, "-frames:v", "1", "-vf", "scale=16:16:flags=area", "-f", "rawvideo",
                          "-pix_fmt", "rgb24", "-"], input=data, capture_output=True, timeout=20).stdout
    return out if len(out) == 768 else None


def alike(a, b):
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    spread = (sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b)) ** 0.5
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / spread if spread else 0


def own_picture(audio):
    inside = thumbnail("-i", str(audio), "-map", "0:v:0")
    if inside or audio.parent == MUSIC:   # a cover lying among loose songs belongs to only one of them
        return inside
    return next((t for p in sorted(audio.parent.glob("cover.*")) if (t := thumbnail("-i", str(p)))), None)


def tags_of(audio):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags", "-of", "json", str(audio)],
                         capture_output=True, text=True).stdout
    return {k.lower(): v for k, v in json.loads(out or "{}").get("format", {}).get("tags", {}).items()}


plain = lambda text: re.sub(r"[\W_]", "", unicodedata.normalize("NFKC", text or "")).lower()
main_artist = lambda text: re.split(r"\s+[(\[]?(?:feat|ft|featuring)\b\.?", text or "", flags=re.I)[0].strip()
archive = lambda kind, id: f"https://coverartarchive.org/{kind}/{id}/front-250"
ask = lambda site, **query: fetch(site + "?" + urllib.parse.urlencode(query)) or {}


def by_id(t):
    for kind, tag in (("release", "musicbrainz_albumid"), ("release-group", "musicbrainz_releasegroupid")):
        if t.get(tag):
            yield archive(kind, t[tag]), True


def deezer(t):
    if t.get("isrc"):
        song = fetch("https://api.deezer.com/track/isrc:" + t["isrc"].replace("-", "")) or {}
        if song.get("album"):
            yield song["album"]["cover_big"], same(t, song["artist"]["name"], song["album"]["title"])
    for song in ask("https://api.deezer.com/search", q=f"{t['title']} {main_artist(t['artist'])}", limit=5).get("data", []):
        yield song["album"]["cover_big"], same(t, song["artist"]["name"], song["album"]["title"])


def itunes(t):
    term = f"{t.get('album') or t['title']} {main_artist(t.get('album_artist') or t['artist'])}"
    for album in ask("https://itunes.apple.com/search", term=term, entity="album", limit=4, country="jp").get("results", []):
        yield album["artworkUrl100"].replace("100x100", "512x512"), same(t, album["artistName"], album["collectionName"])


def vocadb(t):
    for album in ask("https://vocadb.net/api/albums", query=t.get("album") or t["title"], maxResults=5, fields="MainPicture",
                     nameMatchMode="Auto").get("items", []):
        if (album.get("mainPicture") or {}).get("urlOriginal"):
            yield album["mainPicture"]["urlOriginal"], False


def musicbrainz(t):
    if t.get("album") and not t.get("musicbrainz_albumid"):
        found = ask("https://musicbrainz.org/ws/2/release-group/", limit=3, fmt="json",
                    query='artist:"%s" AND release:"%s"' % (main_artist(t.get("album_artist") or t["artist"]), t["album"].replace('"', "")))
        for group in found.get("release-groups", []):
            yield archive("release-group", group["id"]), False


def same(t, artist, album):
    """For songs without a picture of their own: the album and artist must have the same names."""
    mine, theirs = plain(main_artist(t.get("album_artist") or t["artist"])), plain(artist)
    return bool(mine and plain(t.get("album")) == plain(album) and (mine in theirs or theirs in mine))


SITES = {"Cover Art Archive": by_id, "Deezer": deezer, "iTunes": itunes, "VocaDB": vocadb, "MusicBrainz": musicbrainz}


def find(audio, sites=SITES):
    """Returns (link or None, where from, sites that were busy)."""
    t, busy, spare, seen = tags_of(audio), [], None, set()
    if not (t.get("title") and t.get("artist")):
        return None, "the file has no title or artist", busy
    mine = own_picture(audio)
    for name, look in sites.items():
        try:
            for link, named in look(t):
                if not link or link in seen:
                    continue
                seen.add(link)
                picture = fetch(link, raw=True)
                theirs = picture and thumbnail("-i", "-", data=picture)
                if not theirs:
                    continue
                if mine and alike(mine, theirs) >= FITS:
                    return link, name, busy
                if named and (not mine or look is by_id):
                    if not mine:
                        return link, name, busy
                    spare = spare or (link, name + ", another edition")
        except Busy:
            busy.append(name)
        except (KeyError, TypeError, IndexError, subprocess.TimeoutExpired):
            pass   # an answer in an unexpected form counts as "not found"
    return (*(spare or (None, "no site has it")), busy)


def key_of(audio):
    """One album, one link; a file without an album counts for itself."""
    t = tags_of(audio)
    return f"{t.get('album_artist') or t.get('artist')} / {t['album']}" if t.get("album") else str(audio.relative_to(MUSIC))


def load():
    try:
        return json.loads(LINKS.read_text())
    except (OSError, ValueError):
        return {}


def lookup(audio):
    """Returns (link or None, where from, whether to try again)."""
    key, links = key_of(audio), load()
    if key in links:
        return links[key], "saved", False
    link, source, busy = find(audio)
    if link and not (busy and "another edition" in source):   # a busy site may still have the right edition
        with SAVING:
            LINKS.parent.mkdir(parents=True, exist_ok=True)
            fresh = LINKS.with_suffix(".new")
            fresh.write_text(json.dumps({**load(), key: link}, ensure_ascii=False, indent=1))
            fresh.replace(LINKS)
    return link, source, bool(busy)


def playing():
    with socket.socket(socket.AF_UNIX) as mpd:
        mpd.settimeout(5)
        mpd.connect(MPD)
        talk = mpd.makefile("rw", encoding="utf-8", newline="\n")
        talk.readline()
        talk.write("currentsong\n")
        talk.flush()
        return next((line[6:-1] for line in iter(talk.readline, "OK\n") if line.startswith("file: ")), None)


class Relay:
    """Passes everything between mpd-discord-rpc and Discord on, and puts the picture into each status."""

    def __init__(self, program):
        self.program, self.lock = program, threading.Lock()
        self.discord = socket.socket(socket.AF_UNIX)
        self.discord.connect(str(next(p for n in range(10) if (p := RUN / f"discord-ipc-{n}").exists())))
        self.song = self.link = self.last = None

    def read(self, side):
        head = self.take(side, 8)
        kind, size = struct.unpack("<II", head)
        return kind, self.take(side, size)

    @staticmethod
    def take(side, size):
        data = b""
        while len(data) < size:
            part = side.recv(size - len(data))
            if not part:
                raise EOFError
            data += part
        return data

    def to_discord(self, kind, body):
        with self.lock:
            self.discord.sendall(struct.pack("<II", kind, len(body)) + body)

    def status(self, body):
        """Remembers the status, looks for its picture if the song is new, and returns it with the picture if known."""
        message = json.loads(body)
        activity = (message.get("args") or {}).get("activity")
        if message.get("cmd") != "SET_ACTIVITY" or not activity:
            self.last = None
            return body
        try:
            song = playing()
        except OSError:
            song = None
        if song and song != self.song:
            self.song, self.link = song, load().get(key_of(MUSIC / song))
            if not self.link:
                threading.Thread(target=self.search, args=(song,), daemon=True).start()
        self.last = message
        return self.with_picture(message)

    def with_picture(self, message):
        if self.link:
            message["args"]["activity"].setdefault("assets", {})["large_image"] = self.link
        return json.dumps(message).encode()

    def search(self, song):
        for wait in RETRY:
            time.sleep(wait)
            if self.song != song:
                return
            link, _, again = lookup(MUSIC / song)
            if link and self.song == song:
                self.link = link
                if self.last:
                    self.to_discord(1, self.with_picture(self.last))
            if not again:
                return

    def run(self):
        try:
            while True:
                for side in select.select([self.program, self.discord], [], [])[0]:
                    kind, body = self.read(side)
                    if side is self.program:
                        self.to_discord(kind, self.status(body) if kind == 1 else body)
                    else:
                        self.program.sendall(struct.pack("<II", kind, len(body)) + body)
        except (EOFError, OSError):
            pass
        finally:
            self.song = None   # ends a search that is still waiting
            self.program.close()
            self.discord.close()


def serve():
    home = RUN / "discord-covers"
    home.mkdir(exist_ok=True)
    door = home / "discord-ipc-0"
    door.unlink(missing_ok=True)
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(door))
        server.listen(2)
        while True:
            program, _ = server.accept()
            try:
                threading.Thread(target=Relay(program).run, daemon=True).start()
            except (OSError, StopIteration):   # Discord is closed; mpd-discord-rpc tries again by itself
                program.close()


def every_song():
    songs = sorted(a for a in MUSIC.rglob("*.flac") if not a.name.startswith("."))
    albums = {}
    for audio in songs:
        albums.setdefault(key_of(audio), []).append(audio)

    def album(audios):
        for wait in (0, 5, 15):
            time.sleep(wait)
            link, source, again = lookup(audios[0])
            if not again:
                break
        return audios, link, source, again

    with ThreadPoolExecutor(4) as pool:
        for audios, link, source, again in pool.map(album, albums.values()):
            for audio in audios:
                print(f"{'yes' if link else 'busy' if again else 'no':5}{source:36}{audio.relative_to(MUSIC)}", flush=True)


if __name__ == "__main__":
    every_song() if sys.argv[1:] == ["all"] else serve()
