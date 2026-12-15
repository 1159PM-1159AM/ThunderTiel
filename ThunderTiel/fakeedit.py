"""Fake Edit Mode for Auto Pilot.

Draws one mesh's edges and vertex dots in the theme's Edit Mode colours over
the 3D Viewport (POST_VIEW), with a few vertices "selected", as if the user had
pressed Tab. Mesh data is only read (foreach_get); the object never actually
enters Edit Mode, so nothing in the file changes and nothing goes on the undo
stack.
"""

import random
import bpy, gpu
import numpy as np
from gpu_extras.batch import batch_for_shader

MAX_VERTS = 150_000   # bigger meshes are skipped (too slow to read and draw)

_st = {"area": None, "edges": None, "verts": None, "sel": None, "co": None, "ed": None}
_handle = None


def can_show(obj):
    return obj is not None and obj.type == 'MESH' and 0 < len(obj.data.vertices) <= MAX_VERTS


def show(area, obj):
    """Start drawing obj as if in Edit Mode in this area. Returns False if it can't."""
    try:
        me = obj.data
        n, ne = len(me.vertices), len(me.edges)
        co = np.empty(n * 3, np.float32)
        no = np.empty(n * 3, np.float32)
        me.vertices.foreach_get("co", co)
        me.vertices.foreach_get("normal", no)
        ed = np.empty(ne * 2, np.int32)
        me.edges.foreach_get("vertices", ed)
        co, no, ed = co.reshape(n, 3), no.reshape(n, 3), ed.reshape(ne, 2)
        m = np.array(obj.matrix_world, np.float32)
        world = co @ m[:3, :3].T + m[:3, 3]
        wn = no @ m[:3, :3].T
        wn /= np.maximum(np.linalg.norm(wn, axis=1, keepdims=True), 1e-8)
        size = float(np.linalg.norm(world.max(0) - world.min(0))) or 1.0
        world = world + wn * (size * 0.0015)   # lift off the surface so the wires aren't hidden by it
        sh = gpu.shader.from_builtin('UNIFORM_COLOR')
        _st.update(area=area.as_pointer(), co=world, ed=ed,
                   edges=batch_for_shader(sh, 'LINES', {"pos": world}, indices=ed),
                   verts=batch_for_shader(sh, 'POINTS', {"pos": world}), sel=None)
        area.tag_redraw()
        return True
    except Exception as e:
        print("ThunderTiel Auto Pilot (edit look):", e)
        hide()
        return False


def select_random():
    """Pretend-click: light up a small group of vertices and the edges between them."""
    co, ed = _st["co"], _st["ed"]
    if co is None or not len(co):
        return
    pick = co[random.randrange(len(co))]
    d = np.linalg.norm(co - pick, axis=1)
    k = min(len(co), random.choice((1, 1, 4, 8, 16, 40)))
    idx = np.argpartition(d, k - 1)[:k]
    mask = np.zeros(len(co), bool)
    mask[idx] = True
    sel_e = ed[mask[ed[:, 0]] & mask[ed[:, 1]]] if len(ed) else ed
    sh = gpu.shader.from_builtin('UNIFORM_COLOR')
    _st["sel"] = (batch_for_shader(sh, 'POINTS', {"pos": co[idx]}),
                  batch_for_shader(sh, 'LINES', {"pos": co}, indices=sel_e) if len(sel_e) else None)


def hide():
    _st.update(area=None, edges=None, verts=None, sel=None, co=None, ed=None)


def _draw():
    a = bpy.context.area
    if a is None or a.as_pointer() != _st["area"] or _st["edges"] is None:
        return
    th = bpy.context.preferences.themes[0].view_3d
    sh = gpu.shader.from_builtin('UNIFORM_COLOR')
    gpu.state.depth_test_set('LESS_EQUAL')
    gpu.state.blend_set('ALPHA')
    gpu.state.line_width_set(1.0)
    sh.uniform_float("color", (*th.wire_edit[:3], 1.0))
    _st["edges"].draw(sh)
    gpu.state.point_size_set(max(3.0, th.vertex_size))
    sh.uniform_float("color", (*th.vertex[:3], 1.0))
    _st["verts"].draw(sh)
    if _st["sel"]:
        pts, lines = _st["sel"]
        if lines is not None:
            sh.uniform_float("color", (*th.edge_select[:3], 1.0))
            gpu.state.line_width_set(2.0)
            lines.draw(sh)
            gpu.state.line_width_set(1.0)
        sh.uniform_float("color", (*th.vertex_select[:3], 1.0))
        pts.draw(sh)
    gpu.state.point_size_set(1.0)
    gpu.state.blend_set('NONE')
    gpu.state.depth_test_set('NONE')


def register():
    global _handle
    if _handle is None:
        _handle = bpy.types.SpaceView3D.draw_handler_add(_draw, (), 'WINDOW', 'POST_VIEW')


def unregister():
    global _handle
    hide()
    if _handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_handle, 'WINDOW')
        _handle = None
