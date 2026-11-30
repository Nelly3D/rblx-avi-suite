"""Studio Lighting preview.

Approximates Roblox Studio's default place lighting (ClockTime 14.5, Brightness 3,
grey Ambient/OutdoorAmbient, Future lighting) in the 3D Viewport so colours can be
judged before export. Turning it off puts back every setting it changed.

Everything the preview changes is recorded on the scene as JSON, so undo, autosave
and crashes stay recoverable: a file that is loaded with the record present is
restored immediately, and the preview is switched off before every save so a saved
file never contains it.
"""
import json
import math

import bpy
from mathutils import Vector

TAG = '_rbx_studio_preview'
STATE = '_rbx_studio_preview_state'
SUN_NAME = 'Roblox Studio Sun'
WORLD_NAME = 'Roblox Studio World'

# Studio default: ClockTime 14.5 at latitude 0 puts the sun 52.5 degrees up.
SUN_ELEVATION = math.radians(52.5)
# Sun comes from the avatar's front (-Y), turned toward its left side.
SUN_AZIMUTH = math.radians(35.0)
SUN_ANGLE = math.radians(1.0)
SUN_STRENGTH = 2.8
SUN_COLOUR = (1.0, 0.98, 0.95)
# Grey ambient plus sky fill, as linear RGB.
AMBIENT_COLOUR = (0.17, 0.175, 0.185)
SKY_COLOUR = (0.30, 0.55, 0.85)
VIEW_TRANSFORMS = ('Khronos PBR Neutral', 'Standard')

_views = {}           # in-memory copy of the viewport backup (UI data is not undone)
_resume_after_save = []


def _scene_state(scene):
    raw = scene.get(STATE) if scene else None
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return None


def active(scene):
    return _scene_state(scene) is not None


def _view3d_areas():
    for screen in bpy.data.screens:
        for index, area in enumerate(screen.areas):
            if area.type == 'VIEW_3D':
                yield f'{screen.name}\x1f{index}', area


def _redraw():
    wm = getattr(bpy.context, 'window_manager', None)
    for window in (wm.windows if wm else ()):
        for area in window.screen.areas:
            if area.type in {'VIEW_3D', 'PROPERTIES', 'OUTLINER'}:
                area.tag_redraw()


def _remove_preview_ids():
    for obj in [o for o in bpy.data.objects if o.get(TAG)]:
        data = obj.data
        bpy.data.objects.remove(obj)
        if data and data.users == 0:
            bpy.data.lights.remove(data)
    for light in [l for l in bpy.data.lights if l.get(TAG) and l.users == 0]:
        bpy.data.lights.remove(light)
    for world in [w for w in bpy.data.worlds if w.get(TAG)]:
        bpy.data.worlds.remove(world)


def _make_world():
    world = bpy.data.worlds.new(WORLD_NAME)
    world[TAG] = True
    world.use_fake_user = False
    tree = world.node_tree
    if tree is None:
        world.use_nodes = True
        tree = world.node_tree
    nodes = tree.nodes
    nodes.clear()
    output = nodes.new('ShaderNodeOutputWorld')
    light = nodes.new('ShaderNodeBackground')
    light.inputs['Color'].default_value = (*AMBIENT_COLOUR, 1.0)
    sky = nodes.new('ShaderNodeBackground')
    sky.inputs['Color'].default_value = (*SKY_COLOUR, 1.0)
    path = nodes.new('ShaderNodeLightPath')
    mix = nodes.new('ShaderNodeMixShader')
    tree.links.new(path.outputs['Is Camera Ray'], mix.inputs['Fac'])
    tree.links.new(light.outputs[0], mix.inputs[1])
    tree.links.new(sky.outputs[0], mix.inputs[2])
    tree.links.new(mix.outputs[0], output.inputs['Surface'])
    return world


def _make_sun(scene):
    data = bpy.data.lights.new(SUN_NAME, 'SUN')
    data[TAG] = True
    data.energy = SUN_STRENGTH
    data.color = SUN_COLOUR
    data.angle = SUN_ANGLE
    data.use_shadow = True
    obj = bpy.data.objects.new(SUN_NAME, data)
    obj[TAG] = True
    toward_sun = Vector((
        -math.sin(SUN_AZIMUTH) * math.cos(SUN_ELEVATION),
        -math.cos(SUN_AZIMUTH) * math.cos(SUN_ELEVATION),
        math.sin(SUN_ELEVATION),
    ))
    obj.rotation_mode = 'QUATERNION'
    obj.rotation_quaternion = toward_sun.to_track_quat('Z', 'Y')
    obj.hide_select = True
    scene.collection.objects.link(obj)
    return obj


def _settable(owner, name):
    return hasattr(owner, name) and not owner.bl_rna.properties[name].is_readonly


