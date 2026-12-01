import bpy, sys

if sys.platform == "win32":
    import ctypes
    u32 = ctypes.windll.user32
    def set_opacity(o):
        h = u32.GetActiveWindow()
        if h:
            s = u32.GetWindowLongW(h, -20)
            u32.SetWindowLongW(h, -20, s | 0x80000)
            u32.SetLayeredWindowAttributes(h, 0, int(o * 255), 2)
elif sys.platform == "darwin":
    import subprocess as sp
    def set_opacity(o):
        sp.run(["osascript", "-e", f'tell app "System Events" to if name of first app process whose frontmost is true is "Blender" then tell app "Blender" to set opacity of window 1 to {o}'], capture_output=True)
# ============ LINUX SUPPORT (OPTIONAL) ============
# Requires 'xdotool' and 'xprop' to be installed.
# Uncomment the block below to enable.
# elif sys.platform == "linux":
#     import subprocess as sp
#     def set_opacity(o):
#         r = sp.run(["xdotool", "getactivewindow"], capture_output=True, text=True)
#         if r.returncode == 0: sp.run(["xprop", "-id", r.stdout.strip(), "-f", "_NET_WM_WINDOW_OPACITY", "32c", "-set", "_NET_WM_WINDOW_OPACITY", str(int(o * 0xFFFFFFFF))])
# ==================================================
else:
    def set_opacity(o):
        pass

def upd_opacity(s, c):
    p = c.window_manager.window_opacity_props
    if p.opacity_enabled: set_opacity(s.window_opacity / 100)

def upd_enabled(s, c):
    p = c.window_manager.window_opacity_props
    set_opacity(p.window_opacity / 100 if p.opacity_enabled else 1)

class WinOpacityProps(bpy.types.PropertyGroup):
    window_opacity: bpy.props.FloatProperty(name="Opacity", default=100, min=10, max=100, step=100, precision=0, subtype='PERCENTAGE', update=upd_opacity)
    opacity_enabled: bpy.props.BoolProperty(name="Enable", default=True, update=upd_enabled)
    opacity_locked: bpy.props.BoolProperty(name="Lock", default=False)

class WINOPACITY_OT_toggle(bpy.types.Operator):
    bl_idname = "winopacity.toggle"
    bl_label = "Toggle Window Opacity"
    bl_description = "Toggle window opacity on/off"
    def execute(self, context):
        p = context.window_manager.window_opacity_props
        p.opacity_enabled = not p.opacity_enabled
        return {'FINISHED'}

def draw(s, c):
    if c.region.alignment == 'RIGHT':
        p = c.window_manager.window_opacity_props
        r = s.layout.row(align=True)
        r.separator(factor=1)
        r.prop(p, "opacity_enabled", text="", icon='GHOST_ENABLED' if p.opacity_enabled else 'GHOST_DISABLED', emboss=False)
        sub = r.row(align=True)
        sub.ui_units_x = 4.5
        sub.enabled = not p.opacity_locked and p.opacity_enabled
        sub.prop(p, "window_opacity", text="", slider=True)
        r.prop(p, "opacity_locked", text="", icon='LOCKED' if p.opacity_locked else 'UNLOCKED', emboss=False)

addon_keymaps = []
classes = [WinOpacityProps, WINOPACITY_OT_toggle]

def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.window_opacity_props = bpy.props.PointerProperty(type=WinOpacityProps)
    bpy.types.TOPBAR_HT_upper_bar.append(draw)
    addon = bpy.context.window_manager.keyconfigs.addon
    km = addon.keymaps.new(name="Window", space_type='EMPTY')
    kmi = km.keymap_items.new("winopacity.toggle", type='H', value='PRESS', ctrl=True, alt=True, shift=True)
    kmi.active = True
    addon_keymaps.append((km, kmi))

def unregister():
    set_opacity(1.0)
    bpy.types.TOPBAR_HT_upper_bar.remove(draw)
    del bpy.types.WindowManager.window_opacity_props
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    for km, kmi in addon_keymaps:
        km.keymap_items.remove(kmi)
    addon_keymaps.clear()