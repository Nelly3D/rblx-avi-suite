"""Live FACS from a webcam through a local browser self-view page.

The browser owns the camera, so Windows and macOS both show their normal
permission prompt and Blender never needs camera access. The page runs
MediaPipe Face Landmarker (bundled in data/camera) and posts its 52 face
blendshape scores to this small server on 127.0.0.1. Blender maps them to
Roblox FACS names and drives the rig's own authored poses; nothing is keyed.
"""
import json
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).with_name('data') / 'camera'
TYPES = {'.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.mjs': 'text/javascript',
         '.wasm': 'application/wasm', '.task': 'application/octet-stream', '.css': 'text/css'}

# MediaPipe (ARKit-style) blendshape -> Roblox FACS. "Left" is the person's
# own left in both systems. Several sources average into one FACS pose.
MAPPING = {
    'LeftBrowLowerer': ('browDownLeft',), 'RightBrowLowerer': ('browDownRight',),
    'LeftInnerBrowRaiser': ('browInnerUp',), 'RightInnerBrowRaiser': ('browInnerUp',),
    'LeftOuterBrowRaiser': ('browOuterUpLeft',), 'RightOuterBrowRaiser': ('browOuterUpRight',),
    'LeftCheekPuff': ('cheekPuff',), 'RightCheekPuff': ('cheekPuff',),
    'LeftCheekRaiser': ('cheekSquintLeft',), 'RightCheekRaiser': ('cheekSquintRight',),
    'LeftEyeClosed': ('eyeBlinkLeft',), 'RightEyeClosed': ('eyeBlinkRight',),
    'LeftEyeUpperLidRaiser': ('eyeWideLeft',), 'RightEyeUpperLidRaiser': ('eyeWideRight',),
    'EyesLookDown': ('eyeLookDownLeft', 'eyeLookDownRight'),
    'EyesLookUp': ('eyeLookUpLeft', 'eyeLookUpRight'),
    'EyesLookLeft': ('eyeLookOutLeft', 'eyeLookInRight'),
    'EyesLookRight': ('eyeLookInLeft', 'eyeLookOutRight'),
    'JawDrop': ('jawOpen',), 'JawLeft': ('jawLeft',), 'JawRight': ('jawRight',),
    'LipsTogether': ('mouthClose',),
    'LeftDimpler': ('mouthDimpleLeft',), 'RightDimpler': ('mouthDimpleRight',),
    'LeftLipCornerDown': ('mouthFrownLeft',), 'RightLipCornerDown': ('mouthFrownRight',),
    'Funneler': ('mouthFunnel',), 'Pucker': ('mouthPucker',),
    'MouthLeft': ('mouthLeft',), 'MouthRight': ('mouthRight',),
    'LeftLowerLipDepressor': ('mouthLowerDownLeft',), 'RightLowerLipDepressor': ('mouthLowerDownRight',),
    'LipPresser': ('mouthPressLeft', 'mouthPressRight'),
    'LowerLipSuck': ('mouthRollLower',), 'UpperLipSuck': ('mouthRollUpper',),
    'ChinRaiser': ('mouthShrugLower',), 'ChinRaiserUpperLip': ('mouthShrugUpper',),
    'LeftLipCornerPuller': ('mouthSmileLeft',), 'RightLipCornerPuller': ('mouthSmileRight',),
    'LeftLipStretcher': ('mouthStretchLeft',), 'RightLipStretcher': ('mouthStretchRight',),
    'LeftUpperLipRaiser': ('mouthUpperUpLeft',), 'RightUpperLipRaiser': ('mouthUpperUpRight',),
    'LeftNoseWrinkler': ('noseSneerLeft',), 'RightNoseWrinkler': ('noseSneerRight',),
    'TongueOut': ('tongueOut',),
}
FACS_NAMES = tuple(MAPPING)


def _swap_name(name):
    for a, b in (('Left', 'Right'), ('Right', 'Left')):
        if name.startswith(a):
            return b + name[len(a):]
        if name.endswith(a):
            return name[:-len(a)] + b
    return name


def facs_weights(raw, neutral=None, strength=1., swap=False):
    """Roblox FACS weights in 0..1 from MediaPipe scores.

    A captured neutral face is subtracted and the rest rescaled, so a resting
    face reads as zero even when the tracker reports small resting values.
    """
    neutral = neutral or {}
    result = {}
    for facs, sources in MAPPING.items():
        total = 0.
        for source in sources:
            value = float(raw.get(source, 0.))
            base = min(.95, max(0., float(neutral.get(source, 0.))))
            total += max(0., value-base)/(1.-base)
        result[facs] = min(1., max(0., total/len(sources)*strength))
    if swap:
        result = {_swap_name(name): value for name, value in result.items()}
    return result


class Link:
    """One local self-view server; values are read from Blender's main thread."""

    def __init__(self):
        self.token = secrets.token_urlsafe(12)
        self.lock = threading.Lock()
        self.raw = {}
        self.neutral = {}
        self.received = 0.
        self.frames = 0
        self.display = []
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self._handler())
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, name='rbx-camera', daemon=True)
        self.thread.start()

    @property
    def url(self):
        return f'http://127.0.0.1:{self.server.server_address[1]}/{self.token}/'

    def receive(self, payload):
        scores = payload.get('scores')
        with self.lock:
            if isinstance(scores, dict):
                self.raw = {str(k): float(v) for k, v in scores.items() if isinstance(v, (int, float))}
                self.received = time.monotonic()
                self.frames += 1
            if payload.get('neutral'):
                self.neutral = dict(self.raw)
            return {'top': self.display, 'neutral': bool(self.neutral)}

    def snapshot(self):
        with self.lock:
            return dict(self.raw), dict(self.neutral), self.received

    def show(self, weights):
        top = sorted(((v, k) for k, v in weights.items() if v >= .05), reverse=True)[:8]
        with self.lock:
            self.display = [[k, round(v, 3)] for v, k in top]

    def close(self):
        try:
            self.server.shutdown()
            self.server.server_close()
        except OSError:
            pass

    def _handler(self):
        link = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _path(self):
                prefix = f'/{link.token}/'
                path = self.path.split('?', 1)[0]
                return path[len(prefix):] if path.startswith(prefix) else None

            def _send(self, code, body=b'', kind='text/plain'):
                self.send_response(code)
                self.send_header('Content-Type', kind)
                self.send_header('Content-Length', str(len(body)))
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                if body and self.command != 'HEAD':
                    try:
                        self.wfile.write(body)
                    except (ConnectionError, OSError):
                        pass

            def do_GET(self):
                name = self._path()
                if name is None:
                    return self._send(404)
                name = name or 'index.html'
                target = (ROOT / name).resolve()
                if ROOT.resolve() not in target.parents or not target.is_file():
                    return self._send(404)
                self._send(200, target.read_bytes(), TYPES.get(target.suffix, 'application/octet-stream'))

            do_HEAD = do_GET

            def do_POST(self):
                if self._path() != 'face':
                    return self._send(404)
                try:
                    length = min(int(self.headers.get('Content-Length', 0)), 65536)
                    payload = json.loads(self.rfile.read(length) or b'{}')
                except (ValueError, OSError):
                    return self._send(400)
                reply = link.receive(payload if isinstance(payload, dict) else {})
                self._send(200, json.dumps(reply).encode(), 'application/json')

        return Handler


_link = None


def start():
    global _link
    if _link is None:
        _link = Link()
    return _link


def current():
    return _link


def stop():
    global _link
    link, _link = _link, None
    if link:
        link.close()
