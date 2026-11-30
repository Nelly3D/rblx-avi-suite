"""Lip sync from an audio clip, built from the character's own FACS poses.

The audio is read with Blender's bundled Audaspace and analysed offline with
numpy, so nothing extra has to be installed on Windows or macOS. Each
animation frame gets a loudness, a voiced/noisy measure and the first two
vocal-tract resonances (formants). Those pick between open, wide and round
mouth shapes, hissing and lip-biting consonants, and closed lips for the short
silences of M, B and P. The FACS weights drive the same pose blending as the
Facial Animation preview and are baked into a new Action on the face controls.
The FACS Action the poses come from is never edited.
"""
import math
import os
import sys
import threading

import bpy
from bpy.props import EnumProperty, FloatProperty, IntProperty, StringProperty
from bpy_extras.io_utils import ImportHelper

RATE = 22050
AUDIO_EXTENSIONS = '*.wav;*.mp3;*.ogg;*.flac;*.m4a;*.aac;*.aif;*.aiff'
SOURCE_KEY = 'rbx_lip_sync_source'
AUDIO_KEY = 'rbx_lip_sync_audio'
STRIP_PREFIX = 'Lip Sync · '

# Poses the analysis can drive. Missing ones are simply left out.
SHAPES = ('JawDrop', 'LeftLipCornerPuller', 'RightLipCornerPuller', 'LeftLipStretcher',
          'RightLipStretcher', 'Pucker', 'Funneler', 'LipsTogether', 'LowerLipSuck',
          'LeftUpperLipRaiser', 'RightUpperLipRaiser', 'TongueUp')

RHUBARB_VERSION = '1.14.0'
RHUBARB_URL = ('https://github.com/DanielSWolf/rhubarb-lip-sync/releases/download/'
               f'v{RHUBARB_VERSION}/Rhubarb-Lip-Sync-{RHUBARB_VERSION}-{{}}.zip')
# Rhubarb's mouth shapes (Preston Blair set) as FACS weights.
RHUBARB_SHAPES = {
    'A': {'LipsTogether': .85},                                            # M B P
    'B': {'JawDrop': .1, 'LeftLipStretcher': .3, 'RightLipStretcher': .3,
          'LeftLipCornerPuller': .15, 'RightLipCornerPuller': .15},         # K S T EE
    'C': {'JawDrop': .45, 'LeftLipStretcher': .15, 'RightLipStretcher': .15,
          'LeftUpperLipRaiser': .1, 'RightUpperLipRaiser': .1},             # EH AE
    'D': {'JawDrop': .85, 'LeftUpperLipRaiser': .15, 'RightUpperLipRaiser': .15},  # AA
    'E': {'JawDrop': .35, 'Funneler': .45},                                 # AO ER
    'F': {'JawDrop': .1, 'Pucker': .75, 'Funneler': .35},                   # UW OW W
    'G': {'JawDrop': .05, 'LowerLipSuck': .6, 'LeftUpperLipRaiser': .2,
          'RightUpperLipRaiser': .2},                                       # F V
    'H': {'JawDrop': .35, 'TongueUp': .6},                                  # L
    'X': {},                                                                # rest
}


def read_audio(path):
    """Mono float samples at RATE from any format Blender can play."""
    import aud
    import numpy as np
    sound = aud.Sound(bpy.path.abspath(path))
    data = np.asarray(sound.resample(RATE, False).rechannel(1).data(), dtype=np.float64)
    return data.reshape(-1)


def _clamp(value, low=0., high=1.):
    return min(high, max(low, value))


def _lpc(frame, order):
    """Autocorrelation LPC by Levinson-Durbin."""
    import numpy as np
    n = len(frame)
    full = np.correlate(frame, frame, 'full')[n-1:n+order]
    if full[0] <= 1e-12:
        return None
    full[0] *= 1.0001  # tiny white-noise floor keeps the recursion stable
    a = np.zeros(order+1)
    a[0] = 1.
    error = full[0]
    for i in range(1, order+1):
        k = -(full[i] + a[1:i] @ full[i-1:0:-1]) / error
        a[1:i] = a[1:i] + k*a[i-1:0:-1]
        a[i] = k
        error *= 1. - k*k
        if error <= 0:
            return None
    return a


