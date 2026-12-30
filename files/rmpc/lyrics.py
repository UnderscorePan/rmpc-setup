#!/usr/bin/env python3
"""rmpc runs this when a song starts (on_song_change in config.ron).
1. No lyrics yet: looks on KuGou, LRCLIB, NetEase and LyricsPlus, in this order, and saves timed lyrics next to the song.
   For titles in English letters it first asks VocaDB and MusicBrainz for the original (Japanese) name. If a site is busy
   the next one is asked, and all of them again after 15 s, 45 s and 2 min. Instrumentals and karaoke tracks get none.
2. Japanese lyrics: Gemini adds an English line under each line, once per song. If Gemini cannot be
   reached, it tries again after 15 s, 45 s and 2 min while the song still plays, then at the next play.
3. Translated songs are linked into ~/.local/share/media-lyrics, where Noctalia's lyrics box looks first.
   The box shows the last line of each pair, which is the English one. A file named "off" in there stops this.
4. Album covers: MPD only finds pictures named exactly cover.jpg, cover.png or cover.webp. Cover.jpg is renamed; for
   folder.jpg, front.png and the like, a link with the right name is put next to it.
The untouched lyrics are kept in ~/.local/share/rmpc-lyrics-backup.
Do every song now:            lyrics.py all
Put back the untouched ones:  lyrics.py restore
Fix the cover names now:      lyrics.py covers
Save the Gemini key:          secret-tool store --label="Gemini key for rmpc lyrics" service rmpc-lyrics
Forget the Gemini key:        secret-tool clear service rmpc-lyrics
"""
import base64, difflib, fcntl, json, os, re, shutil, subprocess, sys, threading, time, unicodedata
import urllib.error, urllib.parse, urllib.request
from pathlib import Path

HOME = Path.home()
MUSIC = Path(os.environ.get("LYRICS_MUSIC", "@MUSIC@"))
BACKUP = Path(os.environ.get("LYRICS_BACKUP", HOME / ".local/share/rmpc-lyrics-backup"))
BOX = Path(os.environ.get("LYRICS_BOX", HOME / ".local/share/media-lyrics"))
MARK = "[re:English lines by "
GEMINI = MARK + "Gemini]"
MODELS = ["gemini-flash-latest", "gemini-flash-lite-latest"]   # tried in this order; the names follow Google's newest
GEMINI_URL = os.environ.get("GEMINI_URL", "https://generativelanguage.googleapis.com/v1beta/models")
JAPANESE = re.compile(r"[\u3040-\u30ff]")          # kana, so Chinese songs are left alone
CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")
CREDIT = re.compile(r"\s*[\u4e00-\u9fff]{1,6}\s*[:\uff1a]|\s*纯音乐|.*此歌曲为没有填词|\s*(lyrics|composed|produced|arranged|written)( by)?\s*[:\uff1a]", re.I)   # "lyrics by" lines and the note on instrumentals
REFUSED = {400: "the key or request was refused", 401: "the key was refused", 403: "the key was refused"}
try_again = False   # set when a site or Gemini failed in a way that may pass
STAMP = re.compile(r"\[\d+:\d+(?:[.:]\d+)?\]")


def tell(*args):
    pid = os.environ.get("PID")
    subprocess.run(["@RMPC@", "remote", *(["--pid", pid] if pid else []), *args], capture_output=True)


def fetch(url, **headers):
    request = urllib.request.Request(url, headers={"User-Agent": "rmpc-lyrics-script", **headers})
    try:
        with urllib.request.urlopen(request, timeout=8) as reply:
            return json.load(reply)
    except urllib.error.HTTPError as error:
        if error.code in (400, 404, 422):
            return None
        raise


def titles(audio, title):
    """The title in the file name when that one is Japanese and the tag is not."""
    name = re.split(r" [-\u2014] ", re.sub(r"^[\d\-. ]+", "", audio.stem))[-1].strip()
    return [name] if CJK.search(name) and not CJK.search(title) else [title]


def song_length(audio):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(audio)],
                         capture_output=True, text=True).stdout
    return float(out)


