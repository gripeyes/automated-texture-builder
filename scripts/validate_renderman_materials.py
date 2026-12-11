#!/usr/bin/env hython
"""Validate the RenderMan Hydra subnet and Solaris material output."""

import json
from pathlib import Path
import sys
import tempfile

import hou
from pxr import UsdShade

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from automated_texture_builder.houdini.materials import build_materials


with tempfile.TemporaryDirectory() as directory:
    manifest = Path(directory) / "manifest.json"
    manifest.write_text(json.dumps({"texture_sets": [{
        "name": "test", "maps": {
            "base_color": {"path": "/tmp/base.tx", "color_space": "Raw"},
        },
    }]}))
    library = hou.node("/stage").createNode("materiallibrary")
    build_materials(library, manifest, profile="renderman")
    builder = library.node("test")
    assert builder.parm("tabmenumask").eval() == "risnet USD ^hmtlx* MaterialX collect parameter subnet null"
    assert builder.parm("shader_rendercontextname").eval() == "ri"
    assert builder.node("pxr_surface").type().name() == "pxrsurface::3.0"
    node = builder.createNode("pxrtexture::3.0", "manual_texture")
    assert node is not None
    material = UsdShade.Material.Get(library.stage(), "/materials/test")
    assert material.GetOutput("ri:surface").HasConnectedSource()
    assert not library.errors(), library.errors()
    print("Validated RenderMan Hydra menu, native nodes and ri:surface output.")
