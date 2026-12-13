from __future__ import annotations

import json
from pathlib import Path
import re

import hou
import voptoolutils

from automated_texture_builder.geometry_detail import geometry_detail_plan
from automated_texture_builder.matching import match_materials_to_paths, normalize_usd_root


OPENPBR_INPUTS = {
    "base_weight": ("base_weight", "float"),
    "base_color": ("base_color", "color3"),
    "base_diffuse_roughness": ("base_diffuse_roughness", "float"),
    "base_metalness": ("base_metalness", "float"),
    "specular_weight": ("specular_weight", "float"),
    "specular_color": ("specular_color", "color3"),
    "specular_roughness": ("specular_roughness", "float"),
    "specular_ior": ("specular_ior", "float"),
    "specular_roughness_anisotropy": ("specular_roughness_anisotropy", "float"),
    "transmission_weight": ("transmission_weight", "float"),
    "transmission_color": ("transmission_color", "color3"),
    "transmission_depth": ("transmission_depth", "float"),
    "transmission_scatter": ("transmission_scatter", "color3"),
    "transmission_scatter_anisotropy": ("transmission_scatter_anisotropy", "float"),
    "transmission_dispersion_scale": ("transmission_dispersion_scale", "float"),
    "transmission_dispersion_abbe_number": ("transmission_dispersion_abbe_number", "float"),
    "translucency_weight": ("subsurface_weight", "float"),
    "translucency_color": ("subsurface_color", "color3"),
    "subsurface_weight": ("subsurface_weight", "float"),
    "subsurface_color": ("subsurface_color", "color3"),
    "subsurface_radius": ("subsurface_radius", "float"),
    "subsurface_radius_scale": ("subsurface_radius_scale", "color3"),
    "subsurface_scatter_anisotropy": ("subsurface_scatter_anisotropy", "float"),
    "fuzz_weight": ("fuzz_weight", "float"),
    "fuzz_color": ("fuzz_color", "color3"),
    "fuzz_roughness": ("fuzz_roughness", "float"),
    "coat_weight": ("coat_weight", "float"),
    "coat_color": ("coat_color", "color3"),
    "coat_roughness": ("coat_roughness", "float"),
    "coat_roughness_anisotropy": ("coat_roughness_anisotropy", "float"),
    "coat_ior": ("coat_ior", "float"),
    "coat_darkening": ("coat_darkening", "float"),
    "thin_film_weight": ("thin_film_weight", "float"),
    "thin_film_thickness": ("thin_film_thickness", "float"),
    "thin_film_ior": ("thin_film_ior", "float"),
    "emission_luminance": ("emission_luminance", "float"),
    "emission_color": ("emission_color", "color3"),
    "opacity": ("geometry_opacity", "float"),
}

STANDARD_INPUTS = {
    **{key: value for key, value in OPENPBR_INPUTS.items() if key not in {
        "base_weight", "base_diffuse_roughness", "base_metalness", "specular_weight",
        "specular_ior", "specular_roughness_anisotropy", "transmission_weight",
        "transmission_dispersion_scale", "transmission_dispersion_abbe_number",
        "translucency_weight", "translucency_color",
        "subsurface_weight", "subsurface_radius_scale", "subsurface_scatter_anisotropy",
        "fuzz_weight", "fuzz_color", "fuzz_roughness", "coat_weight",
        "coat_roughness_anisotropy", "coat_ior", "coat_darkening", "thin_film_weight",
        "emission_luminance", "opacity",
    }},
    "base_weight": ("base", "float"),
    "base_diffuse_roughness": ("diffuse_roughness", "float"),
    "base_metalness": ("metalness", "float"),
    "specular_weight": ("specular", "float"),
    "specular_ior": ("specular_IOR", "float"),
    "specular_roughness_anisotropy": ("specular_anisotropy", "float"),
    "specular_anisotropy_angle": ("specular_rotation", "float"),
    "transmission_weight": ("transmission", "float"),
    "transmission_dispersion_scale": ("transmission_dispersion", "float"),
    "translucency_weight": ("subsurface", "float"),
    "translucency_color": ("subsurface_color", "color3"),
    "subsurface_weight": ("subsurface", "float"),
    "subsurface_radius": ("subsurface_scale", "float"),
    "subsurface_radius_scale": ("subsurface_radius", "color3"),
    "subsurface_scatter_anisotropy": ("subsurface_anisotropy", "float"),
    "fuzz_weight": ("sheen", "float"),
    "fuzz_color": ("sheen_color", "color3"),
    "fuzz_roughness": ("sheen_roughness", "float"),
    "coat_weight": ("coat", "float"),
    "coat_roughness_anisotropy": ("coat_anisotropy", "float"),
    "coat_anisotropy_angle": ("coat_rotation", "float"),
    "coat_ior": ("coat_IOR", "float"),
    "thin_film_thickness": ("thin_film_thickness", "float"),
    "thin_film_ior": ("thin_film_IOR", "float"),
    "emission_luminance": ("emission", "float"),
    "opacity": ("opacity", "color3"),
}


def safe_name(value: str) -> str:
    value = re.sub(r"[^A-Za-z0-9_]+", "_", value).strip("_")
    return value or "material"


def _input_index(node: hou.Node, name: str) -> int:
    try:
        return node.inputNames().index(name)
    except ValueError as exc:
        raise RuntimeError(f"{node.type().name()} has no input named {name}") from exc


def _connect(target: hou.Node, target_name: str, source: hou.Node) -> None:
    target.setInput(_input_index(target, target_name), source, 0)


def _connect_output(target: hou.Node, target_name: str, source: hou.Node, output_name: str) -> None:
    target.setInput(
        _input_index(target, target_name), source,
        source.outputNames().index(output_name),
    )


def _make_builder(library: hou.Node, name: str, profile: str) -> hou.Node:
    if profile == "karma":
        mask = voptoolutils.KARMAMTLX_TAB_MASK
        label, context = "Karma Material Builder", "kma"
    elif profile == "arnold":
        mask = "ArnoldMaterialX " + voptoolutils.MTLX_TAB_MASK
        label, context = "USD MaterialX Builder (Arnold)", "mtlx"
    else:
        mask = voptoolutils.MTLX_TAB_MASK
        label, context = "USD MaterialX Builder", "mtlx"
    builder = voptoolutils._setupMtlXBuilderSubnet(
        destination_node=library, name=name, mask=mask,
        folder_label=label, render_context=context,
    )
    builder.setName(name, unique_name=True)
    builder.setUserData("automated_texture_builder", "1")
    builder.setMaterialFlag(True)
    return builder


def _uv_node(builder: hou.Node, uv_primvar: str) -> hou.Node:
    if uv_primvar == "st":
        uv = builder.createNode("mtlxtexcoord", "uv_st")
    else:
        uv = builder.createNode("mtlxgeompropvalue", "uv_" + safe_name(uv_primvar))
        uv.parm("signature").set("vector2")
        uv.parm("geomprop").set(uv_primvar)
    uv.setPosition(hou.Vector2(-7.0, 1.0))
    return uv


def _append_float_control(
    templates: list[hou.ParmTemplate], name: str, label: str, default: float,
    minimum: float, maximum: float,
) -> None:
    templates.append(hou.FloatParmTemplate(
        name, label, 1, default_value=(default,), min=minimum, max=maximum,
    ))


def _append_int_control(
    templates: list[hou.ParmTemplate], name: str, label: str, default: int,
    minimum: int, maximum: int,
) -> None:
    templates.append(hou.IntParmTemplate(
        name, label, 1, default_value=(default,), min=minimum, max=maximum,
    ))


def _append_toggle_control(
    templates: list[hou.ParmTemplate], name: str, label: str, default: bool,
) -> None:
    templates.append(hou.ToggleParmTemplate(name, label, default_value=default))


