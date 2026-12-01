# See View: a fork of GhostView by JR3DFUL (https://github.com/JR3DFUL/ghostview)
# SPDX-License-Identifier: GPL-3.0-or-later
#
# GhostView made the whole Blender window semi-transparent.
# See View makes only the background of the 3D Viewport see-through:
# the 3D View theme background is switched to a "key" colour, and the
# Blender window is told (Windows LWA_COLORKEY) to render that colour as
# fully transparent. Menus, panels, the timeline, the Properties editor,
# and the objects drawn inside the viewport all stay opaque.

import bpy, sys

KEY_RGB = (1.0, 0.0, 1.0)  # display-space colour used as the transparency key
SUPPORTED = sys.platform == "win32"

if SUPPORTED:
    import ctypes
    u32 = ctypes.windll.user32
    GWL_EXSTYLE, WS_EX_LAYERED, LWA_COLORKEY = -20, 0x80000, 0x1

    def _colorref(rgb):
        r, g, b = (int(round(c * 255)) for c in rgb)
        return r | (g << 8) | (b << 16)

    def set_viewport_see_through(on):
        h = u32.GetActiveWindow()
        if not h:
            return
        s = u32.GetWindowLongW(h, GWL_EXSTYLE)
        if on:
            u32.SetWindowLongW(h, GWL_EXSTYLE, s | WS_EX_LAYERED)
            u32.SetLayeredWindowAttributes(h, _colorref(KEY_RGB), 255, LWA_COLORKEY)
        elif s & WS_EX_LAYERED:
            u32.SetLayeredWindowAttributes(h, 0, 255, 0x2)
            u32.SetWindowLongW(h, GWL_EXSTYLE, s & ~WS_EX_LAYERED)
else:
    # macOS / Linux have no per-colour window transparency that Blender
    # can reach from Python, so the effect is Windows only.
    def set_viewport_see_through(on):
        pass


# ---------------------------------------------------------------- theme

def _gradients():
    return bpy.context.preferences.themes[0].view_3d.space.gradients

def _is_key(col):
    return all(abs(a - b) < 1e-4 for a, b in zip(col, KEY_RGB))

def _addon_prefs():
    a = bpy.context.preferences.addons.get(__package__)
    return a.preferences if a else None

def apply_key_background():
    g, p = _gradients(), _addon_prefs()
    if p is not None and not p.has_saved and not _is_key(g.high_gradient):
        p.saved_type = g.background_type
        p.saved_color = tuple(g.high_gradient)
        p.has_saved = True
    g.background_type = 'SINGLE_COLOR'
    g.high_gradient = KEY_RGB

def restore_background():
    g, p = _gradients(), _addon_prefs()
    if p is not None and p.has_saved:
        g.background_type = p.saved_type
        g.high_gradient = p.saved_color
        p.has_saved = False
    elif _is_key(g.high_gradient):
        g.high_gradient = (0.188, 0.188, 0.188)  # Blender default


# ---------------------------------------------------------------- props

def set_enabled(on):
    if on:
        apply_key_background()
    else:
        restore_background()
    set_viewport_see_through(on)
    for w in bpy.context.window_manager.windows:
        for a in w.screen.areas:
            if a.type == 'VIEW_3D':
                a.tag_redraw()

def upd_enabled(s, c):
    set_enabled(s.see_through)

class SeeViewProps(bpy.types.PropertyGroup):
    see_through: bpy.props.BoolProperty(
        name="See-through Viewport",
        description="Make the 3D Viewport background transparent (Windows only)",
        default=False, update=upd_enabled)
    locked: bpy.props.BoolProperty(name="Lock", default=False)

class SeeViewPreferences(bpy.types.AddonPreferences):
    bl_idname = __package__
    # Original theme values, saved with user preferences so they can be
    # restored even if Blender quit while the effect was on.
    has_saved: bpy.props.BoolProperty(default=False)
    saved_type: bpy.props.StringProperty(default='SINGLE_COLOR')
    saved_color: bpy.props.FloatVectorProperty(size=3, subtype='COLOR_GAMMA', default=(0.188, 0.188, 0.188))

    def draw(self, context):
        col = self.layout.column()
        if not SUPPORTED:
            col.label(text="See-through viewport works on Windows only.", icon='ERROR')
        col.label(text="Clicks on the transparent background pass through to the window behind.", icon='INFO')
        col.label(text="Use Solid or Wireframe shading with the Theme background.", icon='INFO')

class SEEVIEW_OT_toggle(bpy.types.Operator):
    bl_idname = "seeview.toggle"
    bl_label = "Toggle See-through Viewport"
    bl_description = "Toggle the transparent 3D Viewport background on/off"
    def execute(self, context):
        p = context.window_manager.see_view_props
        if p.locked:
            self.report({'INFO'}, "See View is locked")
            return {'CANCELLED'}
        if not SUPPORTED:
            self.report({'WARNING'}, "See-through viewport works on Windows only")
        p.see_through = not p.see_through
        return {'FINISHED'}


# ---------------------------------------------------------------- UI

def draw_header(s, c):
    p = c.window_manager.see_view_props
    r = s.layout.row(align=True)
    r.separator(factor=1)
    sub = r.row(align=True)
    sub.enabled = not p.locked
    sub.prop(p, "see_through", text="", icon='GHOST_ENABLED' if p.see_through else 'GHOST_DISABLED', emboss=False)
    r.prop(p, "locked", text="", icon='LOCKED' if p.locked else 'UNLOCKED', emboss=False)
    if p.see_through:
        sh = c.space_data.shading
        if sh.type not in {'SOLID', 'WIREFRAME'} or sh.background_type != 'THEME':
            r.label(text="", icon='ERROR')


addon_keymaps = []
classes = [SeeViewProps, SeeViewPreferences, SEEVIEW_OT_toggle]

def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.see_view_props = bpy.props.PointerProperty(type=SeeViewProps)
    bpy.types.VIEW3D_HT_header.append(draw_header)
    # If Blender was closed while the effect was on, undo the theme change.
    if _is_key(_gradients().high_gradient):
        restore_background()
    kc = bpy.context.window_manager.keyconfigs.addon
    if kc:
        km = kc.keymaps.new(name="3D View", space_type='VIEW_3D')
        kmi = km.keymap_items.new("seeview.toggle", type='H', value='PRESS', ctrl=True, alt=True, shift=True)
        addon_keymaps.append((km, kmi))

def unregister():
    if _is_key(_gradients().high_gradient):
        restore_background()
    set_viewport_see_through(False)
    bpy.types.VIEW3D_HT_header.remove(draw_header)
    del bpy.types.WindowManager.see_view_props
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    for km, kmi in addon_keymaps:
        km.keymap_items.remove(kmi)
    addon_keymaps.clear()