def _formants(frame):
    import numpy as np
    emphasised = np.append(frame[0], frame[1:] - .94*frame[:-1]) * np.hamming(len(frame))
    a = _lpc(emphasised, 2 + RATE//1000)
    if a is None:
        return None, None
    roots = [r for r in np.roots(a) if r.imag > 0]
    peaks = sorted((math.atan2(r.imag, r.real)*RATE/(2*math.pi), -RATE/math.pi*math.log(abs(r)))
                   for r in roots)
    peaks = [f for f, bandwidth in peaks if f > 200 and bandwidth < 450]
    first = next((f for f in peaks if f < 1100), None)
    if first is None:
        return None, None
    second = next((f for f in peaks if f > first + 250 and 600 < f < 3200), None)
    return first, second


def features(samples, fps, frames):
    """Loudness, noisiness, voicing and formants for each animation frame."""
    import numpy as np
    width = int(RATE*.04)
    window = np.hanning(width)
    freqs = np.fft.rfftfreq(width, 1/RATE)
    high = freqs >= 3000
    rows = []
    for index in range(frames):
        centre = int(index/fps*RATE)
        start = max(0, centre - width//2)
        chunk = samples[start:start+width]
        if len(chunk) < width:
            chunk = np.pad(chunk, (0, width-len(chunk)))
        chunk = chunk - chunk.mean()
        rms = math.sqrt(float(np.mean(chunk*chunk)))
        spectrum = np.abs(np.fft.rfft(chunk*window))**2
        total = float(spectrum.sum()) + 1e-12
        noise = float(spectrum[high].sum())/total
        centroid = float((spectrum*freqs).sum())/total
        # Voicing: normalised autocorrelation peak inside a speaking pitch range.
        corr = np.correlate(chunk, chunk, 'full')[width-1:]
        lo, hi = RATE//450, RATE//70
        voiced = float(corr[lo:hi].max()/corr[0]) if corr[0] > 1e-12 else 0.
        f1, f2 = _formants(chunk) if voiced > .3 else (None, None)
        rows.append((rms, noise, centroid, voiced, f1, f2))
    return rows


def weights(rows, fps, strength=1.):
    """FACS weights per frame from the analysed audio."""
    import numpy as np
    if not rows:
        return []
    db = np.array([20*math.log10(max(r[0], 1e-6)) for r in rows])
    loud = float(np.percentile(db, 95))
    floor = max(float(np.percentile(db, 10)) + 6, loud - 42)
    level = np.clip((db - floor)/max(loud - floor, 6), 0, 1)**.8
    speaking = level > .12
    result = []
    for (rms, noise, centroid, voiced, f1, f2), amount, talk in zip(rows, level, speaking):
        w = dict.fromkeys(SHAPES, 0.)
        if not talk:
            result.append(w)
            continue
        if voiced > .3 and centroid < 420 and amount < .7:
            # Nasal hum (M, N): almost no sound leaves the mouth.
            w['LipsTogether'] = .5
            w['JawDrop'] = .05
        elif voiced > .3 and f1:
            f2 = f2 or 1500.
            opened = _clamp((f1 - 280)/520)
            front = _clamp((f2 - 1250)/900)
            rounded = _clamp((1450 - f2)/600)*(1 - .6*opened)
            w['JawDrop'] = amount*(.15 + .75*opened)
            for side in ('Left', 'Right'):
                w[side+'LipCornerPuller'] = amount*front*.45*(1 - .4*opened)
                w[side+'LipStretcher'] = amount*front*.25
                w[side+'UpperLipRaiser'] = amount*.12*opened
            w['Pucker'] = amount*rounded*.7
            w['Funneler'] = amount*rounded*.5
        elif noise > .35:
            if centroid > 4500:      # S, Z, T: teeth nearly together, lips apart
                w['JawDrop'] = .08
                for side in ('Left', 'Right'):
                    w[side+'LipStretcher'] = .3*amount + .1
                    w[side+'UpperLipRaiser'] = .15
            elif amount < .45:       # F, V, TH: soft and flat
                w['LowerLipSuck'] = .55
                w['JawDrop'] = .05
                for side in ('Left', 'Right'):
                    w[side+'UpperLipRaiser'] = .2
            else:                    # SH, CH, J: lips pushed out
                w['Funneler'] = .55
                w['JawDrop'] = .1
        else:
            w['JawDrop'] = amount*.3
        result.append(w)
    # Closed lips for M, B and P: brief drops between spoken frames.
    limit = max(1, round(fps*.16))
    index = 0
    while index < len(result):
        if speaking[index]:
            index += 1
            continue
        end = index
        while end < len(result) and not speaking[end]:
            end += 1
        if 0 < index and end < len(result) and end - index <= limit:
            for frame in range(index, end):
                result[frame]['LipsTogether'] = .85
        elif end < len(result) and index < end:
            # Abrupt start after a pause, as on a "B" or "P".
            if level[end] > .55 and end - 1 >= index:
                result[end-1]['LipsTogether'] = .6
        index = end
    # Mouth shapes lead the sound slightly, then soften frame-to-frame jitter.
    lead = max(1, round(fps/24))
    result = result[lead:] + [dict.fromkeys(SHAPES, 0.) for _ in range(lead)]
    smoothed = []
    for index in range(len(result)):
        before = result[max(0, index-1)]
        after = result[min(len(result)-1, index+1)]
        current = result[index]
        frame = {}
        for name in SHAPES:
            if name == 'LipsTogether':
                value = max(current[name], .5*(before[name] + after[name])*.6)
            else:
                value = .25*before[name] + .5*current[name] + .25*after[name]
            frame[name] = _clamp(value*strength)
        smoothed.append(frame)
    return smoothed


def key_frames(rows, tolerance=.08):
    """Frames worth keying: simplify the weight path, keeping its turns."""
    import numpy as np
    if len(rows) < 3:
        return list(range(len(rows)))
    names = sorted(rows[0])
    points = np.array([[row[name] for name in names] for row in rows])
    keep = {0, len(rows)-1}
    stack = [(0, len(rows)-1)]
    while stack:
        first, last = stack.pop()
        if last - first < 2:
            continue
        u = (np.arange(first+1, last) - first)/(last - first)
        line = points[first] + np.outer(u, points[last] - points[first])
        errors = np.abs(points[first+1:last] - line).max(axis=1)
        worst = int(errors.argmax())
        if errors[worst] > tolerance:
            split = first + 1 + worst
            keep.add(split)
            stack += [(first, split), (split, last)]
    return sorted(keep)


def _channels(bone, matrix, previous):
    location, rotation, scale = matrix.decompose()
    mode = bone.rotation_mode
    if mode == 'QUATERNION':
        if previous is not None and rotation.dot(previous) < 0:
            rotation.negate()
        return {'location': location, 'rotation_quaternion': rotation, 'scale': scale}, rotation
    if mode == 'AXIS_ANGLE':
        axis, angle = rotation.to_axis_angle()
        return {'location': location, 'rotation_axis_angle': (angle, *axis), 'scale': scale}, None
    euler = rotation.to_euler(mode, previous) if previous is not None else rotation.to_euler(mode)
    return {'location': location, 'rotation_euler': euler, 'scale': scale}, euler


def source_action(rig):
    """The FACS Action the poses are read from."""
    animation = rig.animation_data
    action = animation.action if animation else None
    if action is not None and action.get(SOURCE_KEY) is not None:
        return action[SOURCE_KEY]
    return action


def build(context, rig, path, start, strength=1., rows=None, label='Sound'):
    """Bake lip sync for ``path`` into a new Action; returns (action, missing poses, keys)."""
    from . import check_face
    scene = context.scene
    animation = rig.animation_data
    facs = source_action(rig)
    if facs is None:
        raise ValueError('The rig needs its FACS pose Action')
    fps = scene.render.fps/scene.render.fps_base
    if rows is None:
        samples = read_audio(path)
        if not len(samples):
            raise ValueError('The audio file is empty')
        frames = int(math.ceil(len(samples)/RATE*fps)) + 2
        rows = weights(features(samples, fps, frames), fps, strength)

    current, current_slot = animation.action, animation.action_slot
    try:
        if current is not facs:
            animation.action = facs
            if facs.slots:
                animation.action_slot = next((s for s in facs.slots if s.target_id_type == 'OBJECT'), facs.slots[0])
        neutral, parts, by_bone, missing = check_face.prepare_poses(context, rig, set(SHAPES), resolve_follow=False)
    finally:
        animation.action = current
        if current is not None and current_slot is not None:
            animation.action_slot = current_slot
    if not by_bone:
        raise ValueError('Key the mouth FACS poses (such as JawDrop and Pucker) first')

    keep = key_frames(rows)
    name = os.path.splitext(bpy.path.basename(path))[0] or 'Audio'
    action = bpy.data.actions.new(f'{rig.name} · Lip Sync · {name} ({label})')
    action[SOURCE_KEY] = facs
    action[AUDIO_KEY] = path
    slot = action.slots.new('OBJECT', rig.name)

    values = {}
    previous = {}
    for index in keep:
        for bone_name, (matrix, props) in check_face.blended(neutral, parts, by_bone, rows[index]).items():
            bone = rig.pose.bones[bone_name]
            channels, previous[bone_name] = _channels(bone, matrix, previous.get(bone_name))
            frame = start + index
            for prop, vector in channels.items():
                for axis, value in enumerate(vector):
                    values.setdefault((bone_name, f'pose.bones["{bone_name}"].{prop}', axis), []).append((frame, value))
            for prop, value in props.items():
                values.setdefault((bone_name, f'pose.bones["{bone_name}"]["{prop}"]', 0), []).append((frame, value))
    from bpy_extras import anim_utils
    bag = anim_utils.action_ensure_channelbag_for_slot(action, slot)
    groups = {}
    for (bone_name, data_path, axis), keys in values.items():
        if max(v for _, v in keys) - min(v for _, v in keys) < 1e-6 and not data_path.endswith(('location', 'rotation_quaternion', 'rotation_euler', 'rotation_axis_angle', 'scale')):
            continue
        curve = bag.fcurves.new(data_path, index=axis)
        group = groups.get(bone_name) or bag.groups.new(bone_name)
        groups[bone_name] = group
        curve.group = group
        curve.keyframe_points.add(len(keys))
        curve.keyframe_points.foreach_set('co', [c for key in keys for c in key])
        for point in curve.keyframe_points:
            point.interpolation = 'BEZIER'
            point.handle_left_type = point.handle_right_type = 'AUTO_CLAMPED'
        curve.update()
    animation.action = action
    animation.action_slot = slot
    _add_sound(scene, path, start)
    end = start + len(rows) - 1
    if scene.frame_end < end:
        scene.frame_end = end
    # Keep playback locked to the sound so the lips stay in sync.
    scene.sync_mode = 'AUDIO_SYNC'
    scene.frame_set(start)
    return action, [m for m in missing if m in SHAPES], len(keep)


def _add_sound(scene, path, start):
    editor = scene.sequence_editor or scene.sequence_editor_create()
    strips = editor.strips
    label = STRIP_PREFIX + bpy.path.basename(path)
    for strip in list(strips):
        if strip.name.startswith(STRIP_PREFIX) and strip.type == 'SOUND':
            strips.remove(strip)
    used = {strip.channel for strip in strips}
    channel = next(c for c in range(1, 129) if c not in used)
    strip = strips.new_sound(label, bpy.path.abspath(path), channel, start)
    strip.name = label
    return strip


def rhubarb_folder(create=False):
    return bpy.utils.extension_path_user(__package__, path='rhubarb', create=create)


def rhubarb_program():
    name = 'rhubarb.exe' if sys.platform == 'win32' else 'rhubarb'
    path = os.path.join(rhubarb_folder(), name)
    return path if os.path.isfile(path) else None


def download_rhubarb(progress, cancelled=lambda: False):
    """Fetch the official Rhubarb release for this platform, keeping only what runs."""
    import shutil
    import tempfile
    import urllib.request
    import zipfile
    platform = {'win32': 'Windows', 'darwin': 'macOS'}.get(sys.platform, 'Linux')
    folder = rhubarb_folder(create=True)
    with tempfile.TemporaryDirectory() as temp:
        archive = os.path.join(temp, 'rhubarb.zip')
        try:
            import ssl
            import certifi
            secure = ssl.create_default_context(cafile=certifi.where())
        except ImportError:
            secure = None
        request = urllib.request.Request(RHUBARB_URL.format(platform), headers={'User-Agent': 'RobloxAvatarSuite'})
        with urllib.request.urlopen(request, timeout=60, context=secure) as response, open(archive, 'wb') as out:
            total = int(response.headers.get('Content-Length') or 0)
            done = 0
            while True:
                chunk = response.read(1 << 20)
                if not chunk:
                    break
                if cancelled():
                    raise Cancelled()
                out.write(chunk)
                done += len(chunk)
                if total:
                    progress(f'Downloading Rhubarb {done*100//total}%')
        progress('Unpacking Rhubarb')
        staging = os.path.join(temp, 'out')
        with zipfile.ZipFile(archive) as bundle:
            for member in bundle.infolist():
                parts = member.filename.split('/', 1)
                if len(parts) < 2 or not parts[1] or member.is_dir():
                    continue
                inner = parts[1]
                if not (inner in ('rhubarb', 'rhubarb.exe', 'LICENSE.md') or inner.startswith('res/')):
                    continue
                if '..' in inner.split('/'):
                    continue
                target = os.path.join(staging, *inner.split('/'))
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with bundle.open(member) as source, open(target, 'wb') as out:
                    shutil.copyfileobj(source, out)
        program = os.path.join(staging, 'rhubarb.exe' if sys.platform == 'win32' else 'rhubarb')
        if not os.path.isfile(program):
            raise RuntimeError('The Rhubarb download did not contain the program')
        os.chmod(program, 0o755)
        shutil.rmtree(folder, ignore_errors=True)
        shutil.copytree(staging, folder)


class Cancelled(Exception):
    pass


ROSETTA = ('Rhubarb needs Rosetta on this Mac. In Terminal run: '
           'softwareupdate --install-rosetta --agree-to-license')


def run_rhubarb(wav, dialog='', english=True, job=None):
    """Mouth cues [(start seconds, shape)] from Rhubarb for a 16 kHz WAV."""
    import json
    import subprocess
    import tempfile
    import time
    job = job if job is not None else {}
    program = rhubarb_program()
    with tempfile.TemporaryDirectory() as temp:
        output = os.path.join(temp, 'cues.json')
        command = [program, '-f', 'json', '--extendedShapes', 'GHX', '--machineReadable',
                   '-r', 'pocketSphinx' if english else 'phonetic', '-o', output]
        if dialog.strip():
            script = os.path.join(temp, 'dialog.txt')
            with open(script, 'w', encoding='utf-8') as out:
                out.write(dialog)
            command += ['-d', script]
        command.append(wav)
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        if sys.platform == 'darwin':
            # Files written by Blender are not quarantined, but clear it anyway.
            subprocess.run(['xattr', '-dr', 'com.apple.quarantine', os.path.dirname(program)],
                           capture_output=True)
        try:
            process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                       text=True, creationflags=flags, cwd=os.path.dirname(program))
        except OSError as error:
            if sys.platform == 'darwin' and error.errno == 86:
                raise RuntimeError(ROSETTA) from None
            raise RuntimeError(f'Could not start Rhubarb: {error}') from None
        job['process'] = process
        failure = ''
        last = time.monotonic()
        # Rhubarb reports progress as one JSON object per line.
        for line in process.stderr:
            if job.get('cancel'):
                break
            try:
                event = json.loads(line)
            except ValueError:
                failure = line.strip() or failure
                continue
            if event.get('type') == 'progress':
                job['status'] = f'Rhubarb is listening: {round(float(event.get("value", 0))*100)}%'
                last = time.monotonic()
            elif event.get('type') == 'failure':
                failure = event.get('reason') or failure
            if time.monotonic() - last > 600:
                failure = 'Rhubarb stopped responding'
                break
        if job.get('cancel') or failure == 'Rhubarb stopped responding':
            process.kill()
        process.wait()
        if job.get('cancel'):
            raise Cancelled()
        if sys.platform == 'darwin' and 'Bad CPU type' in failure:
            raise RuntimeError(ROSETTA)
        if process.returncode or not os.path.isfile(output):
            raise RuntimeError('Rhubarb failed: ' + (failure or f'exit {process.returncode}'))
        with open(output, encoding='utf-8') as data:
            cues = json.load(data)['mouthCues']
    return [(float(cue['start']), cue['value']) for cue in cues]


def cue_weights(cues, fps, frames, strength=1.):
    """FACS weights per frame from Rhubarb mouth cues, lightly blended."""
    from bisect import bisect_right
    starts = [start for start, _ in cues]
    raw = []
    for index in range(frames):
        at = bisect_right(starts, index/fps) - 1
        shape = cues[at][1] if at >= 0 else 'X'
        row = dict.fromkeys(SHAPES, 0.)
        row.update(RHUBARB_SHAPES.get(shape, {}))
        raw.append(row)
    result = []
    for index, current in enumerate(raw):
        before = raw[max(0, index-1)]
        after = raw[min(len(raw)-1, index+1)]
        row = {}
        for name in SHAPES:
            value = current[name] if name == 'LipsTogether' else .2*before[name] + .6*current[name] + .2*after[name]
            row[name] = _clamp(value*strength)
        result.append(row)
    return result


def _rig(context):
    return getattr(context.scene, 'rbc_armature', None)


class RBXSUITE_OT_lip_sync(bpy.types.Operator, ImportHelper):
    bl_idname = 'rbx_suite.lip_sync'
    bl_label = 'Lip Sync from Audio'
    bl_description = ('Choose a voice clip and build mouth animation from your FACS poses in a new Action. '
                      'Your FACS Action is not changed')
    bl_options = {'REGISTER', 'UNDO'}

    filter_glob: StringProperty(default=AUDIO_EXTENSIONS, options={'HIDDEN'})
    start_frame: IntProperty(name='Start Frame', description='Frame where the audio starts', default=1)
    strength: FloatProperty(name='Strength', description='How far the mouth moves; 1 uses the poses as authored',
                            default=1., min=.1, max=2., soft_max=1.5)
    method: EnumProperty(name='Method', items=(
        ('SOUND', 'Sound Analysis', 'Read mouth shapes from the sound itself. Works offline for any language'),
        ('RHUBARB', 'Rhubarb', 'Recognise speech sounds with Rhubarb Lip Sync. More accurate for English. '
                               'Downloads Rhubarb (about 87 MB) the first time')),
        default='SOUND')
    english: EnumProperty(name='Language', items=(
        ('EN', 'English', 'Recognise English words'),
        ('OTHER', 'Other', 'Any language; uses sounds rather than words')), default='EN')
    dialog: StringProperty(name='Script', description='Optional: the words spoken in the clip, which helps Rhubarb')

    @classmethod
    def poll(cls, context):
        from . import pose_preview
        rig = _rig(context)
        if pose_preview.running():
            cls.poll_message_set('Stop the face preview first')
            return False
        if not rig or rig.type != 'ARMATURE' or rig.mode == 'EDIT':
            cls.poll_message_set('Choose a character rig and leave Edit Mode')
            return False
        return True

    def invoke(self, context, event):
        self.start_frame = max(context.scene.frame_start, 1) if context.scene.frame_current <= 0 else context.scene.frame_current
        return ImportHelper.invoke(self, context, event)

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(self, 'method')
        layout.prop(self, 'start_frame')
        layout.prop(self, 'strength', slider=True)
        if self.method == 'RHUBARB':
            layout.prop(self, 'english')
            layout.prop(self, 'dialog')
            if rhubarb_program() is None:
                layout.label(text='Downloads Rhubarb once (87 MB)', icon='INFO')

    def execute(self, context):
        if not os.path.isfile(bpy.path.abspath(self.filepath)):
            self.report({'ERROR'}, 'Choose an audio file')
            return {'CANCELLED'}
        if context.screen and context.screen.is_animation_playing:
            bpy.ops.screen.animation_cancel(restore_frame=False)
        if self.method == 'RHUBARB':
            return self.start_rhubarb(context)
        return self.finish(context, None, 'Sound')

    def finish(self, context, rows, label):
        try:
            action, missing, keys = build(context, _rig(context), self.filepath, self.start_frame,
                                          self.strength, rows, label)
        except (ValueError, RuntimeError, OSError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        note = f' (no {", ".join(missing)} pose)' if missing else ''
        self.report({'INFO'}, f'Lip sync added as "{action.name}" with {keys} keys{note}')
        return {'FINISHED'}

    def start_rhubarb(self, context):
        import tempfile
        import aud
        if _job and _job['state'] == 'RUNNING':
            if _job.get('thread') and _job['thread'].is_alive():
                self.report({'ERROR'}, 'Rhubarb is still working on the last clip. Press Cancel to stop it')
                return {'CANCELLED'}
            _set_job('ERROR', 'The last Rhubarb run was interrupted')
        if rhubarb_program() is None and not bpy.app.online_access:
            message = 'Rhubarb needs a one-time download. Turn on Allow Online Access in Preferences > System'
            _set_job('ERROR', message)
            self.report({'ERROR'}, message)
            return {'CANCELLED'}
        try:
            sound = aud.Sound(bpy.path.abspath(self.filepath)).resample(16000, False).rechannel(1)
            temp = tempfile.TemporaryDirectory()
            wav = os.path.join(temp.name, 'clip.wav')
            sound.write(wav, rate=16000, channels=1, format=aud.FORMAT_S16,
                        container=aud.CONTAINER_WAV, codec=aud.CODEC_PCM)
            seconds = sound.length/16000 if sound.length > 0 else len(read_audio(self.filepath))/RATE
        except Exception as error:
            message = f'Could not read the audio: {error}'
            _set_job('ERROR', message)
            self.report({'ERROR'}, message)
            return {'CANCELLED'}
        job = _set_job('RUNNING', 'Starting Rhubarb')
        job.update(cues=None, error=None, temp=temp, seconds=seconds, path=self.filepath,
                   start=self.start_frame, strength=self.strength, scene=context.scene.name)
        dialog, english = self.dialog, self.english == 'EN'

        def work():
            try:
                if rhubarb_program() is None:
                    download_rhubarb(lambda text: job.__setitem__('status', text), lambda: job.get('cancel'))
                job['status'] = 'Rhubarb is listening: 0%'
                job['cues'] = run_rhubarb(wav, dialog, english, job)
            except Cancelled:
                job['error'] = 'Cancelled'
            except Exception as error:
                job['error'] = str(error) or error.__class__.__name__
        job['thread'] = threading.Thread(target=work, daemon=True)
        job['thread'].start()
        _ensure_timer()
        _redraw()
        self.report({'INFO'}, 'Rhubarb started. Progress shows in the Lip Sync panel')
        return {'FINISHED'}


# Rhubarb runs in a thread; a timer (not a modal operator, which can be lost
# with the file browser window) finishes the job and keeps the panel updated.
_job = None


def _set_job(state, status):
    global _job
    _job = {'state': state, 'status': status}
    _redraw()
    return _job


def _redraw():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


def _popup(message, icon):
    wm = bpy.context.window_manager
    if not wm.windows:
        return
    with bpy.context.temp_override(window=wm.windows[0]):
        wm.popup_menu(lambda menu, _context: menu.layout.label(text=message), title='Lip Sync', icon=icon)


def _ensure_timer():
    # Persistent so opening or reverting a file can't strand a running job.
    if not bpy.app.timers.is_registered(_poll_job):
        bpy.app.timers.register(_poll_job, first_interval=.25, persistent=True)


def _poll_job():
    job = _job
    if not job or job['state'] != 'RUNNING':
        return None
    _redraw()
    if job['cues'] is None and job['error'] is None:
        return .25
    job['temp'].cleanup()
    if job['error'] == 'Cancelled':
        _set_job('ERROR', 'Rhubarb was cancelled')
        return None
    if job['error']:
        _set_job('ERROR', job['error'])
        _popup(job['error'], 'ERROR')
        return None
    wm = bpy.context.window_manager
    scene = bpy.data.scenes.get(job['scene'])
    window = next((w for w in wm.windows if w.scene == scene), wm.windows[0] if wm.windows else None)
    try:
        if scene is None or window is None:
            raise RuntimeError('The scene was closed before Rhubarb finished')
        with bpy.context.temp_override(window=window, scene=scene):
            context = bpy.context
            rig = _rig(context)
            if not rig:
                raise RuntimeError('Choose a character rig')
            fps = scene.render.fps/scene.render.fps_base
            frames = int(math.ceil(job['seconds']*fps)) + 2
            rows = cue_weights(job['cues'], fps, frames, job['strength'])
            action, missing, keys = build(context, rig, job['path'], job['start'], job['strength'], rows, 'Rhubarb')
        bpy.ops.ed.undo_push(message='Lip Sync from Audio')
    except Exception as error:
        message = str(error) or error.__class__.__name__
        _set_job('ERROR', message)
        _popup(message, 'ERROR')
        return None
    note = f' (no {", ".join(missing)} pose)' if missing else ''
    _set_job('DONE', f'Added "{action.name}"{note}')
    return None


class RBXSUITE_OT_lip_sync_cancel(bpy.types.Operator):
    bl_idname = 'rbx_suite.lip_sync_cancel'
    bl_label = 'Cancel'
    bl_description = 'Stop the running Rhubarb lip sync'

    def execute(self, context):
        job = _job
        if not job or job['state'] != 'RUNNING':
            return {'CANCELLED'}
        job['cancel'] = True
        job['status'] = 'Cancelling Rhubarb'
        process = job.get('process')
        if process is not None and process.poll() is None:
            process.kill()
        if not (job.get('thread') and job['thread'].is_alive()):
            _set_job('ERROR', 'Rhubarb was cancelled')
        _ensure_timer()
        _redraw()
        return {'FINISHED'}


class RBXSUITE_OT_lip_sync_back(bpy.types.Operator):
    bl_idname = 'rbx_suite.lip_sync_back'
    bl_label = 'Back to FACS Poses'
    bl_description = 'Put the FACS pose Action back on the rig. The lip sync Action is kept'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        rig = _rig(context)
        animation = rig.animation_data if rig else None
        return bool(animation and animation.action and animation.action.get(SOURCE_KEY) is not None)

    def execute(self, context):
        animation = _rig(context).animation_data
        lip_sync = animation.action
        lip_sync.use_fake_user = True
        facs = lip_sync[SOURCE_KEY]
        animation.action = facs
        if facs.slots:
            animation.action_slot = next((s for s in facs.slots if s.target_id_type == 'OBJECT'), facs.slots[0])
        context.scene.frame_set(0)
        return {'FINISHED'}


def draw(layout, context):
    header, body = layout.panel('suite_lip_sync', default_closed=True)
    header.label(text='Lip Sync')
    if body is None:
        return
    body.operator('rbx_suite.lip_sync', text='Lip Sync from Audio', icon='SOUND')
    if _job:
        row = body.row()
        row.alert = _job['state'] == 'ERROR'
        icon = {'RUNNING': 'SORTTIME', 'ERROR': 'ERROR', 'DONE': 'CHECKMARK'}[_job['state']]
        row.label(text=_job['status'], icon=icon)
        if _job['state'] == 'RUNNING':
            row.operator('rbx_suite.lip_sync_cancel', text='', icon='X')
    if RBXSUITE_OT_lip_sync_back.poll(context):
        body.operator('rbx_suite.lip_sync_back', icon='LOOP_BACK')


CLASSES = (RBXSUITE_OT_lip_sync, RBXSUITE_OT_lip_sync_cancel, RBXSUITE_OT_lip_sync_back)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    if bpy.app.timers.is_registered(_poll_job):
        bpy.app.timers.unregister(_poll_job)
    for cls in reversed(CLASSES):
        if getattr(cls, 'is_registered', False):
            bpy.utils.unregister_class(cls)