def _add_texture_controls(
    builder: hou.Node, texture_mode: str, native_arnold: bool = False,
    native_moonray: bool = False,
    offset_per_instance: bool = False, instance_offset_scale: float = 1.0,
) -> None:
    """Create one visible control node that drives every generated texture lookup."""
    controls: list[hou.ParmTemplate] = []
    if native_moonray and texture_mode in {"hex", "triplanar", "triplanar_breakup"}:
        _append_float_control(controls, "atb_projection_scale", "Projection Scale", 1.0, 0.001, 100.0)
        _append_float_control(controls, "atb_projection_blend", "Projection Blend", 0.5, 0.0, 1.0)
        if texture_mode in {"hex", "triplanar_breakup"}:
            _append_int_control(controls, "atb_random_seed", "Random Seed", 8241, 0, 2147483647)
            _append_toggle_control(controls, "atb_random_rotation", "Random Rotation", True)
            _append_toggle_control(controls, "atb_random_flip", "Random Flip", True)
            _append_toggle_control(controls, "atb_random_offset", "Random Offset", True)
    elif texture_mode in {"triplanar", "triplanar_breakup"}:
        _append_float_control(controls, "atb_projection_scale", "Projection Scale", 1.0, 0.001, 100.0)
        _append_float_control(controls, "atb_projection_blend", "Projection Blend", 1.0, 0.0, 1.0)
        if texture_mode == "triplanar_breakup":
            if native_arnold:
                _append_float_control(controls, "atb_cell_rotation", "Cell Rotation", 1.0, 0.0, 1.0)
                _append_float_control(controls, "atb_cell_blend", "Cell Blend", 0.1, 0.0, 1.0)
            else:
                _append_float_control(controls, "atb_breakup_frequency", "Breakup Frequency", 1.0, 0.001, 100.0)
                _append_float_control(controls, "atb_breakup_amount", "Breakup Amount", 0.15, 0.0, 10.0)
    elif texture_mode == "hex":
        _append_float_control(controls, "atb_pattern_tiling", "Pattern Tiling", 1.0, 0.001, 100.0)
        _append_float_control(controls, "atb_random_rotation", "Random Rotation", 1.0, 0.0, 1.0)
        _append_float_control(controls, "atb_rotation_min", "Rotation Minimum", 0.0, -360.0, 360.0)
        _append_float_control(controls, "atb_rotation_max", "Rotation Maximum", 360.0, -360.0, 360.0)
        _append_float_control(controls, "atb_random_scale", "Random Scale", 1.0, 0.0, 1.0)
        _append_float_control(controls, "atb_scale_min", "Scale Minimum", 0.5, 0.001, 10.0)
        _append_float_control(controls, "atb_scale_max", "Scale Maximum", 2.0, 0.001, 10.0)
        _append_float_control(controls, "atb_random_offset", "Random Offset", 1.0, 0.0, 1.0)
        _append_float_control(controls, "atb_offset_min", "Offset Minimum", 0.0, -10.0, 10.0)
        _append_float_control(controls, "atb_offset_max", "Offset Maximum", 1.0, -10.0, 10.0)
        _append_float_control(controls, "atb_pattern_falloff", "Pattern Falloff", 0.5, 0.0, 1.0)
        _append_float_control(controls, "atb_pattern_contrast", "Pattern Contrast", 0.5, 0.0, 1.0)
    if offset_per_instance and texture_mode in {
        "repeat", "hex", "triplanar", "triplanar_breakup",
    }:
        _append_float_control(
            controls, "atb_instance_offset_scale", "Per-Instance Offset Scale",
            instance_offset_scale, 0.0, 100.0,
        )
    if not controls:
        return
    control = builder.createNode("null", "texture_controls")
    control.setComment(
        "UNIVERSAL TEXTURE CONTROLS\n"
        "Shared artist controls. Every compatible texture lookup in this material "
        "references these values. This UI-only node is not part of the MaterialX graph."
    )
    control.setGenericFlag(hou.nodeFlag.DisplayComment, True)
    control.setColor(hou.Color((0.25, 0.55, 0.75)))
    control.setPosition(hou.Vector2(-7.0, 4.0))
    group = control.parmTemplateGroup()
    group.append(hou.FolderParmTemplate(
        "atb_texture_controls", "Texture Controls", tuple(controls),
    ))
    control.setParmTemplateGroup(group)


def _reference(parm: hou.Parm | None, parent_parm: str) -> None:
    if parm is not None:
        parm.setExpression(f'ch("../texture_controls/{parent_parm}")')


def _apply_hex_controls(node: hou.Node) -> None:
    """Drive every standard MaterialX hex lookup from the material controls."""
    for parm_name, control_name in (
        ("tilingx", "atb_pattern_tiling"),
        ("tilingy", "atb_pattern_tiling"),
        ("rotation", "atb_random_rotation"),
        ("rotationrangex", "atb_rotation_min"),
        ("rotationrangey", "atb_rotation_max"),
        ("scale", "atb_random_scale"),
        ("scalerangex", "atb_scale_min"),
        ("scalerangey", "atb_scale_max"),
        ("offset", "atb_random_offset"),
        ("offsetrangex", "atb_offset_min"),
        ("offsetrangey", "atb_offset_max"),
        ("falloff", "atb_pattern_falloff"),
        ("falloffcontrast", "atb_pattern_contrast"),
    ):
        _reference(node.parm(parm_name), control_name)


def _instance_offset_vector3(parent: hou.Node, primvar: str) -> hou.Node:
    """Read and scale one renderer-neutral vector3 USD primvar."""
    result = parent.node("instance_offset_scaled")
    if result is not None:
        return result
    value = parent.createNode("mtlxgeompropvalue", "instance_offset")
    value.parm("signature").set("vector3")
    value.parm("geomprop").set(primvar)
    # Missing primvars use MaterialX's zero default and preserve the old look.
    result = parent.createNode("mtlxmultiply", "instance_offset_scaled")
    result.parm("signature").set("vector3FA")
    _connect(result, "in1", value)
    _reference(result.parm("in2"), "atb_instance_offset_scale")
    return result


def _add_instance_offset_2d(
    parent: hou.Node, coordinates: hou.Node, primvar: str,
) -> hou.Node:
    """Add the XY components of the shared vector3 offset to UV coordinates."""
    xy = parent.createNode("mtlxconvert", "instance_offset_xy")
    xy.parm("signature").set("vector3vector2")
    _connect(xy, "in", _instance_offset_vector3(parent, primvar))
    result = parent.createNode("mtlxadd", "uv_instance_offset")
    result.parm("signature").set("vector2")
    _connect(result, "in1", coordinates)
    _connect(result, "in2", xy)
    return result


def _triplanar_position(
    parent: hou.Node, breakup: bool, instance_offset_primvar: str = "",
) -> hou.Node:
    """Build one renderer-neutral MaterialX position graph shared by all maps."""
    result = parent.node("triplanar_position_output")
    if result is not None:
        return result
    position = parent.createNode("mtlxposition", "triplanar_position")
    position.parm("space").set("object")
    scaled = parent.createNode("mtlxmultiply", "triplanar_position_scaled")
    scaled.parm("signature").set("vector3FA")
    _connect(scaled, "in1", position)
    _reference(scaled.parm("in2"), "atb_projection_scale")
    result = scaled
    if instance_offset_primvar:
        offset_position = parent.createNode("mtlxadd", "triplanar_position_offset")
        offset_position.parm("signature").set("vector3")
        _connect(offset_position, "in1", scaled)
        _connect(
            offset_position, "in2",
            _instance_offset_vector3(parent, instance_offset_primvar),
        )
        result = offset_position
    base_position = result
    if breakup:
        frequency = parent.createNode("mtlxmultiply", "breakup_frequency")
        frequency.parm("signature").set("vector3FA")
        _connect(frequency, "in1", result)
        _reference(frequency.parm("in2"), "atb_breakup_frequency")
        noise = parent.createNode("mtlxnoise3d", "breakup_noise")
        noise.parm("signature").set("vector3")
        _connect(noise, "position", frequency)
        amount = parent.createNode("mtlxmultiply", "breakup_amount")
        amount.parm("signature").set("vector3FA")
        _connect(amount, "in1", noise)
        _reference(amount.parm("in2"), "atb_breakup_amount")
        result = parent.createNode("mtlxadd", "triplanar_position_output")
        result.parm("signature").set("vector3")
        _connect(result, "in1", base_position)
        _connect(result, "in2", amount)
    else:
        result.setName("triplanar_position_output", unique_name=False)
    return result


