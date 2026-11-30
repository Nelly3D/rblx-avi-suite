"""Standard-library discovery and integrity checks; no Blender dependency."""
import hashlib
import html
import json
import re
import urllib.parse
import urllib.request
from pathlib import Path

PAGE = 'https://create.roblox.com/docs/avatar/dynamic-heads/facs-poses-reference'
SOURCE = 'https://raw.githubusercontent.com/Roblox/creator-docs/main/content/en-us/avatar/dynamic-heads/facs-poses-reference.md'
VERSION = 1


def fetch(url, limit=8 * 1024 * 1024):
    request = urllib.request.Request(url, headers={'User-Agent': 'RobloxFACS/1.12 Blender preview', 'Accept': '*/*'})
    with urllib.request.urlopen(request, timeout=20) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError('Response exceeds download limit')
    return data


def discover(text, base=PAGE):
    text = html.unescape(text).replace('\\/', '/').replace('\\"', '"')
    found = {}
    pattern = r'''(?:https://|(?:\.\./)+|/)[^\s<>"'\\`]*?/(?P<pose>[A-Za-z][A-Za-z0-9]*)A(?P<variant>-\d+)?\.mp4(?:\?[^\s<>"'\\`]*)?'''
    for match in re.finditer(pattern, text):
        value = match.group(0)
        # Source-relative assets are resolved against the official source tree.
        if value.startswith('../') and base == PAGE:
            continue
        url = urllib.parse.urljoin(base, value)
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme == 'https' and parsed.hostname:
            pose = match.group('pose')
            # Prefer exact A.mp4; otherwise retain the first left-hand A variant.
            if pose not in found or not match.group('variant'):
                found[pose] = url
    tongue_pattern = r'''(?:https://|(?:\.\./)+|/)[^\s<>"'\\`]*?/(?P<pose>TongueDown|TongueOut|TongueUp)\.mp4(?:\?[^\s<>"'\\`]*)?'''
    for match in re.finditer(tongue_pattern, text):
        value = match.group(0)
        if value.startswith('../') and base == PAGE:
            continue
        url = urllib.parse.urljoin(base, value)
        if urllib.parse.urlsplit(url).scheme == 'https':
            found.setdefault(match.group('pose'), url)
    return found


def digest(path):
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def write_json(path, data):
    path = Path(path)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(data), encoding='utf8')
    temporary.replace(path)


def valid_movie(path):
    meta = Path(str(path) + '.json')
    try:
        data = json.loads(meta.read_text(encoding='utf8'))
        with open(path, 'rb') as stream:
            header = stream.read(32)
        return b'ftyp' in header and digest(path) == data['sha256']
    except (OSError, ValueError, KeyError):
        return False


def valid_frames(folder):
    try:
        info = json.loads((folder / 'frames.json').read_text(encoding='utf8'))
        if info['version'] != VERSION or not 1 <= len(info['frames']) <= 120 or not 0 < info['fps'] <= 30:
            return None
        for entry in info['frames']:
            name = entry['file']
            if not re.fullmatch(r'frame_\d{4}\.png', name):
                return None
            path = folder / name
            with path.open('rb') as stream:
                if stream.read(8) != b'\x89PNG\r\n\x1a\n':
                    return None
            if digest(path) != entry['sha256']:
                return None
        return info
    except (OSError, ValueError, KeyError, TypeError):
        return None


def obtain_movie(cache, pose, online):
    movie = cache / (pose + 'A.mp4')
    if valid_movie(movie):
        return movie
    if not online:
        raise RuntimeError('Enable Blender online access to download this preview')
    mapping_file = cache / 'media_urls.json'
    try:
        mapping = json.loads(mapping_file.read_text(encoding='utf8'))
    except (OSError, ValueError):
        mapping = {}
    errors = []
    for attempt in range(3):
        try:
            if attempt == 1 or (attempt == 0 and pose not in mapping):
                mapping = discover(fetch(PAGE).decode('utf8'))
                write_json(mapping_file, mapping)
            elif attempt == 2:
                mapping = discover(fetch(SOURCE).decode('utf8'), SOURCE)
            url = mapping.get(pose)
            if not url:
                raise RuntimeError('No reference video found for ' + pose)
            data = fetch(url, 64 * 1024 * 1024)
            if b'ftyp' not in data[:32]:
                raise ValueError('Downloaded media is not an MP4')
            temporary = movie.with_suffix('.mp4.part')
            temporary.write_bytes(data)
            temporary.replace(movie)
            write_json(Path(str(movie) + '.json'), {'url': url, 'sha256': digest(movie)})
            return movie
        except Exception as exc:
            errors.append(str(exc))
    raise RuntimeError('; '.join(errors))