# Looking for lyrics. The order and the rules were chosen by trying them all on a mostly Japanese library (December 2026).
plain = lambda text: re.sub(r"[\W_]", "", unicodedata.normalize("NFKC", text or "")).lower()
main_artist = lambda text: re.split(r"\s+[(\[]?(?:feat|ft|featuring)\b\.?|\s*[(\uff08]", text or "", flags=re.I)[0].strip()
bare = lambda title: re.sub(r"\s*[(\[\uff08\u3010].*?[)\]\uff09\u3011]|\s+(feat|ft)\b.*", "", title or "", flags=re.I).strip() or title
alike = lambda a, b: difflib.SequenceMatcher(None, plain(bare(a)), plain(bare(b))).ratio()
VOICELESS = re.compile(r"instrumental|\binst\b|karaoke|off.?vocal|\u30ab\u30e9\u30aa\u30b1|\u4f34\u594f", re.I)
VERSION = re.compile(VOICELESS.pattern + r"|remix|\bmix\b|cover|\blive\b|symphonic|acoustic|orchestra|piano|orgel|\u30aa\u30eb\u30b4\u30fc\u30eb|\u7ffb\u81ea|\u30a2\u30ec\u30f3\u30b8", re.I)
BROWSER = {"User-Agent": "Mozilla/5.0"}


def get(site, headers={}, **query):
    return fetch(site + "?" + urllib.parse.urlencode(query), **headers) or {}


def stamped(lines):
    return "\n".join(f"[{int(at // 60):02}:{at % 60:05.2f}]{words}" for at, words in lines)


# Each site gives (title, artist, seconds, a function that returns the timed lyrics).
def kugou(title, artist, length):
    def text(song):
        found = get("https://lyrics.kugou.com/search", ver=1, man="yes", client="pc", hash=song["hash"]).get("candidates")
        if found:
            file = get("https://lyrics.kugou.com/download", ver=1, client="pc", charset="utf8", fmt="lrc", id=found[0]["id"],
                       accesskey=found[0]["accesskey"])
            return base64.b64decode(file.get("content") or "").decode("utf-8-sig", "replace")
    songs = get("https://mobileservice.kugou.com/api/v3/search/song", BROWSER, version=9108, plat=0, pagesize=8, showtype=0,
                keyword=f"{bare(title)} {main_artist(artist)}")
    for song in (songs.get("data") or {}).get("info") or []:
        yield song["songname"], song["singername"], song["duration"], lambda song=song: text(song)


def lrclib(title, artist, length):
    for query in ({"track_name": title, "artist_name": main_artist(artist)}, {"q": f"{bare(title)} {main_artist(artist)}"}):
        for song in get("https://lrclib.net/api/search", **query):
            yield song["trackName"], song["artistName"], song["duration"], lambda song=song: song["syncedLyrics"]


def netease(title, artist, length):
    site, headers = "https://music.163.com/api", {"Referer": "https://music.163.com/", **BROWSER}
    songs = get(site + "/search/get", headers, s=f"{bare(title)} {main_artist(artist)}", type=1, limit=10)
    for song in (songs.get("result") or {}).get("songs") or []:
        yield (song["name"], ", ".join(a["name"] for a in song["artists"]), song["duration"] / 1000,
               lambda song=song: (get(site + "/song/lyric", headers, id=song["id"], lv=1).get("lrc") or {}).get("lyric"))


def lyricsplus(title, artist, length):
    song = get("https://lyricsplus.binimum.org/v2/lyrics/get", title=title, artist=artist, duration=round(length))
    if song.get("lyrics"):
        yield (song["metadata"].get("title") or title, artist, length,
               lambda: stamped((row["time"] / 1000, row["text"]) for row in song["lyrics"] if row.get("time") is not None))


SITES = {"KuGou": kugou, "LRCLIB": lrclib, "NetEase": netease, "LyricsPlus": lyricsplus}


def musicbrainz_names(title, artist, recording):
    """The names the song was released under, from the MusicBrainz ID in the file."""
    if recording:
        song = get(f"https://musicbrainz.org/ws/2/recording/{recording}", fmt="json", inc="artist-credits")
        if song:
            return [song["title"]], [a["artist"]["name"] for a in song["artist-credit"]]


