#!/usr/bin/env hython
"""Verify Arnold USD MaterialX shaders and anisotropy connections in Houdini."""
import json
from pathlib import Path
import sys
import tempfile

import hou
from pxr import UsdShade

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "python"))
from automated_texture_builder.houdini.materials import build_materials

with tempfile.TemporaryDirectory() as directory:
    image = Path(directory) / "texture.ppm"
    image.write_bytes(b"P6\n2 2\n255\n" + bytes([128, 128, 255]) * 4)
    manifest = Path(directory) / "manifest.json"
    maps = {
        channel: {"path": str(image), "lookup_space": "Raw"}
        for channel in (
            "base_color", "specular_roughness", "specular_roughness_anisotropy",
            "specular_anisotropy_angle", "coat_roughness_anisotropy",
            "coat_anisotropy_angle", "normal", "coat_normal", "height",
        )
    }
    manifest.write_text(json.dumps({"texture_sets": [{"name": "Denim", "maps": maps}]}))
    for model in ("openpbr", "standard_surface"):
        for mode in ("auto", "repeat", "hex", "triplanar", "triplanar_breakup"):
            library = hou.node("/stage").createNode("materiallibrary")
            try:
                paths = build_materials(
                    library, manifest, profile="arnold", surface_model=model,
                    texture_mode=mode, detail_mode="bump", offset_per_instance=mode != "auto",
                )
                library.cook(force=True)
                assert not library.errors(), library.errors()
                stage = library.stage()
                material = UsdShade.Material(stage.GetPrimAtPath(paths["Denim"]))
                assert material.GetOutput("mtlx:surface").HasConnectedSource()
                builder = library.node("Denim")
                surface = builder.node("openpbr_surface" if model == "openpbr" else "standard_surface")
                assert surface.type().name() == "arnold::mtlx" + (
                    "openpbr_surface" if model == "openpbr" else "standard_surface"
                )
                for input_name in (
                    ("specular_roughness_anisotropy", "geometry_tangent",
                     "coat_roughness_anisotropy", "geometry_coat_tangent") if model == "openpbr"
                    else ("specular_anisotropy", "specular_rotation", "coat_anisotropy", "coat_rotation")
                ):
                    assert surface.inputs()[surface.inputIndex(input_name)] is not None
                if mode != "hex":
                    assert any(n.type().name() == "arnold::mtlximage" for n in builder.children())
                    assert builder.node("normal").type().name() == "arnold::mtlxnormal_map"
                shaders = [UsdShade.Shader(p) for p in stage.Traverse() if p.IsA(UsdShade.Shader)]
                ids = {s.GetIdAttr().Get() for s in shaders}
                expected_surface = "ARNOLD_ND_" + (
                    "openpbr_surface" if model == "openpbr" else "standard_surface"
                )
                assert expected_surface in ids, ids
                shader = next(s for s in shaders if s.GetIdAttr().Get() == expected_surface)
                for input_name in (
                    ("specular_roughness_anisotropy", "geometry_tangent") if model == "openpbr"
                    else ("specular_anisotropy", "specular_rotation")
                ):
                    assert shader.GetInput(input_name).HasConnectedSource(), input_name
                if mode != "hex":
                    assert {"ARNOLD_ND_image_color3", "ARNOLD_ND_normal_map"} <= ids, ids
                print("PASS", model, mode, len(shaders), "USD shaders")
            finally:
                library.destroy()
