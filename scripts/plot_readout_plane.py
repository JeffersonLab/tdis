"""Shared TDIS pad geometry in mm; NumPy only until a renderer is called.

Examples from another script in this directory:
    from plot_readout_plane import pad_polygons, draw_pad_pattern, draw_readout_plane
    polygons = pad_polygons()                 # Ordered by ring * 122 + pad.
    outlines = draw_pad_pattern()             # Current ROOT pad; retain objects.
    cells = draw_readout_plane(ax, latest, norm)  # Matplotlib; 2562 latest TDCs.
"""

from array import array
import numpy as np

# Keep aligned with source/tdis/geometry/TdisGeometryHelper.hpp.
NUM_RINGS, PADS_PER_RING = 21, 122
PLANE_Z_MM = [-249.935, -150.065, -149.935, -50.065, -49.935,
              49.935, 50.065, 149.935, 150.065, 249.935]


def pad_polygons():
    """Return annular pad outlines with production centre angles and odd-ring stagger."""
    polygons = []
    pitch = 2 * np.pi / PADS_PER_RING
    for ring in range(NUM_RINGS):
        inner, outer = 50 + ring * 100 / NUM_RINGS, 50 + (ring + 1) * 100 / NUM_RINGS
        for pad in range(PADS_PER_RING):
            center = (pad + .5 * (ring % 2)) * pitch
            angles = np.linspace(center - pitch / 2, center + pitch / 2, 5)
            corners = np.concatenate([
                np.column_stack([outer * np.cos(angles), outer * np.sin(angles)]),
                np.column_stack([inner * np.cos(angles[::-1]), inner * np.sin(angles[::-1])])])
            polygons.append(np.vstack([corners, corners[0]]))
    return np.asarray(polygons)


def draw_pad_pattern():
    """Draw ROOT outlines in the current XY view; keep returned graphs until saving."""
    import ROOT

    # Preserve the fitted-event display's outline style and object ordering.
    outlines = []
    for corners in pad_polygons():
        outline = ROOT.TGraph(len(corners), array('d', corners[:, 0]), array('d', corners[:, 1]))
        outline.SetLineColor(ROOT.TColor.GetColor('#d5d5d5'))
        outline.SetLineWidth(1)
        outline.Draw('L SAME')
        outlines.append(outline)
    return outlines


def draw_readout_plane(ax, latest_tdc, norm):
    """Draw all pads and fill finite latest-TDC cells; empty cells use NaN or -inf."""
    from matplotlib.collections import PolyCollection

    # Mask unoccupied cells so they remain white, with the same outlines everywhere.
    cells = PolyCollection(pad_polygons(), edgecolors='#d5d5d5', linewidths=.25,
                           cmap='viridis', norm=norm)
    cells.set_array(np.ma.masked_invalid(latest_tdc))
    ax.add_collection(cells)
    ax.set(xlim=(-160, 160), ylim=(-160, 160), xlabel='x [mm]', ylabel='y [mm]')
    ax.set_aspect('equal')
    return cells