def _image(
    parent: hou.Node, name: str, path: str, signature: str,
    uv: hou.Node, texture_mode: str, lookup_space: str = "Raw",
    uv_transform: hou.Node | None = None, profile: str = "generic",
    instance_offset_primvar: str = "",
) -> hou.Node:
    if profile == "arnold" and texture_mode != "hex":
        image = parent.createNode("arnold::mtlximage", name + "_image")
        image.parm("filename").set(path)
        image.parm("color_space").set(lookup_space)
        if texture_mode not in {"triplanar", "triplanar_breakup"}:
            _connect(image, "uvcoords", uv_transform or uv)
        else:
            projection = parent.createNode("arnold::mtlxtriplanar", name + "_projection")
            _connect(projection, "input", image)
            projection.parm("coord_space").set(1)  # object
            for axis in "xyz":
                _reference(projection.parm("scale" + axis), "atb_projection_scale")
            _reference(projection.parm("blend"), "atb_projection_blend")
            projection.parm("cell").set(texture_mode == "triplanar_breakup")
            if texture_mode == "triplanar_breakup":
                _reference(projection.parm("cell_rotate"), "atb_cell_rotation")
                _reference(projection.parm("cell_blend"), "atb_cell_blend")
            if instance_offset_primvar:
                _connect(projection, "offset", _instance_offset_vector3(parent, instance_offset_primvar))
            image = projection
        # Arnold's MaterialX image returns color3; explicitly select red for
        # data maps and convert vector maps before connecting typed inputs.
        if signature == "float":
            result = parent.createNode("mtlxseparate3c", name)
            _connect(result, "in", image)
            return result
        if signature == "vector3":
            result = parent.createNode("mtlxconvert", name)
            result.parm("signature").set("color3vector3")
            _connect(result, "in", image)
            return result
        image.setName(name, unique_name=True)
        return image
    if texture_mode in {"triplanar", "triplanar_breakup"}:
        breakup = texture_mode == "triplanar_breakup"
        if profile in {"generic", "karma", "arnold"}:
            projection = parent.createNode("mtlxtriplanarprojection", name + "_projection")
            projection.parm("signature").set(signature)
            for axis in "xyz":
                projection.parm("file" + axis).set(path)
                colorspace = projection.parm("file" + axis + "colorspace")
                if colorspace is not None:
                    colorspace.set(lookup_space)
            _connect(
                projection, "position",
                _triplanar_position(parent, breakup, instance_offset_primvar),
            )
            _reference(projection.parm("blend"), "atb_projection_blend")
            # Do not connect the normal input. Its standard Nobject default is
            # portable; an explicit MtlX Normal breaks Arnold's translation.
            return projection
        raise RuntimeError(
            "This material profile has no compatible triplanar implementation."
        )
    if texture_mode == "hex":
        source_name = name if signature == "color3" else name + "_hex_source"
        source = parent.createNode("mtlxhextiledimage", source_name)
        source.parm("file").set(path)
        if source.parm("filecolorspace"):
            source.parm("filecolorspace").set(lookup_space)
        _connect(source, "texcoord", uv_transform or uv)
        _apply_hex_controls(source)
        if signature == "float":
            channel = parent.createNode("mtlxseparate3c", name)
            _connect(channel, "in", source)
            return channel
        if signature == "vector3":
            converted = parent.createNode("mtlxconvert", name)
            converted.parm("signature").set("color3vector3")
            _connect(converted, "in", source)
            return converted
        return source
    node = parent.createNode("mtlximage", name)
    node.parm("signature").set(signature)
    node.parm("file").set(path)
    if node.parm("filecolorspace"):
        node.parm("filecolorspace").set(lookup_space)
    _connect(node, "texcoord", uv_transform if texture_mode == "repeat" and uv_transform else uv)
    if texture_mode == "repeat":
        node.parm("uaddressmode").set("periodic")
        node.parm("vaddressmode").set("periodic")
    return node


def _normal_texture(
    parent: hou.Node, name: str, path: str, uv: hou.Node,
    texture_mode: str, uv_transform: hou.Node | None, profile: str = "generic",
    instance_offset_primvar: str = "",
) -> hou.Node:
    """Create a normal lookup appropriate for ordinary or hex-broken UV tiling."""
    if profile == "arnold" and texture_mode != "hex":
        image = _image(
            parent, name + "_image", path, "vector3", uv,
            texture_mode, "Raw", uv_transform, profile, instance_offset_primvar,
        )
        normal = parent.createNode("arnold::mtlxnormal_map", name)
        normal.parm("color_to_signed").set(1)
        normal.parm("tangent_space").set(1)
        _connect(normal, "input", image)
        return normal
    if texture_mode == "hex":
        normal = parent.createNode("mtlxhextilednormalmap", name)
        normal.parm("file").set(path)
        if normal.parm("filecolorspace"):
            normal.parm("filecolorspace").set("Raw")
        _connect(normal, "texcoord", uv_transform or uv)
        _apply_hex_controls(normal)
        return normal
    if texture_mode in {"triplanar", "triplanar_breakup"}:
        image = _image(
            parent, name, path, "vector3", uv, texture_mode,
            "Raw", uv_transform, profile, instance_offset_primvar,
        )
        normal = parent.createNode("mtlxnormalmap", name + "_normalmap")
        _connect(normal, "in", image)
        return normal
    image = _image(
        parent, name + "_image", path, "vector3", uv,
        texture_mode, "Raw", uv_transform, profile,
    )
    normal = parent.createNode("mtlxnormalmap", name)
    _connect(normal, "in", image)
    return normal


def _uv_transform_node(
    builder: hou.Node, uv: hou.Node, instance_offset_primvar: str = "",
) -> hou.Node:
    """One shared USD-compatible 2D transform for all UV-tiled image maps."""
    transform = builder.createNode("mtlxUsdTransform2d", "uv_transform2d")
    _connect(transform, "in", uv)
    transform.parm("scalex").set(1.0)
    transform.parm("scaley").set(1.0)
    transform.parm("rotation").set(0.0)
    transform.parm("translationx").set(0.0)
    transform.parm("translationy").set(0.0)
    transform.setPosition(hou.Vector2(-7.0, -0.5))
    if instance_offset_primvar:
        return _add_instance_offset_2d(builder, transform, instance_offset_primvar)
    return transform


def _angle_to_tangent(builder: hou.Node, angle: hou.Node, name: str) -> hou.Node:
    """Convert Painter's normalized anisotropy angle into a tangent vector."""
    radians = builder.createNode("mtlxmultiply", name + "_radians")
    radians.parm("signature").set("float")
    radians.parm("in2").set(6.283185307179586)
    _connect(radians, "in1", angle)
    cosine = builder.createNode("mtlxcos", name + "_cos")
    sine = builder.createNode("mtlxsin", name + "_sin")
    _connect(cosine, "in", radians)
    _connect(sine, "in", radians)
    tangent = builder.createNode("mtlxtangent", name + "_basis_u")
    bitangent = builder.createNode("mtlxbitangent", name + "_basis_v")
    tangent_weighted = builder.createNode("mtlxmultiply", name + "_tangent_u")
    tangent_weighted.parm("signature").set("vector3FA")
    _connect(tangent_weighted, "in1", tangent)
    _connect(tangent_weighted, "in2", cosine)
    bitangent_weighted = builder.createNode("mtlxmultiply", name + "_tangent_v")
    bitangent_weighted.parm("signature").set("vector3FA")
    _connect(bitangent_weighted, "in1", bitangent)
    _connect(bitangent_weighted, "in2", sine)
    result = builder.createNode("mtlxadd", name + "_tangent")
    result.parm("signature").set("vector3")
    _connect(result, "in1", tangent_weighted)
    _connect(result, "in2", bitangent_weighted)
    return result


def clear_generated(library: hou.Node) -> None:
    for child in list(library.children()):
        if child.userData("automated_texture_builder") == "1":
            child.destroy()


def _publish_library(library: hou.Node, material_paths: dict[str, str]) -> dict[str, str]:
    # Keep the original texture-set names for assignment-only refreshes. Node
    # names are sanitized and are not always sufficient to reconstruct them.
    library.setUserData(
        "automated_texture_builder_material_paths",
        json.dumps(material_paths, sort_keys=True),
    )
    count = library.parm("materials")
    if count is not None:
        count.set(len(material_paths))
        for index, set_name in enumerate(sorted(material_paths), 1):
            node_name = material_paths[set_name].rsplit("/", 1)[-1]
            for parm_name, value in (
                (f"enable{index}", 1), (f"matflag{index}", 0),
                (f"matnode{index}", node_name), (f"matpath{index}", node_name),
                (f"assign{index}", 0), (f"geopath{index}", ""),
            ):
                parm = library.parm(parm_name)
                if parm is not None:
                    parm.set(value)
    library.layoutChildren()
    return material_paths


def _arnold_instance_offset(builder: hou.Node, primvar: str) -> hou.Node:
    result = builder.node("instance_offset_scaled")
    if result is not None:
        return result
    value = builder.createNode("arnold::user_data_rgb", "instance_offset")
    value.parm("attribute").set(primvar)
    result = builder.createNode("arnold::multiply", "instance_offset_scaled")
    _connect_output(result, "input1", value, "rgb")
    for component in "rgb":
        _reference(result.parm("input2" + component), "atb_instance_offset_scale")
    return result


def _arnold_offset_uv(builder: hou.Node, primvar: str) -> hou.Node:
    result = builder.node("uv_instance_offset")
    if result is not None:
        return result
    uv = builder.createNode("arnold::user_data_rgb", "uv_st")
    uv.parm("attribute").set("st")
    result = builder.createNode("arnold::add", "uv_instance_offset")
    _connect_output(result, "input1", uv, "rgb")
    _connect_output(result, "input2", _arnold_instance_offset(builder, primvar), "rgb")
    return result


def _arnold_image(
    builder: hou.Node, name: str, item: dict, texture_mode: str,
    instance_offset_primvar: str = "",
) -> hou.Node:
    image = builder.createNode("arnold::image", name)
    image.parm("filename").set(item["path"])
    image.parm("color_space").set(item.get("lookup_space", "Raw"))
    if texture_mode == "repeat":
        image.parm("swrap").set("periodic")
        image.parm("twrap").set("periodic")
        if instance_offset_primvar:
            _connect_output(
                image, "uvcoords",
                _arnold_offset_uv(builder, instance_offset_primvar), "rgb",
            )
    if texture_mode not in {"triplanar", "triplanar_breakup"}:
        return image
    projection = builder.createNode("arnold::triplanar", name + "_triplanar")
    _connect_output(projection, "input", image, "rgba")
    projection.parm("coord_space").set("object")
    if instance_offset_primvar:
        _connect_output(
            projection, "offset",
            _arnold_instance_offset(builder, instance_offset_primvar), "rgb",
        )
    for axis in "xyz":
        _reference(projection.parm("scale" + axis), "atb_projection_scale")
    _reference(projection.parm("blend"), "atb_projection_blend")
    breakup = texture_mode == "triplanar_breakup"
    projection.parm("cell").set(1 if breakup else 0)
    if breakup:
        _reference(projection.parm("cell_rotate"), "atb_cell_rotation")
        _reference(projection.parm("cell_blend"), "atb_cell_blend")
    return projection