def vocadb_names(title, artist, recording):
    """The same from VocaDB, which knows Vocaloid songs by all their names."""
    producer = plain(re.sub(r"[-\s]P$", "", main_artist(artist)))   # "Agoaniki-P" is listed as "Agoaniki"
    singer = plain(re.split(r"\b(?:feat|ft|featuring)\b\.?", artist, flags=re.I)[-1])   # for producers spelled another way
    songs = get("https://vocadb.net/api/songs", query=bare(title), maxResults=10, fields="Names,Artists", nameMatchMode="Auto",
                sort="RatingScore").get("items", [])
    for who, song in ((who, song) for who in dict.fromkeys((producer, singer)) for song in songs):
        people = song.get("artists", [])
        names = [n["value"] for n in song.get("names", [])]
        credits = plain(song["artistString"]) + "".join(plain((a.get("artist") or {}).get("additionalNames")) for a in people)
        if len(who) > 2 and who in credits and any(alike(name, title) > 0.85 for name in names):
            makers = [a["name"] for a in people if "Producer" in (a.get("categories") or "") and a.get("name")]
            singers = [n for a in people for n in [a.get("name"), *((a.get("artist") or {}).get("additionalNames") or "").split(", ")] if n]
            return [song["defaultName"], *names], (makers or [artist]) + singers   # some sites only name the singer


def fits(names, artists, length, title, artist, seconds):
    """Same length, title and artist, and not another version such as a karaoke track, remix or cover."""
    mine = {plain(word) for name in names for word in VERSION.findall(name)}
    by = plain(artist)
    return (seconds is not None and abs(seconds - length) <= 3
            and not {plain(word) for word in VERSION.findall(title or "")} - mine
            and any(name in by or by in name for name in map(plain, artists) if len(name) > 1 and by)
            and any(alike(name, title) >= 0.8 or len(plain(bare(name))) > 3 and plain(bare(name)) in plain(title) for name in names))


def tidy(text, names):
    """Only the sung lines: no credits, and no title line at the top."""
    out = []
    for row in (text or "").splitlines():
        words = STAMP.sub("", row).strip()
        heading = len(out) < 2 and any(len(plain(name)) > 1 and plain(words).replace(plain(name), "", 1) != plain(words)
                                       and re.search(r" - | \(", words) for name in names)
        if STAMP.match(row) and words and not CREDIT.match(words) and not heading:
            out.append(row.strip())
    return "\n".join(out) if len(out) >= 5 else None


def download(audio, title, artist, album, sites=SITES):
    """Returns the lyrics file's text, or None. Raises OSError if nothing was found but a site was busy."""
    if VOICELESS.search(title):
        return None
    length, busy, spare = song_length(audio), [], None
    names, artists, asked = [title, *titles(audio, title)], [artist, main_artist(artist)], [(title, artist)]
    recording = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags=MUSICBRAINZ_TRACKID", "-of", "csv=p=0",
                                str(audio)], capture_output=True, text=True).stdout.strip()
    if not CJK.search(title):
        for source, look in {"VocaDB": vocadb_names, "MusicBrainz": musicbrainz_names}.items():
            try:
                found = look(title, artist, recording)
            except (OSError, ValueError, KeyError, TypeError):
                busy.append(source)
                continue
            if found:
                names, artists = names + found[0], artists + found[1]
                if plain(found[0][0]) != plain(title):
                    asked.append((found[0][0], found[1][0]))
                break
    if CJK.search(names[1]):
        asked.append((names[1], artist))   # the Japanese title in the file name
    for source, look in sites.items():
        try:
            for name, by in dict.fromkeys(asked):
                close = [s for s in look(name, by, length) if fits(names, artists, length, *s[:3])]
                texts = [text for s in sorted(close, key=lambda s: abs(s[2] - length))[:4] if (text := tidy(s[3](), names))]
                best = next((text for text in texts if JAPANESE.search(text)), None)
                spare = spare or (texts and (source, texts[0])) or None
                if best:
                    return lyrics_file(title, artist, album, source, best)
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            busy.append(source)   # the next site may have it
    if spare:   # not Japanese: an English song, or a Japanese one spelled in English letters
        return lyrics_file(title, artist, album, *spare)
    if busy:
        raise OSError(f"{', '.join(busy)} busy")
    return None