def enable(scene):
    """Turn the preview on for scene. Returns an error message or None."""
    if active(scene):
        return None
    _remove_preview_ids()
    view = scene.view_settings
    state = {
        'engine': scene.render.engine,
        'film_transparent': scene.render.film_transparent,
        'world': scene.world.name if scene.world else None,
        'view_transform': view.view_transform,
        'look': view.look,
        'exposure': view.exposure,
        'gamma': view.gamma,
        'use_curve_mapping': view.use_curve_mapping,
        'use_white_balance': getattr(view, 'use_white_balance', None),
        'hidden_lights': [],
        'views': {},
    }
    view_layer = bpy.context.view_layer if bpy.context.view_layer and bpy.context.scene == scene else scene.view_layers[0]
    for obj in scene.objects:
        if obj.type == 'LIGHT' and not obj.get(TAG):
            try:
                if not obj.hide_get(view_layer=view_layer):
                    obj.hide_set(True, view_layer=view_layer)
                    state['hidden_lights'].append([obj.name, view_layer.name])
            except RuntimeError:
                pass  # not in this view layer
    for key, area in _view3d_areas():
        shading = area.spaces.active.shading
        state['views'][key] = [shading.type, shading.use_scene_lights_render, shading.use_scene_world_render]
    _views.clear()
    _views.update(state['views'])

    scene.render.engine = 'BLENDER_EEVEE'
    scene.render.film_transparent = False
    scene.world = _make_world()
    _make_sun(scene)
    for name in VIEW_TRANSFORMS:
        try:
            view.view_transform = name
            break
        except TypeError:
            continue
    view.look = 'None'
    view.exposure = 0.0
    view.gamma = 1.0
    view.use_curve_mapping = False
    if state['use_white_balance'] is not None:
        view.use_white_balance = False
    scene[STATE] = json.dumps(state)
    for _key, area in _view3d_areas():
        shading = area.spaces.active.shading
        shading.use_scene_lights_render = True
        shading.use_scene_world_render = True
        shading.type = 'RENDERED'
    _redraw()
    return None


def _restore_views(views):
    for key, area in _view3d_areas():
        saved = views.get(key)
        if not saved:
            continue
        shading = area.spaces.active.shading
        shading.use_scene_lights_render = saved[1]
        shading.use_scene_world_render = saved[2]
        shading.type = saved[0]


def disable(scene):
    """Turn the preview off and put back everything it changed."""
    state = _scene_state(scene)
    if state is None:
        if _views:
            _restore_views(_views)
            _views.clear()
        _remove_preview_ids()
        return
    render, view = scene.render, scene.view_settings
    render.engine = state.get('engine', render.engine)
    render.film_transparent = state.get('film_transparent', render.film_transparent)
    world_name = state.get('world')
    scene.world = bpy.data.worlds.get(world_name) if world_name else None
    for name in ('view_transform', 'look', 'exposure', 'gamma', 'use_curve_mapping'):
        if name in state:
            try:
                setattr(view, name, state[name])
            except (TypeError, ValueError):
                pass
    if state.get('use_white_balance') is not None and hasattr(view, 'use_white_balance'):
        view.use_white_balance = state['use_white_balance']
    for name, layer_name in state.get('hidden_lights', ()):
        obj = bpy.data.objects.get(name)
        layer = scene.view_layers.get(layer_name)
        if obj and layer:
            try:
                obj.hide_set(False, view_layer=layer)
            except RuntimeError:
                pass
    _restore_views(state.get('views') or _views)
    _views.clear()
    del scene[STATE]
    _remove_preview_ids()
    _redraw()


def _all_active_scenes():
    return [scene for scene in bpy.data.scenes if active(scene)]


@bpy.app.handlers.persistent
def _before_save(*_args):
    _resume_after_save.clear()
    for scene in _all_active_scenes():
        disable(scene)
        _resume_after_save.append(scene.name)


@bpy.app.handlers.persistent
def _after_save(*_args):
    names = list(_resume_after_save)
    _resume_after_save.clear()
    for name in names:
        scene = bpy.data.scenes.get(name)
        if scene:
            enable(scene)


@bpy.app.handlers.persistent
def _after_load(*_args):
    # A file can only hold the preview if Blender stopped before turning it off
    # (crash, autosave). Put the user's settings back straight away.
    _views.clear()
    for scene in _all_active_scenes():
        disable(scene)
    if not _all_active_scenes():
        _remove_preview_ids()


@bpy.app.handlers.persistent
def _after_undo(*_args):
    # Undo can restore scene data from before or after the preview was turned on.
    # The scene record follows the data, so the viewports follow the record.
    scenes = _all_active_scenes()
    if scenes:
        for _key, area in _view3d_areas():
            area.spaces.active.shading.type = 'RENDERED'
    elif _views:
        _restore_views(_views)
        _views.clear()


class RBXSUITE_OT_studio_lighting(bpy.types.Operator):
    bl_idname = 'rbx_suite.studio_lighting'
    bl_label = 'Studio Lighting'
    bl_description = ('Preview the avatar under lighting close to Roblox Studio\'s default place. '
                      'Switches the viewport to Rendered (EEVEE). Click again to put your lights, '
                      'world, render engine and colour settings back')
    bl_options = {'REGISTER'}

    def execute(self, context):
        scene = context.scene
        if active(scene):
            disable(scene)
            return {'FINISHED'}
        error = enable(scene)
        if error:
            self.report({'WARNING'}, error)
            return {'CANCELLED'}
        return {'FINISHED'}


def draw(layout, context):
    on = active(context.scene)
    layout.operator(RBXSUITE_OT_studio_lighting.bl_idname, text='Studio Lighting',
                    icon='LIGHT_SUN', depress=on)


HANDLERS = (
    ('save_pre', _before_save),
    ('save_post', _after_save),
    ('load_post', _after_load),
    ('undo_post', _after_undo),
    ('redo_post', _after_undo),
)


def register():
    bpy.utils.register_class(RBXSUITE_OT_studio_lighting)
    for name, fn in HANDLERS:
        handlers = getattr(bpy.app.handlers, name)
        if fn not in handlers:
            handlers.append(fn)


def unregister():
    try:
        for scene in _all_active_scenes():
            disable(scene)
    except (AttributeError, RuntimeError):
        pass
    for name, fn in HANDLERS:
        handlers = getattr(bpy.app.handlers, name)
        if fn in handlers:
            handlers.remove(fn)
    if getattr(RBXSUITE_OT_studio_lighting, 'is_registered', False):
        bpy.utils.unregister_class(RBXSUITE_OT_studio_lighting)
