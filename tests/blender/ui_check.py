"""Quick add-on check in a real (virtual) Blender window. Never saves the .blend.

Run through run.sh. Arguments after '--':
  --rig NAME          mark this armature as the avatar rig (default: tagged rig,
                      else scene.rbc_armature, else the first armature)
  --absent OP_ID ...  operator ids that must NOT exist (e.g. rbc.select_excess_weights)
  --present OP_ID ... operator ids that must exist
Checks: add-on registers; every add-on panel (and sub-panel) in the 3D View
sidebar passes poll and draws without errors, with all sub-panels open;
every operator a panel draws is registered; every property it draws exists.
Exit code 0 = pass, 1 = fail.
"""
import bpy, os, sys, traceback

SRC = os.environ['RBX_SUITE_SRC_PARENT']
sys.path.insert(0, SRC)
argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []

def arg_list(flag):
    if flag not in argv:
        return []
    out = []
    for a in argv[argv.index(flag) + 1:]:
        if a.startswith('--'):
            break
        out.append(a)
    return out

failures = []
def fail(msg):
    failures.append(msg)
    print('FAIL', msg)

def finish():
    print('RESULT', 'PASS' if not failures else f'FAIL ({len(failures)})', flush=True)
    os._exit(0 if not failures else 1)  # quit_blender can hang; never saves

import roblox_avatar_suite as addon
try:
    addon.register()
    print('OK registered', flush=True)
except Exception:
    traceback.print_exc(); fail('register() raised'); finish()

def op_exists(idname):
    mod, _, name = idname.partition('.')
    try:
        getattr(getattr(bpy.ops, mod), name).get_rna_type()
        return True
    except Exception:
        return False

class Stub:
    """Records what a panel draws. Every layout call succeeds."""
    def __init__(self, log): object.__setattr__(self, '_log', log)
    def __setattr__(self, n, v): pass
    def __bool__(self): return True
    def __iter__(self): return iter(())
    def __getattr__(self, n):
        log = self._log
        if n == 'operator':
            def f(idname, *a, **k):
                log['ops'].append(idname); return Stub(log)
            return f
        if n in ('prop', 'prop_menu_enum', 'prop_enum', 'prop_search', 'props_enum', 'prop_tabs_enum'):
            def f(data, prop, *a, **k):
                if data is not None and not hasattr(data, prop) and prop not in getattr(data, 'bl_rna', bpy.types.ID.bl_rna).properties.keys():
                    log['bad_props'].append(f'{type(data).__name__}.{prop}')
                return Stub(log)
            return f
        if n == 'panel' or n == 'panel_prop':
            return lambda *a, **k: (Stub(log), Stub(log))  # sub-panels drawn open
        return lambda *a, **k: Stub(log)

def pick_rig():
    want = arg_list('--rig')
    scene = bpy.context.scene
    from roblox_avatar_suite import avatar_rig
    if want:
        rig = bpy.data.objects.get(want[0])
        if not rig: fail(f'rig {want[0]!r} not in file'); return
    else:
        tagged = avatar_rig.tagged_rigs(scene)
        rig = tagged[0] if tagged else getattr(scene, 'rbc_armature', None) or next(
            (o for o in scene.objects if o.type == 'ARMATURE'), None)
    if rig:
        setattr(rig, avatar_rig.TAG, True)
        scene.rbc_armature = rig
        print('OK avatar rig', rig.name)

def run():
    try:
        pick_rig()
        win = bpy.context.window_manager.windows[0]
        area = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
        region = next(r for r in area.regions if r.type == 'UI')
        panels = [c for c in bpy.types.Panel.__subclasses__()
                  if c.__module__.startswith('roblox_avatar_suite')]
        # include sub-panels of sub-panels
        seen = set(panels)
        for c in list(panels):
            for s in c.__subclasses__():
                if s not in seen: seen.add(s); panels.append(s)
        all_ops = []
        with bpy.context.temp_override(window=win, area=area, region=region):
            for cls in sorted(panels, key=lambda c: (getattr(c, 'bl_order', 0), c.__name__)):
                if getattr(cls, 'bl_space_type', '') != 'VIEW_3D':
                    continue
                log = {'ops': [], 'bad_props': []}
                fake = type('P', (), {'layout': Stub(log), 'bl_idname': cls.__name__})()
                try:
                    if hasattr(cls, 'poll') and not cls.poll(bpy.context):
                        print('SKIP', cls.__name__, '(poll is False)'); continue
                    if hasattr(cls, 'draw_header'): cls.draw_header(fake, bpy.context)
                    cls.draw(fake, bpy.context)
                except Exception:
                    traceback.print_exc(); fail(f'{cls.__name__} draw raised'); continue
                for op in log['ops']:
                    if not op_exists(op): fail(f'{cls.__name__} draws unknown operator {op}')
                for p in log['bad_props']: fail(f'{cls.__name__} draws missing property {p}')
                all_ops += log['ops']
                print(f'OK {cls.__name__}: {len(log["ops"])} buttons', flush=True)
        for op in arg_list('--absent'):
            if op_exists(op) or op in all_ops: fail(f'{op} still exists')
            else: print('OK absent', op)
        for op in arg_list('--present'):
            if not op_exists(op): fail(f'{op} missing')
            else: print('OK present', op)
    except Exception:
        traceback.print_exc(); fail('check raised')
    finish()

bpy.app.timers.register(lambda: (run(), None)[1], first_interval=1.0)
