"""Executed by a separate, factory-startup Blender process, never in the UI."""
import json
import math
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).parent))
from media import VERSION, digest, obtain_movie, valid_frames, write_json


def convert(movie, folder):
    import bpy
    scene = bpy.context.scene
    scene.render.threads_mode = 'FIXED'
    scene.render.threads = 2
    editor = scene.sequence_editor_create()
    strip = editor.strips.new_movie('FACS preview', str(movie), channel=1,
                                    frame_start=1, fit_method='ORIGINAL')
    width = strip.elements[0].orig_width
    height = strip.elements[0].orig_height
    source_fps = float(strip.fps)
    count = int(strip.frame_duration)
    if not width or not height or source_fps <= 0 or count <= 0:
        raise ValueError('Video could not be decoded')
    duration = count / source_fps
    if duration > 60:
        raise ValueError('Reference video exceeds 60 seconds')
    samples = min(120, max(1, math.ceil(duration * 12)))
    scene.render.resolution_x = width
    scene.render.resolution_y = height
    scene.render.resolution_percentage = max(1, min(100, round(25600 / max(width, height))))
    scene.render.pixel_aspect_x = 1
    scene.render.pixel_aspect_y = 1
    scene.render.use_sequencer = True
    scene.render.use_compositing = False
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGBA'
    scene.view_settings.view_transform = 'Standard'
    scene.view_settings.look = 'None'
    scene.view_settings.exposure = 0
    scene.view_settings.gamma = 1
    scene.render.fps = round(source_fps)
    scene.render.fps_base = round(source_fps) / source_fps
    frames = []
    for index in range(samples):
        scene.frame_set(1 + min(count - 1, int(index * count / samples)))
        name = f'frame_{index:04d}.png'
        scene.render.filepath = str(folder / name)
        bpy.ops.render.render(write_still=True)
        frames.append({'file': name, 'sha256': digest(folder / name)})
    info = {'version': VERSION, 'fps': samples / duration, 'width': width,
            'height': height, 'frames': frames}
    write_json(folder / 'frames.json', info)
    return info


def run(job):
    cache = Path(job['cache'])
    pose = job['pose']
    import re
    if not re.fullmatch('[A-Za-z][A-Za-z0-9]*', pose):
        raise ValueError('Invalid pose')
    folder = cache / pose
    folder.mkdir(parents=True, exist_ok=True)
    # OS advisory lock is released even if Blender terminates the worker.
    with (cache / 'worker.lock').open('a+b') as lock:
        if os.name == 'nt':
            import msvcrt
            lock.seek(0)
            if not lock.read(1):
                lock.write(b'0')
                lock.flush()
            lock.seek(0)
            deadline = time.monotonic() + 120
            while True:
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        raise RuntimeError('Another Blender is preparing previews; retry shortly')
                    time.sleep(0.2)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        info = valid_frames(folder)
        if info is None:
            movie = obtain_movie(cache, pose, job['online'])
            info = convert(movie, folder)
        return info


if __name__ == '__main__':
    job_path = Path(sys.argv[sys.argv.index('--') + 1])
    job = json.loads(job_path.read_text(encoding='utf8'))
    try:
        result = {'ok': True, 'info': run(job)}
    except Exception as exc:
        import traceback
        traceback.print_exc()
        result = {'ok': False, 'error': str(exc)}
    write_json(job_path.with_name('result.json'), result)
