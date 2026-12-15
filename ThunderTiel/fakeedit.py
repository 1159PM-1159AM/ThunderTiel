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

_st = {"area": None, "edges": None, "verts": None, "sel": None, "co": None, "ed": None, "tris": None}
_handle = None


def can_show(obj):
    return obj is not None and obj.type == 'MESH' and 0 < len(obj.data.vertices) <= MAX_VERTS


def show(area, obj):
    """Start drawing obj as if in Edit Mode in this area. Returns False if it can't."""
    ev = None
    try:
        # the mesh as you see it (modifiers applied), read into a temporary copy that is freed below
        ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        me = ev.to_mesh()
        n, ne = len(me.vertices), len(me.edges)
        if not 0 < n <= MAX_VERTS:
            return False
        co = np.empty(n * 3, np.float32)
        no = np.empty(n * 3, np.float32)
        me.vertices.foreach_get("co", co)
        me.vertices.foreach_get("normal", no)
        ed = np.empty(ne * 2, np.int32)
        me.edges.foreach_get("vertices", ed)
        tris = np.empty(len(me.loop_triangles) * 3, np.int32)
        me.loop_triangles.foreach_get("vertices", tris)
        co, no, ed, tris = co.reshape(n, 3), no.reshape(n, 3), ed.reshape(ne, 2), tris.reshape(-1, 3)
        m = np.array(ev.matrix_world, np.float32)
        world = co @ m[:3, :3].T + m[:3, 3]
        wn = no @ m[:3, :3].T
        wn /= np.maximum(np.linalg.norm(wn, axis=1, keepdims=True), 1e-8)
        size = float(np.linalg.norm(world.max(0) - world.min(0))) or 1.0
        world = world + wn * (size * 0.0015)   # lift off the surface so the wires aren't hidden by it
        sh = gpu.shader.from_builtin('UNIFORM_COLOR')
        _st.update(area=area.as_pointer(), co=world, ed=ed, tris=tris,
                   edges=batch_for_shader(sh, 'LINES', {"pos": world}, indices=ed),
                   verts=batch_for_shader(sh, 'POINTS', {"pos": world}), sel=None)
        area.tag_redraw()
        return True
    except Exception as e:
        print("ThunderTiel Auto Pilot (edit look):", e)
        hide()
        return False
    finally:
        if ev is not None:
            try:
                ev.to_mesh_clear()
            except Exception:
                pass


def select_random(everything=False):
    """Pretend-click: light up a group of vertices with their edges and faces (orange),
    or everything, like pressing A."""
    co, ed, tris = _st["co"], _st["ed"], _st["tris"]
    if co is None or not len(co):
        return
    if everything:
        idx = np.arange(len(co))
    else:
        pick = random.randrange(len(co))
        d = np.linalg.norm(co - co[pick], axis=1)
        k = min(len(co), random.choice((1, 2, 4, 9, 25, 60, 150)))
        idx = np.argpartition(d, k - 1)[:k]
    mask = np.zeros(len(co), bool)
    mask[idx] = True
    sel_e = ed[mask[ed[:, 0]] & mask[ed[:, 1]]] if len(ed) else ed
    sel_t = tris[mask[tris].all(axis=1)] if len(tris) else tris
    sh = gpu.shader.from_builtin('UNIFORM_COLOR')
    _st["sel"] = (batch_for_shader(sh, 'POINTS', {"pos": co[idx]}),
                  batch_for_shader(sh, 'LINES', {"pos": co}, indices=sel_e) if len(sel_e) else None,
                  batch_for_shader(sh, 'TRIS', {"pos": co}, indices=sel_t) if len(sel_t) else None,
                  batch_for_shader(sh, 'POINTS', {"pos": co[idx[:1]]}))   # active vertex


def select_in_box(region, r3d, x0, y0, x1, y1):
    """Select the vertices whose screen position falls inside the dragged box (front-facing guess)."""
    co, ed, tris = _st["co"], _st["ed"], _st["tris"]
    if co is None or not len(co):
        return
    m = np.array(r3d.perspective_matrix, np.float32)
    h = np.c_[co, np.ones(len(co), np.float32)] @ m.T
    w = h[:, 3]
    ok = w > 1e-6
    sx = (h[:, 0] / np.where(ok, w, 1) * 0.5 + 0.5) * region.width
    sy = (h[:, 1] / np.where(ok, w, 1) * 0.5 + 0.5) * region.height
    x0, x1, y0, y1 = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
    mask = ok & (sx >= x0) & (sx <= x1) & (sy >= y0) & (sy <= y1)
    idx = np.nonzero(mask)[0]
    if not len(idx):
        _st["sel"] = None
        return
    sel_e = ed[mask[ed[:, 0]] & mask[ed[:, 1]]] if len(ed) else ed
    sel_t = tris[mask[tris].all(axis=1)] if len(tris) else tris
    sh = gpu.shader.from_builtin('UNIFORM_COLOR')
    _st["sel"] = (batch_for_shader(sh, 'POINTS', {"pos": co[idx]}),
                  batch_for_shader(sh, 'LINES', {"pos": co}, indices=sel_e) if len(sel_e) else None,
                  batch_for_shader(sh, 'TRIS', {"pos": co}, indices=sel_t) if len(sel_t) else None,
                  batch_for_shader(sh, 'POINTS', {"pos": co[idx[:1]]}))


def active():
    return _st["area"] is not None


def deselect():
    _st["sel"] = None


def hide():
    _st.update(area=None, edges=None, verts=None, sel=None, co=None, ed=None, tris=None)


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
        pts, lines, faces, active = _st["sel"]
        if faces is not None:
            sh.uniform_float("color", tuple(th.face_select))   # orange tint on selected faces
            gpu.state.depth_mask_set(False)
            faces.draw(sh)
            gpu.state.depth_mask_set(True)
        if lines is not None:
            sh.uniform_float("color", (*th.edge_select[:3], 1.0))
            gpu.state.line_width_set(2.0)
            lines.draw(sh)
            gpu.state.line_width_set(1.0)
        sh.uniform_float("color", (*th.vertex_select[:3], 1.0))
        pts.draw(sh)
        if len(_st["sel"]) > 3 and pts is not None:
            sh.uniform_float("color", (1.0, 1.0, 1.0, 1.0))   # active vertex is white
            active.draw(sh)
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