def lyrics_file(title, artist, album, source, body):
    return f"[ti:{title}]\n[ar:{artist}]\n[al:{album}]\n[by:{source}]\n{body}\n"


def gemini_key():
    try:
        run = subprocess.run(["secret-tool", "lookup", "service", "rmpc-lyrics"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return run.stdout.strip()


def gemini_all(todo, key, song):
    """The whole song goes in one request, so lines that belong together are translated together."""
    prompt = (
        f"Translate the Japanese lyrics of {song} into natural English that keeps the meaning and mood. "
        "Use the whole song as context, but translate line by line: each English line must match its own numbered line, "
        "short enough to read while it is sung. Do not add notes, romaji or quotation marks. Return every number once.\n\n"
        + "\n".join(f"{number}: {line}" for number, line in enumerate(todo)))
    line = {"type": "object", "required": ["number", "english"],
            "properties": {"number": {"type": "integer"}, "english": {"type": "string"}}}
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "thinkingConfig": {"thinkingLevel": "low"},
                                 "responseJsonSchema": {"type": "array", "items": line}}}
    global try_again
    why = ""
    for model in MODELS:
        request = urllib.request.Request(f"{GEMINI_URL}/{model}:generateContent", json.dumps(body).encode(),
                                         {"Content-Type": "application/json", "x-goog-api-key": key})
        try:
            with urllib.request.urlopen(request, timeout=25) as reply:
                parts = json.load(reply)["candidates"][0]["content"]["parts"]
            rows = json.loads("".join(p.get("text", "") for p in parts if not p.get("thought")))
            english = {todo[row["number"]]: " ".join(row["english"].split()) for row in rows if 0 <= row["number"] < len(todo)}
            if len(english) >= len(todo) * 0.9:
                return english
            why = "some lines were missing"
        except urllib.error.HTTPError as error:
            why = {**REFUSED, 429: "the free limit is used up for now", 503: "too busy right now"}.get(error.code, f"error {error.code}")
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            why = "no usable answer"
    try_again = why not in REFUSED.values()
    tell("status", "--level", "warn", f"Gemini: {why}")
    return {}


def translate(text, untouched, song):
    """Returns the lyrics with English lines added, or None if nothing should change."""
    if GEMINI in text:
        return None
    if MARK in text:   # English lines from the time of Google Translate
        if untouched is None:
            return None
        text = untouched
    rows = [(STAMP.findall(row), STAMP.sub("", row).strip(), row) for row in text.splitlines()]
    times = [stamp for stamps, _, _ in rows for stamp in stamps]
    if not JAPANESE.search(text) or len(set(times)) < len(times) * 0.8:
        return None   # not Japanese, or the file has its own second language
    todo = list(dict.fromkeys(words for stamps, words, _ in rows if stamps and CJK.search(words)))
    key = gemini_key()
    english = gemini_all(todo, key, song) if key else {}
    if not english:
        return None   # offline, busy or refused: try again next time
    out = [GEMINI]
    for stamps, words, row in rows:
        out.append(row)
        if stamps and english.get(words):
            out.append("".join(stamps) + english[words])
    return "\n".join(out) + "\n"


def show_in_box(lrc, title, artist):
    if (BOX / "off").exists():
        return
    clean = lambda part: re.sub(r"[\x00-\x1f\x7f/\\]", "_", part).strip().encode()[:80].decode(errors="ignore")   # as the box names files
    link = BOX / f"{clean(artist)} - {clean(title)}.lrc"
    if link.is_symlink():
        link.unlink()
    if not link.exists():   # a real file there is not ours
        BOX.mkdir(parents=True, exist_ok=True)
        link.symlink_to(lrc)


