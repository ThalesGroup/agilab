"""Plotly projections shared by the simplex and latent-space page bundles."""
from __future__ import annotations


def simplex_vertices(count):
    """Place feature axes on a Fibonacci sphere, including both poles."""
    import numpy as np

    if count < 1:
        raise ValueError("Select at least one feature for the projection.")
    y = np.linspace(1.0, -1.0, count)
    radius = np.sqrt(1 - y * y)
    angle = np.pi * (3 - np.sqrt(5)) * np.arange(count)
    return np.column_stack((radius * np.cos(angle), y, radius * np.sin(angle)))


def plot_projection(ui, weights, labels, colors, name, image_format):
    """Project each row onto the labelled axes and keep the page's export options."""
    import numpy as np
    import pandas as pd
    import plotly.graph_objects as go

    vertices = simplex_vertices(weights.shape[1])
    points = weights.to_numpy(dtype=float) @ vertices
    marker = dict(size=3, opacity=1, color="blue")
    if colors is not None:
        if pd.api.types.is_bool_dtype(colors.dtype) or not pd.api.types.is_numeric_dtype(colors.dtype):
            values, _ = pd.factorize(colors, use_na_sentinel=False)
            scale = "Jet"
        else:
            values = colors.to_numpy(dtype=float, na_value=np.nan)
            scale = "Blues"
        if len(values) != len(points):
            raise ValueError("Each projected row needs a matching color value.")
        marker.update(color=values, colorscale=scale)
        if np.isfinite(values).any():
            marker.update(cmin=float(np.nanmin(values)), cmax=float(np.nanmax(values)))

    fig = go.Figure()
    fig.add_scatter3d(
        x=vertices[:, 0], y=vertices[:, 1], z=vertices[:, 2],
        mode="markers+text", text=[str(col) for col in weights.columns],
        textposition="top center", marker=dict(size=3, color="white"), hoverinfo="text",
    )
    fig.add_scatter3d(
        x=points[:, 0], y=points[:, 1], z=points[:, 2],
        mode="markers", marker=marker, text=labels, hoverinfo="text",
    )
    axis = dict(visible=False, range=[-1.2, 1.2])
    fig.update_layout(
        scene=dict(xaxis=axis, yaxis=axis, zaxis=axis, aspectmode="cube"),
        width=700, height=700, showlegend=False, margin=dict(l=0, r=0, t=0, b=0),
    )
    ui.plotly_chart(fig, config={"toImageButtonOptions": {
        "format": image_format, "filename": name, "width": 700, "height": 700, "scale": 1,
    }})