def _arnold_texture_output(texture_mode: str, output_name: str) -> str:
    """Translate Image outputs to Arnold Triplanar outputs."""
    if texture_mode in {"triplanar", "triplanar_breakup"} and output_name == "rgba":
        return "rgb"
    return output_name


def _build_arnold_native(
    library: hou.Node, data: dict, texture_mode: str,
    height_scale: float, height_zero: float, detail_mode: str, bump_scale: float,
    offset_per_instance: bool = False,
    instance_offset_primvar: str = "atb_instance_offset",
    instance_offset_scale: float = 1.0,
) -> dict[str, str]:
    clear_generated(library)
    material_paths: dict[str, str] = {}
    mapping = {
        "base_weight": ("base", "r"),
        "base_color": ("base_color", "rgba"),
        "base_diffuse_roughness": ("diffuse_roughness", "r"),
        "base_metalness": ("metalness", "r"),
        "specular_weight": ("specular", "r"),
        "specular_color": ("specular_color", "rgba"),
        "specular_roughness": ("specular_roughness", "r"),
        "specular_ior": ("specular_IOR", "r"),
        "specular_roughness_anisotropy": ("specular_anisotropy", "r"),
        "specular_anisotropy_angle": ("specular_rotation", "r"),
        "transmission_weight": ("transmission", "r"),
        "transmission_color": ("transmission_color", "rgba"),
        "transmission_depth": ("transmission_depth", "r"),
        "transmission_scatter": ("transmission_scatter", "rgba"),
        "transmission_scatter_anisotropy": ("transmission_scatter_anisotropy", "r"),
        "transmission_dispersion_scale": ("transmission_dispersion", "r"),
        "translucency_weight": ("subsurface", "r"),
        "translucency_color": ("subsurface_color", "rgba"),
        "subsurface_weight": ("subsurface", "r"),
        "subsurface_color": ("subsurface_color", "rgba"),
        "subsurface_radius": ("subsurface_scale", "r"),
        "subsurface_radius_scale": ("subsurface_radius", "rgba"),
        "subsurface_scatter_anisotropy": ("subsurface_anisotropy", "r"),
        "fuzz_weight": ("sheen", "r"),
        "fuzz_color": ("sheen_color", "rgba"),
        "fuzz_roughness": ("sheen_roughness", "r"),
        "coat_weight": ("coat", "r"),
        "coat_color": ("coat_color", "rgba"),
        "coat_roughness": ("coat_roughness", "r"),
        "coat_roughness_anisotropy": ("coat_anisotropy", "r"),
        "coat_anisotropy_angle": ("coat_rotation", "r"),
        "coat_ior": ("coat_IOR", "r"),
        "thin_film_thickness": ("thin_film_thickness", "r"),
        "thin_film_ior": ("thin_film_IOR", "r"),
        "emission_luminance": ("emission", "r"),
        "emission_color": ("emission_color", "rgba"),
        "opacity": ("opacity", "rgba"),
    }
    for index, texture_set in enumerate(data["texture_sets"]):
        set_name = texture_set["name"]
        builder = library.createNode("arnold_materialbuilder", safe_name(set_name))
        builder.setUserData("automated_texture_builder", "1")
        _add_texture_controls(
            builder, texture_mode, native_arnold=True,
            offset_per_instance=offset_per_instance,
            instance_offset_scale=instance_offset_scale,
        )
        surface = builder.createNode("arnold::standard_surface", "standard_surface")
        output = builder.node("OUT_material")
        _connect(output, "surface", surface)
        maps = texture_set["maps"]
        instance_primvar = instance_offset_primvar if offset_per_instance else ""
        normal_node = None
        for offset, (channel, (input_name, output_name)) in enumerate(mapping.items()):
            if channel not in maps or input_name not in surface.inputNames():
                continue
            image = _arnold_image(
                builder, channel, maps[channel], texture_mode,
                instance_primvar,
            )
            image.setPosition(hou.Vector2(-4.5, 5.0 - offset * 1.0))
            _connect_output(
                surface, input_name, image,
                _arnold_texture_output(texture_mode, output_name),
            )
        if "thin_walled" in maps or "translucency_weight" in maps or "translucency_color" in maps:
            parm = surface.parm("thin_walled")
            if parm is not None:
                parm.set(1)
        if "normal" in maps:
            image = _arnold_image(
                builder, "normal_image", maps["normal"], texture_mode, instance_primvar,
            )
            if image.parm("color_space"):
                image.parm("color_space").set("Raw")
            normal = builder.createNode("arnold::normal_map", "normal")
            _connect_output(
                normal, "input", image,
                _arnold_texture_output(texture_mode, "rgba"),
            )
            _connect(surface, "normal", normal)
            normal_node = normal
        if "coat_normal" in maps and "coat_normal" in surface.inputNames():
            image = _arnold_image(
                builder, "coat_normal_image", maps["coat_normal"], texture_mode,
                instance_primvar,
            )
            if image.parm("color_space"):
                image.parm("color_space").set("Raw")
            coat_normal = builder.createNode("arnold::normal_map", "coat_normal")
            _connect_output(
                coat_normal, "input", image,
                _arnold_texture_output(texture_mode, "rgba"),
            )
            _connect(surface, "coat_normal", coat_normal)
        bump_channel, displacement_channel = geometry_detail_plan(maps, detail_mode)
        if bump_channel:
            image = _arnold_image(
                builder, bump_channel, maps[bump_channel], texture_mode, instance_primvar,
            )
            if image.parm("color_space"):
                image.parm("color_space").set("Raw")
            bump = builder.createNode("arnold::bump2d", bump_channel + "_bump")
            bump.parm("bump_height").set(bump_scale)
            _connect_output(bump, "bump_map", image, "r")
            if normal_node is not None:
                _connect(bump, "normal", normal_node)
            _connect(surface, "normal", bump)
        if displacement_channel:
            vector = displacement_channel == "vector_displacement"
            image = _arnold_image(
                builder, displacement_channel, maps[displacement_channel], texture_mode,
                instance_primvar,
            )
            if image.parm("color_space"):
                image.parm("color_space").set("Raw")
            centered = builder.createNode("arnold::subtract", displacement_channel + "_zero_level")
            scaled = builder.createNode("arnold::multiply", displacement_channel + "_scale")
            for component in "rgb":
                centered.parm("input2" + component).set(height_zero)
                scaled.parm("input2" + component).set(height_scale)
            output_name = "rgb" if vector else "r"
            _connect_output(
                centered, "input1", image,
                _arnold_texture_output(texture_mode, "rgba" if vector else "r"),
            )
            _connect_output(scaled, "input1", centered, output_name)
            _connect_output(output, "displacement", scaled, output_name)
        builder.layoutChildren()
        builder.setPosition(hou.Vector2(float(index % 4) * 4.0, -float(index // 4) * 3.0))
        material_paths[set_name] = "/materials/" + builder.name()
    return _publish_library(library, material_paths)


MOONRAY_TYPES = {
    "base": "Vop::DW_MOONRAY::DwaBaseMaterial::1",
    "image": "Vop::DW_MOONRAY::ImageMap::1",
    "normal": "Vop::DW_MOONRAY::ImageNormalMap::1",
    "to_float": "Vop::DW_MOONRAY::MultiChannelToFloatMap::1",
    "displacement": "Vop::DW_MOONRAY::NormalDisplacement::1",
    "vector_displacement": "Vop::DW_MOONRAY::VectorDisplacement::1",
    "attribute": "Vop::DW_MOONRAY::AttributeMap::1",
    "operation": "Vop::DW_MOONRAY::OpMap::1",
    "triplanar": "Vop::DW_MOONRAY::ProjectTriplanarMap::2",
    "triplanar_normal": "Vop::DW_MOONRAY::ProjectTriplanarNormalMap::2",
}


MOONRAY_SURFACES = {
    "base": ("DwaBaseMaterial", 1),
    "fabric": ("DwaFabricMaterial", 1),
    "metal": ("DwaMetalMaterial", 1),
    "refractive": ("DwaRefractiveMaterial", 1),
    "skin": ("DwaSkinMaterial", 1),
    "solid_dielectric": ("DwaSolidDielectricMaterial", 1),
    "velvet": ("DwaVelvetMaterial", 2),
    "emissive": ("DwaEmissiveMaterial", 1),
    "toon": ("DwaToonMaterial", 1),
}


def _ensure_moonray_types(texture_mode: str, surface_model: str = "base") -> None:
    if surface_model not in MOONRAY_SURFACES:
        raise ValueError("Unknown MoonRay surface model: " + surface_model)
    surface_name, version = MOONRAY_SURFACES[surface_model]
    selected_type = f"Vop::DW_MOONRAY::{surface_name}::{version}"
    types = dict(MOONRAY_TYPES, selected_surface=selected_type)
    category = hou.vopNodeTypeCategory()
    required = set(types) - {"triplanar", "triplanar_normal"}
    if texture_mode in {"hex", "triplanar", "triplanar_breakup"}:
        required.update({"triplanar", "triplanar_normal"})
    missing = {
        key: node_type for key, node_type in types.items()
        if key in required and hou.nodeType(category, node_type) is None
    }
    if not missing:
        return
    roots = [
        Path("/Applications/MoonRay/installs/openmoonray/plugin/houdini/otls"),
    ]
    for root in roots:
        if not root.is_dir():
            continue
        for node_type in missing.values():
            asset = root / f"{node_type}.hda"
            if asset.is_file():
                hou.hda.installFile(str(asset))
    unavailable = [
        key for key, node_type in types.items()
        if key in required and hou.nodeType(category, node_type) is None
    ]
    if unavailable:
        raise RuntimeError(
            "MoonRay Houdini shader assets are unavailable: " + ", ".join(unavailable)
        )


def _make_moonray_builder(
    library: hou.Node, name: str,
) -> tuple[hou.Node, hou.Node, hou.Node, hou.Node]:
    """Create the same renderer-context subnet as MoonRay's shelf tool."""
    try:
        import moonray_material_builder
    except ImportError as exc:
        raise RuntimeError(
            "The MoonRay Houdini plugin is missing moonray_material_builder.py. "
            "Install the current MoonRay Houdini plugin before building materials."
        ) from exc

    builder = library.createNode("subnet", safe_name(name))
    moonray_material_builder.setup_moonray_material_builder(builder)
    builder.setName(safe_name(name), unique_name=True)
    builder.setUserData("automated_texture_builder", "1")

    surface = builder.node("dwa_base")
    displacement = builder.node("normal_displacement")
    output = builder.node("suboutput1")
    if surface is None or displacement is None or output is None:
        raise RuntimeError("MoonRay material builder setup did not create its canonical nodes")
    return builder, surface, displacement, output


def _moonray_image(
    builder: hou.Node, name: str, item: dict, texture_mode: str,
    instance_offset_primvar: str = "",
) -> hou.Node:
    if texture_mode in {"hex", "triplanar", "triplanar_breakup"}:
        return _moonray_projection(
            builder, name, item, texture_mode, instance_offset_primvar,
        )
    image = builder.createNode(MOONRAY_TYPES["image"], name)
    image.parm("texture").set(item["path"])
    lookup_space = item.get("lookup_space", "Raw")
    image.parm("source_color_space").set(
        "raw" if lookup_space.casefold() == "raw" else lookup_space
    )
    image.parm("wrap_around").set(1 if texture_mode == "repeat" else 0)
    if instance_offset_primvar and texture_mode == "repeat":
        _connect(image, "offset", _moonray_instance_offset(builder, instance_offset_primvar))
    return image


def _moonray_instance_offset(builder: hou.Node, primvar: str) -> hou.Node:
    offset = builder.node("instance_offset_scaled")
    if offset is not None:
        return offset
    value = builder.createNode(MOONRAY_TYPES["attribute"], "instance_offset")
    value.parm("primitive_attribute_name").set(primvar)
    value.parm("primitive_attribute_type").set("vec3f")
    offset = builder.createNode(MOONRAY_TYPES["operation"], "instance_offset_scaled")
    offset.parm("operation").set("multiply")
    _connect(offset, "op1", value)
    _reference(offset.parm("op1_factor"), "atb_instance_offset_scale")
    return offset


def _moonray_projection(
    builder: hou.Node, name: str, item: dict, texture_mode: str,
    instance_offset_primvar: str = "", normal: bool = False,
) -> hou.Node:
    """Build MoonRay's native triplanar lookup and randomized breakup variant."""
    node_type = MOONRAY_TYPES["triplanar_normal" if normal else "triplanar"]
    projection = builder.createNode(node_type, name)
    path = item["path"]
    projection.parm("number_of_textures").set("one")
    for axis in ("positive_x", "positive_y", "positive_z", "negative_x", "negative_y", "negative_z"):
        projection.parm(axis + "_texture").set(path)
    projection.parm("projection_mode").set("TRS")
    _reference(projection.parm("transition_width"), "atb_projection_blend")
    _reference(projection.parm("scalex"), "atb_projection_scale")
    _reference(projection.parm("scaley"), "atb_projection_scale")
    _reference(projection.parm("scalez"), "atb_projection_scale")
    breakup = texture_mode in {"hex", "triplanar_breakup"}
    if breakup:
        _reference(projection.parm("random_seed"), "atb_random_seed")
        _reference(projection.parm("randomize_rotation"), "atb_random_rotation")
        _reference(projection.parm("randomize_flip"), "atb_random_flip")
        _reference(projection.parm("randomize_offset"), "atb_random_offset")
    if normal:
        projection.parm("normal_encoding").set("[0,1]")
    if instance_offset_primvar:
        _connect(
            projection, "translate",
            _moonray_instance_offset(builder, instance_offset_primvar),
        )
    projection.setComment(
        "MoonRay native randomized triplanar variation. No MaterialX nodes are used."
        if breakup else "MoonRay native triplanar projection."
    )
    return projection


def _build_moonray(
    library: hou.Node, data: dict, texture_mode: str,
    height_scale: float, height_zero: float, detail_mode: str,
    offset_per_instance: bool = False,
    instance_offset_primvar: str = "atb_instance_offset",
    instance_offset_scale: float = 1.0,
    surface_model: str = "base",
) -> dict[str, str]:
    _ensure_moonray_types(texture_mode, surface_model)
    clear_generated(library)
    material_paths: dict[str, str] = {}
    scalar_mapping = {
        "base_diffuse_roughness": "diffuse_roughness",
        "base_metalness": "metallic",
        "specular_weight": "specular",
        "specular_roughness": "roughness",
        "specular_ior": "refractive_index",
        "specular_roughness_anisotropy": "anisotropy",
        "transmission_weight": "transmission",
        "transmission_dispersion_abbe_number": "dispersion_abbe_number",
        "translucency_weight": "diffuse_transmission",
        "subsurface_radius": "scattering_radius",
        "fuzz_weight": "fuzz",
        "fuzz_roughness": "fuzz_roughness",
        "coat_weight": "clearcoat",
        "coat_roughness": "clearcoat_roughness",
        "coat_ior": "clearcoat_refractive_index",
        "thin_film_weight": "iridescence",
        "thin_film_thickness": "iridescence_thickness",
        "opacity": "presence",
    }
    color_mapping = {
        "transmission_color": "transmission_color",
        "translucency_color": "diffuse_transmission_color",
        "subsurface_color": "scattering_color",
        "fuzz_color": "fuzz_albedo",
        "coat_color": "clearcoat_attenuation_color",
        "emission_color": "emission",
    }
    for index, texture_set in enumerate(data["texture_sets"]):
        set_name = texture_set["name"]
        builder, surface, default_displacement, material_output = _make_moonray_builder(
            library, set_name,
        )
        if surface_model != "base":
            surface_name, version = MOONRAY_SURFACES[surface_model]
            new_surface = builder.createNode(
                f"Vop::DW_MOONRAY::{surface_name}::{version}", "dwa_" + surface_model,
            )
            material_output.setInput(0, new_surface, 0)
            surface.destroy()
            surface = new_surface
        available = set(surface.inputNames())
        handled = set()
        _add_texture_controls(
            builder, texture_mode, native_moonray=True,
            offset_per_instance=offset_per_instance,
            instance_offset_scale=instance_offset_scale,
        )
        maps = texture_set["maps"]
        instance_primvar = instance_offset_primvar if offset_per_instance else ""
        if "base_color" in maps:
            targets = [name for name in ("albedo", "metallic_color") if name in available]
            if targets:
                basecolor = _moonray_image(
                    builder, "basecolor", maps["base_color"], texture_mode, instance_primvar,
                )
                for target in targets:
                    _connect(surface, target, basecolor)
                handled.add("base_color")
        for channel, input_name in scalar_mapping.items():
            targets = [input_name] if input_name in available else []
            if surface_model == "fabric" and channel == "specular_roughness":
                targets = ["warp_roughness", "weft_roughness"]
            if channel in maps and targets:
                image = _moonray_image(
                    builder, channel + "_image", maps[channel], texture_mode,
                    instance_primvar,
                )
                for target in targets:
                    _connect(surface, target, image)
                handled.add(channel)
        if "transmission_dispersion_abbe_number" in handled and surface.parm("use_dispersion"):
            surface.parm("use_dispersion").set(1)
        if ("translucency_weight" in handled or "translucency_color" in maps) and surface.parm("thin_geometry"):
            surface.parm("thin_geometry").set(1)
        if "thin_walled" in maps and surface.parm("thin_geometry"):
            surface.parm("thin_geometry").set(1)
            handled.add("thin_walled")
        for channel, input_name in color_mapping.items():
            if channel in maps and input_name in available:
                image = _moonray_image(
                    builder, channel + "_image", maps[channel], texture_mode,
                    instance_primvar,
                )
                _connect(surface, input_name, image)
                handled.add(channel)
        if "normal" in maps and "input_normal" in available:
            if texture_mode in {"hex", "triplanar", "triplanar_breakup"}:
                normal = _moonray_projection(
                    builder, "normal", maps["normal"], texture_mode,
                    instance_primvar, normal=True,
                )
            else:
                normal = builder.createNode(MOONRAY_TYPES["normal"], "normal")
                normal.parm("tangent_space_normal_texture").set(maps["normal"]["path"])
                normal.parm("normal_encoding").set("[0,1]")
                normal.parm("wrap_around").set(1 if texture_mode == "repeat" else 0)
                if instance_primvar and texture_mode == "repeat":
                    _connect(normal, "offset", builder.node("instance_offset_scaled"))
            _connect(surface, "input_normal", normal)
            handled.add("normal")
        bump_channel, displacement_channel = geometry_detail_plan(maps, detail_mode)
        if bump_channel:
            builder.setComment(
                f"{bump_channel} detected for bump, but MoonRay has no scalar bump map node; "
                "use True Displacement mode to displace it explicitly."
            )
        if displacement_channel == "vector_displacement":
            vector_image = _moonray_image(
                builder, "vector_displacement_image", maps[displacement_channel], texture_mode,
                instance_primvar,
            )
            displacement = builder.createNode(
                MOONRAY_TYPES["vector_displacement"], "vector_displacement",
            )
            displacement.parm("factor").set(height_scale)
            _connect(displacement, "vector", vector_image)
            default_displacement.destroy()
            material_output.setInput(1, displacement, 0)
        elif displacement_channel:
            height_image = _moonray_image(
                builder, displacement_channel + "_image", maps[displacement_channel], texture_mode,
                instance_primvar,
            )
            height_red = builder.createNode(MOONRAY_TYPES["to_float"], displacement_channel + "_red")
            displacement = default_displacement
            displacement.parm("zero_value").set(height_zero)
            displacement.parm("height_multiplier").set(height_scale)
            _connect(height_red, "input", height_image)
            _connect(displacement, "height", height_red)
        if displacement_channel:
            handled.add(displacement_channel)
        if bump_channel:
            handled.add(bump_channel)
        unsupported = sorted(set(maps) - handled)
        if unsupported:
            message = "No direct " + MOONRAY_SURFACES[surface_model][0] + " mapping for: " + ", ".join(unsupported)
            previous = builder.comment()
            builder.setComment((previous + "\n" if previous else "") + message)
            builder.setGenericFlag(hou.nodeFlag.DisplayComment, True)
        builder.layoutChildren()
        builder.setPosition(hou.Vector2(float(index % 4) * 4.0, -float(index // 4) * 3.0))
        material_paths[set_name] = "/materials/" + builder.name()
    return _publish_library(library, material_paths)



def _build_renderman(library, data, texture_mode, uv_primvar, height_scale,
                      height_zero, detail_mode, bump_scale, offset_per_instance):
    """Build RenderMan Hydra materials using the installed RfH VOPs."""
    if texture_mode != "auto" or offset_per_instance or uv_primvar != "st":
        raise RuntimeError("RenderMan currently supports Automatic / UDIM with the default st UV set and no instance offset.")
    required = ("pxrsurface::3.0", "pxrtexture::3.0", "pxrnormalmap::3.0", "pxrbump::3.0")
    missing = [t for t in required if hou.nodeType(hou.vopNodeTypeCategory(), t) is None]
    if missing:
        raise RuntimeError("Install RenderMan for Houdini before building RenderMan materials: " + ", ".join(missing))
    if any(geometry_detail_plan(item["maps"], detail_mode)[1] for item in data["texture_sets"]):
        if hou.nodeType(hou.vopNodeTypeCategory(), "pxrdisplace::3.0") is None:
            raise RuntimeError("RenderMan for Houdini is missing the PxrDisplace VOP.")
    scalar = {"base_weight": "diffuseGain", "base_diffuse_roughness": "diffuseRoughness",
              "specular_roughness": "specularRoughness", "specular_roughness_anisotropy": "specularAnisotropy",
              "transmission_weight": "refractionGain", "subsurface_weight": "subsurfaceGain",
              "subsurface_scatter_anisotropy": "subsurfaceDirectionality", "fuzz_weight": "fuzzGain",
              "coat_roughness": "clearcoatRoughness", "opacity": "presence", "emission_luminance": "glowGain"}
    colors = {"base_color": "diffuseColor", "specular_color": "specularFaceColor",
              "transmission_color": "refractionColor", "subsurface_color": "subsurfaceColor",
              "fuzz_color": "fuzzColor", "coat_color": "clearcoatFaceColor", "emission_color": "glowColor"}
    clear_generated(library)
    paths = {}
    for index, item in enumerate(data["texture_sets"]):
        builder = library.createNode("subnet", safe_name(item["name"]))
        builder.setUserData("automated_texture_builder", "1")
        # Match RenderMan's Solaris Hydra material-builder shelf tool. The
        # tab-menu mask is needed for artists to add native RIS shader VOPs.
        group = builder.parmTemplateGroup()
        folder = hou.FolderParmTemplate(
            "folder1", "RenderMan Material Builder",
            folder_type=hou.folderType.Collapsible,
            tags={"sidefx::shader_isparm": "0"},
        )
        menu_mask = hou.properties.parmTemplate("op", "tabmenumask")
        menu_mask.setDefaultValue(["risnet USD ^hmtlx* MaterialX collect parameter subnet null"])
        folder.addParmTemplate(hou.SeparatorParmTemplate("separator1"))
        folder.addParmTemplate(menu_mask)
        context = hou.properties.parmTemplate("vopui", "shader_rendercontextname")
        context.setDefaultValue(["ri"])
        folder.addParmTemplate(context)
        group.append(folder)
        builder.setParmTemplateGroup(group)
        builder.setMaterialFlag(True)
        surface = builder.createNode("pxrsurface::3.0", "pxr_surface")
        output = builder.createNode("subnetconnector", "surface_output")
        output.parm("connectorkind").set("output")
        output.parm("parmname").set("surface")
        output.parm("parmtype").set("surface")
        output.setInput(0, surface)
        def image(channel):
            info = item["maps"][channel]
            node = builder.createNode("pxrtexture::3.0", channel + "_image")
            node.parm("filename").set(info["path"])
            node.parm("filename_colorspace").set(info.get("color_space", "Raw"))
            node.parm("linearize").set(0)
            return node
        for mapping, out in ((scalar, "resultR"), (colors, "resultRGB")):
            for channel, target in mapping.items():
                if channel in item["maps"]:
                    _connect_output(surface, target, image(channel), out)
        if "emission_color" in item["maps"] and "emission_luminance" not in item["maps"]:
            surface.parm("glowGain").set(1)
        normal = None
        if "normal" in item["maps"]:
            normal = builder.createNode("pxrnormalmap::3.0", "normal")
            _connect_output(normal, "inputRGB", image("normal"), "resultRGB")
            _connect_output(surface, "bumpNormal", normal, "resultN")
        bump, displacement_channel = geometry_detail_plan(item["maps"], detail_mode)
        if bump:
            node = builder.createNode("pxrbump::3.0", "bump")
            node.parm("scale").set(bump_scale)
            _connect_output(node, "inputBump", image(bump), "resultR")
            if normal:
                _connect_output(node, "inputN", normal, "resultN")
            _connect_output(surface, "bumpNormal", node, "resultN")
        handled = set(scalar) | set(colors) | {"normal"}
        if bump:
            handled.add(bump)
        if displacement_channel:
            texture = image(displacement_channel)
            texture.parm("filename_colorspace").set("Raw")
            texture.parmTuple("colorOffset").set((-height_zero,) * 3)
            displacement = builder.createNode("pxrdisplace::3.0", "pxr_displace")
            displacement.parm("dispAmount").set(height_scale)
            if displacement_channel == "vector_displacement":
                _connect_output(displacement, "dispVector", texture, "resultRGB")
            else:
                _connect_output(displacement, "dispScalar", texture, "resultR")
            terminal = builder.createNode("subnetconnector", "displacement_output")
            terminal.parm("connectorkind").set("output")
            terminal.parm("parmname").set("displacement")
            terminal.parm("parmtype").set("displacement")
            terminal.setInput(0, displacement, displacement.outputIndex("displace_out"))
            handled.add(displacement_channel)
        unsupported = sorted(set(item["maps"]) - handled)
        if unsupported:
            builder.setComment("PxrSurface has no direct mapping for: " + ", ".join(unsupported))
            builder.setGenericFlag(hou.nodeFlag.DisplayComment, True)
        builder.layoutChildren()
        builder.setPosition(hou.Vector2(float(index % 4) * 4, -float(index // 4) * 3))
        paths[item["name"]] = "/materials/" + builder.name()
    return _publish_library(library, paths)


def _build_cycles(
    library: hou.Node, data: dict, texture_mode: str, uv_primvar: str,
    height_scale: float, height_zero: float, detail_mode: str, bump_scale: float,
    offset_per_instance: bool, instance_offset_primvar: str,
    instance_offset_scale: float,
) -> dict[str, str]:
    if texture_mode not in {"auto", "repeat", "triplanar"}:
        raise RuntimeError("Native Cycles supports Automatic / UDIM, Repeating Texture, and Triplanar; pattern breakup is not supported.")
    types = ("material_builder", "principled_bsdf", "image_texture", "uvmap",
             "texture_coordinate", "separate_color", "normal_map", "bump",
             "displacement", "vector_displacement", "attribute", "vector_math")
    missing = [name for name in types if hou.nodeType(hou.vopNodeTypeCategory(), "cycles::" + name + "::1.0") is None]
    if missing:
        raise RuntimeError("Install cycles-material_nodes.hda before building Cycles materials. Missing: " + ", ".join(missing))
    if texture_mode == "triplanar" and any(
        "normal" in item["maps"] or "coat_normal" in item["maps"]
        for item in data["texture_sets"]
    ):
        raise RuntimeError("Cycles box projection does not reorient tangent-space normal maps. Use UV mode for normal maps, or height maps for triplanar bump.")
    scalar = {
        "base_metalness": "metallic", "base_diffuse_roughness": "diffuse_roughness",
        "specular_weight": "specular_ior_level", "specular_roughness": "roughness",
        "specular_ior": "ior", "specular_roughness_anisotropy": "anisotropic",
        "specular_anisotropy_angle": "anisotropic_rotation",
        "transmission_weight": "transmission_weight", "subsurface_weight": "subsurface_weight",
        "subsurface_radius": "subsurface_scale", "subsurface_scatter_anisotropy": "subsurface_anisotropy",
        "fuzz_weight": "sheen_weight", "fuzz_roughness": "sheen_roughness",
        "coat_weight": "coat_weight", "coat_roughness": "coat_roughness", "coat_ior": "coat_ior",
        "thin_film_thickness": "thin_film_thickness", "thin_film_ior": "thin_film_ior",
        "emission_luminance": "emission_strength", "opacity": "alpha",
    }
    colors = {"base_color": "base_color", "specular_color": "specular_tint",
              "subsurface_radius_scale": "subsurface_radius", "fuzz_color": "sheen_tint",
              "coat_color": "coat_tint", "emission_color": "emission_color"}
    clear_generated(library)
    paths: dict[str, str] = {}
    for index, item in enumerate(data["texture_sets"]):
        builder = library.createNode("cycles::material_builder::1.0", safe_name(item["name"]))
        builder.setUserData("automated_texture_builder", "1")
        surface, output = builder.node("principled_bsdf"), builder.node("outputs")
        _add_texture_controls(builder, texture_mode, offset_per_instance=offset_per_instance,
                              instance_offset_scale=instance_offset_scale)
        def native(kind, name):
            return builder.createNode("cycles::" + kind + "::1.0", name)
        if texture_mode == "triplanar":
            coordinates = native("texture_coordinate", "object_coordinates")
            coordinate_output = "out_object"
        else:
            coordinates = native("uvmap", "uv_coordinates")
            coordinates.parm("attribute").set(uv_primvar)
            coordinate_output = "out_UV"
        if offset_per_instance and texture_mode != "auto":
            attribute = native("attribute", "instance_offset")
            attribute.parm("attribute").set(instance_offset_primvar)
            scaled = native("vector_math", "instance_offset_scaled")
            scaled.parm("math_type").set("scale")
            _connect_output(scaled, "vector1", attribute, "out_vector")
            _reference(scaled.parm("scale"), "atb_instance_offset_scale")
            offset = native("vector_math", "coordinates_offset")
            _connect_output(offset, "vector1", coordinates, coordinate_output)
            _connect_output(offset, "vector2", scaled, "out_vector")
            coordinates, coordinate_output = offset, "out_vector"
        def image(channel):
            info = item["maps"][channel]
            node = native("image_texture", channel + "_image")
            node.parm("filename").set(info["path"])
            node.parm("colorspace").set(info.get("color_space", "Raw"))
            node.parm("alpha_type").set("channel_packed")
            node.parm("extension").set("periodic" if texture_mode != "auto" else "black")
            tiles = info.get("tiles", [])
            node.parm("tiles").set(len(tiles))
            for tile_index, tile in enumerate(tiles, 1):
                node.parm("tiles_value" + str(tile_index)).set(tile)
            _connect_output(node, "vector", coordinates, coordinate_output)
            if texture_mode == "triplanar":
                node.parm("projection").set("box")
                _reference(node.parm("projection_blend"), "atb_projection_blend")
                for parm in node.parmTuple(hou.text.encode("tex_mapping:scale")):
                    _reference(parm, "atb_projection_scale")
            return node
        def red(channel):
            separate = native("separate_color", channel + "_red")
            _connect_output(separate, "color", image(channel), "out_color")
            return separate
        for channel, input_name in scalar.items():
            if channel in item["maps"]:
                _connect_output(surface, input_name, red(channel), "out_r")
        for channel, input_name in colors.items():
            if channel in item["maps"]:
                _connect_output(surface, input_name, image(channel), "out_color")
        if "emission_color" in item["maps"] and "emission_luminance" not in item["maps"]:
            surface.parm("emission_strength").set(1)
        for channel, input_name in (("normal", "normal"), ("coat_normal", "coat_normal")):
            if channel in item["maps"]:
                normal = native("normal_map", channel)
                normal.parm("attribute").set(uv_primvar)
                _connect_output(normal, "color", image(channel), "out_color")
                _connect_output(surface, input_name, normal, "out_normal")
        bump_channel, displacement_channel = geometry_detail_plan(item["maps"], detail_mode)
        if bump_channel:
            bump = native("bump", "bump")
            bump.parm("strength").set(bump_scale)
            bump.parm("distance").set(height_scale)
            _connect_output(bump, "height", red(bump_channel), "out_r")
            if builder.node("normal"):
                _connect_output(bump, "normal", builder.node("normal"), "out_normal")
            _connect_output(surface, "normal", bump, "out_normal")
        if displacement_channel:
            displacement = builder.node("displacement")
            if displacement_channel == "vector_displacement":
                displacement.destroy()
                displacement = native("vector_displacement", "displacement")
                displacement.parm("attribute").set(uv_primvar)
                _connect_output(displacement, "vector", image(displacement_channel), "out_color")
            else:
                _connect_output(displacement, "height", red(displacement_channel), "out_r")
            displacement.parm("scale").set(height_scale)
            displacement.parm("midlevel").set(height_zero)
            output.setInput(1, displacement, displacement.outputIndex("out_displacement"))
        handled = set(scalar) | set(colors) | {"normal", "coat_normal", "height", "displacement", "vector_displacement"}
        unsupported = sorted(set(item["maps"]) - handled)
        if unsupported:
            message = "Cycles Principled has no direct mapping for: " + ", ".join(unsupported)
            builder.setComment(message)
            print(message)
        builder.layoutChildren()
        builder.setPosition(hou.Vector2(float(index % 4) * 4, -float(index // 4) * 3))
        paths[item["name"]] = "/materials/" + builder.name()
    return _publish_library(library, paths)

def _replace_surface(builder: hou.Node, surface_model: str, profile: str = "generic") -> hou.Node:
    old = builder.node("mtlxstandard_surface")
    if surface_model == "standard_surface" and profile != "arnold":
        old.setName("standard_surface", unique_name=True)
        return old
    node_type = (
        "arnold::mtlxopenpbr_surface" if surface_model == "openpbr"
        else "arnold::mtlxstandard_surface"
    ) if profile == "arnold" else "mtlxopen_pbr_surface"
    surface = builder.createNode(
        node_type, "openpbr_surface" if surface_model == "openpbr" else "standard_surface",
    )
    for connection in old.outputConnections():
        connection.outputNode().setInput(connection.inputIndex(), surface, connection.outputIndex())
    old.destroy()
    return surface


def build_materials(
    library: hou.Node,
    manifest_path: Path,
    profile: str = "generic",
    surface_model: str = "openpbr",
    texture_mode: str = "auto",
    uv_primvar: str = "st",
    height_scale: float = 0.01,
    height_zero: float = 0.0,
    detail_mode: str = "auto",
    bump_scale: float = 1.0,
    offset_per_instance: bool = False,
    instance_offset_primvar: str = "atb_instance_offset",
    instance_offset_scale: float = 1.0,
    moonray_surface: str = "base",
) -> dict[str, str]:
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    if texture_mode == "hex" and profile == "arnold_native":
        raise RuntimeError(
            "Hex Pattern Breakup uses MaterialX 1.39 Hex Tiled Image nodes. "
            "Choose a USD MaterialX, Karma, or Arnold USD MaterialX builder, "
            "or use Repeating Texture for native Arnold."
        )
    if profile == "arnold_native":
        return _build_arnold_native(
            library, data, texture_mode, height_scale, height_zero, detail_mode,
            bump_scale, offset_per_instance, instance_offset_primvar,
            instance_offset_scale,
        )
    if profile == "renderman":
        return _build_renderman(library, data, texture_mode, uv_primvar, height_scale,
                                 height_zero, detail_mode, bump_scale, offset_per_instance)
    if profile == "cycles":
        return _build_cycles(
            library, data, texture_mode, uv_primvar, height_scale, height_zero,
            detail_mode, bump_scale, offset_per_instance, instance_offset_primvar,
            instance_offset_scale,
        )
    if profile == "moonray":
        return _build_moonray(
            library, data, texture_mode, height_scale, height_zero, detail_mode,
            offset_per_instance, instance_offset_primvar, instance_offset_scale,
            moonray_surface,
        )
    clear_generated(library)
    material_paths: dict[str, str] = {}
    input_map = OPENPBR_INPUTS if surface_model == "openpbr" else STANDARD_INPUTS
    for index, texture_set in enumerate(data["texture_sets"]):
        set_name = texture_set["name"]
        node_name = safe_name(set_name)
        builder = _make_builder(library, node_name, profile)
        _add_texture_controls(
            builder, texture_mode,
            native_arnold=profile == "arnold",
            offset_per_instance=offset_per_instance,
            instance_offset_scale=instance_offset_scale,
        )
        surface = _replace_surface(builder, surface_model, profile)
        surface.setPosition(hou.Vector2(1.0, 1.0))
        displacement = builder.node("mtlxdisplacement")
        uv = _uv_node(builder, uv_primvar)
        instance_primvar = instance_offset_primvar if offset_per_instance else ""
        uv_transform = (
            _uv_transform_node(builder, uv, instance_primvar)
            if texture_mode in {"repeat", "hex"} else None
        )
        maps = texture_set["maps"]
        for offset, (channel, (input_name, signature)) in enumerate(input_map.items()):
            if channel not in maps or input_name not in surface.inputNames():
                continue
            path = maps[channel]["path"]
            image = _image(
                builder, channel, path, signature, uv, texture_mode,
                maps[channel].get("lookup_space", "Raw"),
                uv_transform, profile, instance_primvar,
            )
            image.setPosition(hou.Vector2(-4.5, 5.0 - offset * 1.1))
            _connect(surface, input_name, image)
        if surface_model == "openpbr":
            for channel, input_name in (
                ("tangent", "geometry_tangent"),
                ("coat_tangent", "geometry_coat_tangent"),
            ):
                if channel not in maps:
                    continue
                tangent = _image(
                    builder, channel, maps[channel]["path"], "vector3", uv,
                    texture_mode, "Raw", uv_transform, profile, instance_primvar,
                )
                _connect(surface, input_name, tangent)
            for channel, input_name in (
                ("specular_anisotropy_angle", "geometry_tangent"),
                ("coat_anisotropy_angle", "geometry_coat_tangent"),
            ):
                explicit_tangent = "tangent" if channel == "specular_anisotropy_angle" else "coat_tangent"
                if channel not in maps or explicit_tangent in maps:
                    continue
                angle = _image(
                    builder, channel, maps[channel]["path"], "float", uv,
                    texture_mode, "Raw", uv_transform, profile, instance_primvar,
                )
                _connect(surface, input_name, _angle_to_tangent(builder, angle, channel))
        thin_walled_input = "geometry_thin_walled" if surface_model == "openpbr" else "thin_walled"
        if "thin_walled" in maps:
            mask = _image(
                builder, "thin_walled", maps["thin_walled"]["path"], "float",
                uv, texture_mode, "Raw", uv_transform, profile, instance_primvar,
            )
            compare = builder.createNode("mtlxcompare", "thin_walled_threshold")
            compare.parm("test").set(3)  # greater than
            compare.parm("input2").set(0.5)
            _connect(compare, "input1", mask)
            _connect(surface, thin_walled_input, compare)
        elif "translucency_weight" in maps or "translucency_color" in maps:
            parm = surface.parm(thin_walled_input)
            if parm is not None:
                parm.set(1)
        if "legacy_specular_level" in maps and "specular_weight" not in maps:
            surface.setComment(
                "Legacy SpecularLevel was not connected. Export OpenPBR SpecularWeight instead."
            )
        normal_result = None
        if "normal" in maps:
            normal = _normal_texture(
                builder, "normal", maps["normal"]["path"], uv,
                texture_mode, uv_transform, profile, instance_primvar,
            )
            normal.setPosition(hou.Vector2(-1.5, -3.0))
            _connect(surface, "geometry_normal" if surface_model == "openpbr" else "normal", normal)
            normal_result = normal
        if "coat_normal" in maps:
            normal = _normal_texture(
                builder, "coat_normal", maps["coat_normal"]["path"], uv,
                texture_mode, uv_transform, profile, instance_primvar,
            )
            _connect(surface, "geometry_coat_normal" if surface_model == "openpbr" else "coat_normal", normal)
        bump_channel, displacement_channel = geometry_detail_plan(maps, detail_mode)
        if bump_channel:
            height = _image(
                builder, bump_channel, maps[bump_channel]["path"], "float",
                uv, texture_mode, "Raw", uv_transform, profile, instance_primvar,
            )
            bump = builder.createNode("mtlxbump", bump_channel + "_bump")
            bump.parm("scale").set(bump_scale)
            _connect(bump, "height", height)
            if normal_result is not None:
                _connect(bump, "normal", normal_result)
            _connect(surface, "geometry_normal" if surface_model == "openpbr" else "normal", bump)
            height.setPosition(hou.Vector2(-4.5, -5.0))
            bump.setPosition(hou.Vector2(-1.5, -5.0))
        if displacement_channel:
            vector = displacement_channel == "vector_displacement"
            displacement_image = _image(
                builder, displacement_channel, maps[displacement_channel]["path"],
                "vector3" if vector else "float",
                uv, texture_mode, "Raw", uv_transform, profile, instance_primvar,
            )
            centered_height = builder.createNode("mtlxsubtract", "height_zero_level")
            centered_height.parm("signature").set("vector3" if vector else "float")
            if vector:
                for component in "xyz":
                    centered_height.parm("in2_vector3" + component).set(height_zero)
                displacement.parm("signature").set("vector3")
            else:
                centered_height.parm("in2").set(height_zero)
            _connect(centered_height, "in1", displacement_image)
            displacement.parm("scale").set(height_scale)
            displacement_image.setPosition(hou.Vector2(-4.5, -6.5))
            centered_height.setPosition(hou.Vector2(-3.0, -5.0))
            displacement.setPosition(hou.Vector2(-1.5, -5.0))
            _connect(displacement, "displacement", centered_height)
        builder.layoutChildren()
        builder.setPosition(hou.Vector2(float(index % 4) * 4.0, -float(index // 4) * 3.0))
        material_paths[set_name] = "/materials/" + builder.name()
    return _publish_library(library, material_paths)


def assignment_candidates(stage, geometry_root: str) -> list[tuple[str, bool]]:
    """Return assignable USD prims below the requested root."""
    candidates = []
    root_path = normalize_usd_root(geometry_root)
    root = stage.GetPseudoRoot() if root_path == "/" else stage.GetPrimAtPath(root_path)
    if root:
        for prim in stage.Traverse():
            path = str(prim.GetPath())
            in_root = (
                root_path == "/"
                or path == root_path
                or path.startswith(root_path + "/")
            )
            if in_root and prim.GetTypeName() in {"Mesh", "GeomSubset"}:
                candidates.append((path, prim.GetTypeName() == "GeomSubset"))
    return candidates


def auto_assign(library: hou.Node, stage, material_paths: dict[str, str], geometry_root: str) -> dict[str, str]:
    candidates = assignment_candidates(stage, geometry_root)
    matches = match_materials_to_paths(
        material_paths, candidates, allow_single_fallback=True,
    )
    # Material Library uses the same sorted order authored by _publish_library.
    # Bind directly in each material entry instead of creating another LOP.
    for index, set_name in enumerate(sorted(material_paths), 1):
        assigned_path = matches.get(set_name, "")
        assign_parm = library.parm(f"assign{index}")
        path_parm = library.parm(f"geopath{index}")
        if assign_parm is not None:
            assign_parm.set(1 if assigned_path else 0)
        if path_parm is not None:
            path_parm.set(assigned_path)
    return matches