def do_song(audio, lrc, title, artist, album, may_download):
    with open(Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "rmpc-lyrics.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)   # one song at a time, also when skipping quickly
        if not lrc.exists():
            if not (may_download and title and artist):
                return
            try:
                text = download(audio, title, artist, album)
            except OSError as error:
                global try_again
                try_again = True
                return tell("status", "--level", "warn", f"Lyrics: {error}")
            if not text:
                return tell("status", "No lyrics found for this song")
            lrc.write_text(text, encoding="utf-8")
            tell("indexlrc", "--path", str(lrc))
        text = lrc.read_text(encoding="utf-8-sig")
        kept = BACKUP / lrc.relative_to(MUSIC)
        untouched = kept.read_text(encoding="utf-8-sig") if kept.exists() else None
        both = translate(text, untouched, f'"{title}" by {artist}')
        if both:
            if untouched is None:
                kept.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(lrc, kept)
            lrc.write_text(both, encoding="utf-8")
            tell("indexlrc", "--path", str(lrc))
        if title and artist and (both or MARK in text):
            show_in_box(lrc, title, artist)


def still_playing(file):
    run = subprocess.run(["@RMPC@", "song"], capture_output=True, text=True)
    return (json.loads(run.stdout or "null") or {}).get("file") == file


def covers():
    kinds = {".jpg": ".jpg", ".jpeg": ".jpg", ".png": ".png", ".webp": ".webp"}
    for folder in {song.parent for song in MUSIC.rglob("*.flac")}:
        pictures = sorted(p for p in folder.iterdir() if p.suffix.lower() in kinds and p.is_file() and not p.name.startswith("."))
        if any((folder / f"cover.{kind}").is_file() for kind in ("jpg", "png", "webp", "jxl")):
            continue
        named = [p for word in ("cover", "folder", "front", "albumart", "album") for p in pictures if p.stem.lower() == word]
        found = named or [p for p in pictures if re.search("cover|front", p.stem, re.I)] or (pictures if len(pictures) == 1 else [])
        if not found:
            continue
        right = folder / ("cover" + kinds[found[0].suffix.lower()])
        if found[0].name.lower() == right.name:
            found[0].rename(right)   # a link would clash with it on synced devices that ignore capitals
        else:
            right.symlink_to(found[0].name)


def main():
    global try_again
    env = os.environ.get
    threading.Thread(target=covers).start()
    for wait in (0, 15, 45, 120):
        time.sleep(wait)
        if wait and not still_playing(os.environ["FILE"]):
            return
        try_again = False
        do_song(MUSIC / os.environ["FILE"], Path(os.environ["LRC_FILE"]), env("TITLE"), env("ARTIST"), env("ALBUM", ""),
                env("HAS_LRC") == "false")
        if not try_again:
            return


def every_song():
    global tell
    remote, notes = tell, []
    tell = lambda *args: remote(*args) if args[0] == "indexlrc" else notes.append(args[-1])
    songs = sorted(a for a in MUSIC.rglob("*.flac") if not a.name.startswith("."))
    for number, audio in enumerate(songs, 1):
        run = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags", "-of", "json", str(audio)],
                             capture_output=True, text=True)
        tags = {k.lower(): v for k, v in json.loads(run.stdout or "{}").get("format", {}).get("tags", {}).items()}
        lrc = audio.with_suffix(".lrc")
        for wait in (0, 20, 40):   # Gemini is sometimes busy, or limited per minute
            time.sleep(wait)
            notes.clear()
            try:
                do_song(audio, lrc, tags.get("title"), tags.get("artist"), tags.get("album", ""), True)
            except (OSError, ValueError) as error:
                notes.append(str(error))
            if not any(note.startswith("Gemini: ") for note in notes):
                break
        text = lrc.read_text(encoding="utf-8-sig") if lrc.exists() else ""
        state = notes[-1] if notes else "English added" if GEMINI in text else "lyrics, nothing to translate" if text else "no title or artist tag"
        print(f"{number}/{len(songs)}  {state:30} {audio.relative_to(MUSIC)}", flush=True)


def restore():
    count = 0
    for lrc in MUSIC.rglob("*.lrc"):
        kept = BACKUP / lrc.relative_to(MUSIC)
        if kept.exists() and MARK in lrc.read_text(encoding="utf-8-sig"):
            shutil.copy2(kept, lrc)
            count += 1
    print(f"Took the English lines out of {count} songs.")


if __name__ == "__main__":
    try:
        {"restore": restore, "all": every_song, "covers": covers}.get("".join(sys.argv[1:]), main)()
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        tell("status", "--level", "warn", f"Lyrics: {error}")
