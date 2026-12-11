#!/usr/bin/env hython
"""Create the Houdini 22 Automated Texture Builder LOP HDA."""

from __future__ import annotations

from pathlib import Path

import hou


ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "otls" / "automated_texture_builder.hda"
TYPE_NAME = "j7s::automated_texture_builder::1.0"


def callback_code(call: str) -> str:
    """Reload editable tool modules so an open Houdini uses the current build."""
    return (
        "import importlib; import automated_texture_builder.discovery as d; "
        "importlib.reload(d); import automated_texture_builder.geometry_detail as gd; "
        "importlib.reload(gd); import automated_texture_builder.matching as mt; "
        "importlib.reload(mt); import automated_texture_builder.conversion as cv; "
        "importlib.reload(cv); import automated_texture_builder.houdini.materials as m; "
        "importlib.reload(m); import automated_texture_builder.houdini.callbacks as c; "
        f"importlib.reload(c); {call}"
    )


def button(name: str, label: str, callback: str) -> hou.ButtonParmTemplate:
    parm = hou.ButtonParmTemplate(name, label)
    parm.setScriptCallback(callback)
    parm.setScriptCallbackLanguage(hou.scriptLanguage.Python)
    return parm


def explained(parm: hou.ParmTemplate, text: str) -> hou.ParmTemplate:
    parm.setHelp(text)
    return parm


def refresh_callback(parm: hou.ParmTemplate) -> hou.ParmTemplate:
    parm.setScriptCallback(callback_code("c.refresh_scene_linear(kwargs['node'])"))
    parm.setScriptCallbackLanguage(hou.scriptLanguage.Python)
    return parm


def python_callback(parm: hou.ParmTemplate, function_name: str) -> hou.ParmTemplate:
    parm.setScriptCallback(callback_code(f"c.{function_name}(kwargs['node'])"))
    parm.setScriptCallbackLanguage(hou.scriptLanguage.Python)
    return parm


def compact_info(name: str, label: str, value: str) -> hou.StringParmTemplate:
    parm = hou.StringParmTemplate(name, label, 1, (value,))
    parm.setConditional(hou.parmCondType.DisableWhen, "{ use_houdini_ocio >= 0 }")
    return parm


def build() -> Path:
    OUTPUT.unlink(missing_ok=True)
    stage = hou.node("/stage")
    controller = stage.createNode("subnet", "automated_texture_builder_source")
    hda = controller.createDigitalAsset(
        name=TYPE_NAME,
        hda_file_name=str(OUTPUT),
        description="Automated Texture Builder",
        min_num_inputs=0,
        max_num_inputs=1,
        version="1.0",
        save_as_embedded=False,
        ignore_external_references=True,
    )
    hda.allowEditingOfContents()
    output = hda.node("output0") or hda.createNode("output", "output0")
    indirect_inputs = hda.indirectInputs()
    if indirect_inputs:
        output.setInput(0, indirect_inputs[0])
    hda.layoutChildren()
    definition = hda.type().definition()
    group = hou.ParmTemplateGroup()

    textures = hou.FolderParmTemplate("builder", "Build")
    workflow = python_callback(hou.MenuParmTemplate(
        "texture_workflow", "Texture Workflow",
        ("source_direct", "generate_tx", "existing_tx"),
        ("Use Source Images Directly", "Generate / Update TX Files", "Use Existing TX Files"),
        default_value=1,
    ), "refresh_maketx_behavior")
    textures.addParmTemplate(explained(
        workflow,
        "Choose exactly one input workflow. Source Direct uses native images without maketx. Generate / Update creates TX incrementally. Existing TX scans a preconverted TX folder and never runs maketx.",
    ))
    texture_folder = hou.StringParmTemplate(
        "texture_folder", "Texture Folder", 1,
        string_type=hou.stringParmType.FileReference,
    )
    texture_folder.setFileType(hou.fileType.Directory)
    python_callback(texture_folder, "refresh_color_rules")
    textures.addParmTemplate(explained(
        texture_folder,
        "Source Direct and Generate / Update: choose the source texture folder. Existing TX: choose the folder containing .tx files. Generated TX files always go into a tx subfolder beside the sources.",
    ))
    force = python_callback(
        hou.ToggleParmTemplate("force_rebuild", "Regenerate All TX Files", False),
        "refresh_maketx_behavior",
    )
    force.setConditional(
        hou.parmCondType.DisableWhen,
        "{ texture_workflow != generate_tx }",
    )
    textures.addParmTemplate(explained(
        force,
        "Available only in Generate / Update TX mode. Enabled replaces every matching TX output. Disabled performs the normal incremental build and preserves current outputs.",
    ))
    textures.addParmTemplate(explained(
        compact_info(
            "maketx_behavior", "Texture Processing",
            "Incremental TX: missing, outdated, or incorrectly stored TX files are generated.",
        ),
        "Live explanation of the selected source/TX workflow. Incremental mode also rebuilds a TX whose stored pixel type does not match the source-aware precision policy.",
    ))
    textures.addParmTemplate(explained(
        hou.ToggleParmTemplate("inspect_images", "Record OIIO Inspection", False),
        "Runs oiiotool info and pixel statistics. Generate mode records source and TX reports; direct-source and existing-TX modes inspect the files they use. It can take longer.",
    ))
    textures.addParmTemplate(explained(
        compact_info(
            "conversion_summary", "Texture Color Status",
            "Not run yet.",
        ),
        "Result of the latest run, calculated from the generated manifest. This reports color and data texture counts and whether the operation completed successfully.",
    ))
    textures.addParmTemplate(hou.SeparatorParmTemplate("sep_material"))
    textures.addParmTemplate(explained(hou.MenuParmTemplate(
        "builder_profile", "Solaris Material Builder",
        ("generic", "karma", "arnold", "arnold_native", "moonray", "cycles", "renderman"),
        (
            "USD MaterialX Builder", "Karma Material Builder",
            "USD MaterialX Builder (Arnold)", "Arnold Material Builder",
            "MoonRay Material Builder", "Cycles Principled Material Builder",
            "RenderMan PxrSurface Material Builder",
        ),
        default_value=0,
    ), "Chooses the actual Houdini material subnet created inside the external Solaris Material Library. Arnold USD MaterialX defaults to native Arnold MaterialX OpenPBR and texture nodes. Native Arnold creates Arnold Standard Surface; MoonRay creates the selected native Dwa surface."))
    surface_model = hou.MenuParmTemplate(
        "surface_model", "Surface Model",
        ("openpbr", "standard_surface"),
        ("OpenPBR Surface", "MaterialX Standard Surface"),
        default_value=0,
    )
    surface_model.setConditional(
        hou.parmCondType.DisableWhen,
        "{ builder_profile == arnold_native } { builder_profile == moonray } { builder_profile == cycles } { builder_profile == renderman }",
    )
    textures.addParmTemplate(explained(
        surface_model,
        "Applies to the three MaterialX builder profiles. Arnold USD uses native Arnold MaterialX OpenPBR or Standard Surface. Native Arnold uses Arnold Standard Surface; MoonRay uses the selected Dwa surface; Cycles uses native Principled BSDF.",
    ))
    moonray_surface = hou.MenuParmTemplate(
        "moonray_surface", "MoonRay Surface",
        ("base", "fabric", "metal", "refractive", "skin", "solid_dielectric", "velvet", "emissive", "toon"),
        ("DwaBase", "DwaFabric", "DwaMetal", "DwaRefractive", "DwaSkin", "DwaSolidDielectric", "DwaVelvet", "DwaEmissive", "DwaToon"),
        default_value=0,
    )
    moonray_surface.setConditional(hou.parmCondType.HideWhen, "{ builder_profile != moonray }")
    textures.addParmTemplate(explained(
        moonray_surface, "Select the native MoonRay surface shader. Compatible maps are connected; unmapped channels are listed on the material subnet."
    ))
    textures.addParmTemplate(explained(hou.MenuParmTemplate(
        "texture_mode", "Texture Mode",
        ("auto", "repeat", "hex", "triplanar", "triplanar_breakup"),
        (
            "Automatic / UDIM",
            "Repeating Texture (USD Transform 2D)",
            "Tiled Texture with Hex Pattern Breakup",
            "Triplanar Projection",
            "Triplanar with Pattern Breakup",
        ),
        default_value=0,
    ), "Automatic / UDIM uses UVs and replaces 1001-style tiles with <UDIM>. Repeating mode uses the selected renderer's native UV controls. Hex Pattern Breakup reduces repetition in UV-mapped MaterialX materials; MoonRay creates its native randomized triplanar variation. Triplanar projects in object space without requiring UVs. Breakup modes create one visible texture_controls node that drives all compatible lookups. USD MaterialX profiles use only standard MaterialX nodes; MoonRay materials contain only MoonRay shader nodes."))
    per_instance = hou.ToggleParmTemplate(
        "offset_per_instance", "Offset Texture Per Instance", False,
    )
    per_instance.setConditional(
        hou.parmCondType.DisableWhen, "{ texture_mode == auto }",
    )
    textures.addParmTemplate(explained(
        per_instance,
        "Offsets each instance from a vector3 USD primvar. UV-based modes use XY; triplanar modes and MoonRay's native breakup variation use XYZ. A missing primvar resolves to zero and leaves the material unchanged.",
    ))
    offset_primvar = hou.StringParmTemplate(
        "instance_offset_primvar", "Instance Offset Primvar", 1,
        ("atb_instance_offset",),
    )
    offset_primvar.setConditional(
        hou.parmCondType.DisableWhen,
        "{ offset_per_instance == 0 } { texture_mode == auto }",
    )
    textures.addParmTemplate(explained(
        offset_primvar,
        "Name of a vector3 USD primvar authored on each instance or inherited by it. Use stable values for stable texture placement; the default value expected by this tool is atb_instance_offset.",
    ))
    offset_scale = hou.FloatParmTemplate(
        "instance_offset_scale", "Instance Offset Scale", 1, (1.0,),
        min=0.0, max=100.0,
    )
    offset_scale.setConditional(
        hou.parmCondType.DisableWhen,
        "{ offset_per_instance == 0 } { texture_mode == auto }",
    )
    textures.addParmTemplate(explained(
        offset_scale,
        "Global multiplier for the per-instance offset. The generated texture_controls node exposes the same shared value for all supported material builders.",
    ))
    textures.addParmTemplate(explained(hou.MenuParmTemplate(
        "geometry_detail_mode", "Height / Displacement Mode",
        ("auto", "bump", "displacement", "off"),
        (
            "Automatic by Texture Name", "Bump Only",
            "True Displacement", "Ignore Height / Displacement",
        ),
        default_value=0,
    ), "Automatic uses the best available true-displacement signal in this order: Vector Displacement, Displacement, then Height. This matches Substance Painter, whose displacement source defaults to Height. Bump Only never changes the silhouette. Ignore leaves geometry detail disconnected."))
    textures.addParmTemplate(explained(hou.FloatParmTemplate(
        "bump_scale", "Bump Scale", 1, (1.0,),
    ), "Dimensionless strength used only in Bump Only mode. This changes shading normals without moving the mesh silhouette."))
    textures.addParmTemplate(explained(hou.FloatParmTemplate(
        "height_scale", "Displacement Scale (Scene Units)", 1, (0.01,),
    ), "Physical strength for scalar or vector true displacement. Painter texture pixels do not contain a reliable real-world distance, so adjust this for the asset's scene scale."))
    textures.addParmTemplate(explained(hou.FloatParmTemplate(
        "height_zero", "Height Zero Level", 1, (0.0,),
    ), "Texture value that leaves the surface unchanged. The included floating-point Substance Painter preset preserves signed height around 0. Use 0.5 for a conventional normalized black-to-white height map whose neutral value is middle gray."))
    textures.addParmTemplate(explained(compact_info(
        "height_note", "Height Handling",
        "Auto: Vector Displacement → Displacement → Height; one true-displacement input.",
    ), "Scalar true displacement is centered around the zero level and multiplied by the explicit scale. True displacement also requires suitable tessellation and displacement bounds on the rendered geometry."))
    textures.addParmTemplate(explained(hou.StringParmTemplate(
        "library_name", "Material Library Name", 1, ("$OS",)
    ), "Name of the visible sibling Material Library LOP created in /stage. $OS follows the Automated Texture Builder node name; Houdini adds a numeric suffix when a sibling already uses that exact name."))
    textures.addParmTemplate(hou.SeparatorParmTemplate("sep_assignment"))
    auto_assign = hou.ToggleParmTemplate("auto_assign", "Assign to Matching USD Meshes", False)
    auto_assign.setScriptCallback(callback_code("c.update_assignments(kwargs['node'])"))
    auto_assign.setScriptCallbackLanguage(hou.scriptLanguage.Python)
    textures.addParmTemplate(explained(
        auto_assign,
        "Enables Assign to Geometry inside each generated Material Library entry for the best unique name match. Longer matching strings are preferred; ambiguous equal matches remain unassigned.",
    ))
    root = hou.StringParmTemplate("geometry_root", "USD Geometry Root", 1, ("/",))
    root.setConditional(hou.parmCondType.DisableWhen, "{ auto_assign == 0 }")
    root.setScriptCallback(callback_code("c.update_assignments(kwargs['node'])"))
    root.setScriptCallbackLanguage(hou.scriptLanguage.Python)
    root.setTags({
        "script_action": "import loputils\nloputils.selectPrimsInParm(kwargs, True, allowinstanceproxies=True)",
        "script_action_help": "Select primitives in the Scene Viewer or Scene Graph Tree pane.\nCtrl-click to select using the primitive picker dialog.\nShift-click to select using the primitive pattern editor.",
        "script_action_icon": "BUTTONS_reselect",
        "sidefx::usdpathtype": "primlist",
    })
    textures.addParmTemplate(explained(
        root,
        "Limits automatic matching to this USD hierarchy. Use / for the whole stage or a path such as /World/Character.",
    ))
    textures.addParmTemplate(explained(compact_info(
        "assignment_note", "Automatic Assignment",
        "Matches complete names first, prefers geometry subsets, and validates UDIM st/uv coordinates.",
    ), "Numeric suffixes are preserved, imported prefixes are ignored, and partial matches are checked from longest to shortest. Missing UDIM tiles or st/uv primvars are reported here after the build."))
    textures.addParmTemplate(explained(button(
        "run_all", "Convert, Build and Assign",
        callback_code("c.run(kwargs['node'])"),
    ), "Runs the selected texture workflow, then creates visible Solaris material subnetworks and optionally assigns them."))
    textures.addParmTemplate(hou.SeparatorParmTemplate("sep_delete_sources"))
    delete_button = button(
        "delete_sources", "Delete Original Input Textures",
        callback_code("c.delete_sources(kwargs['node'])"),
    )
    delete_button.setConditional(
        hou.parmCondType.DisableWhen,
        "{ texture_workflow == source_direct }",
    )
    textures.addParmTemplate(explained(
        delete_button,
        "Permanently deletes only source textures with a verified generated or existing TX counterpart. It is disabled only when Use Source Images Directly is selected.",
    ))
    group.append(textures)

    color = hou.FolderParmTemplate("color_management", "Color Management")
    tx_rule = hou.StringParmTemplate(
        "rule_tx", "TX Rule Check", 1, ("Refreshing...",),
    )
    tx_rule.setConditional(hou.parmCondType.DisableWhen, "{ use_houdini_ocio >= 0 }")
    color.addParmTemplate(explained(
        tx_rule,
        "Top-priority double-transform safety check. The active OCIO .tx file rule must resolve to Raw because color TX pixels are already baked into scene-linear during conversion.",
    ))
    use_ocio = refresh_callback(hou.ToggleParmTemplate("use_houdini_ocio", "Use Current Houdini OCIO", True))
    color.addParmTemplate(explained(
        use_ocio,
        "Uses the OCIO config currently active in Houdini through $OCIO. Disable this to select a different config below.",
    ))
    ocio = hou.StringParmTemplate("ocio_config", "OCIO Config", 1, string_type=hou.stringParmType.FileReference)
    ocio.setFileType(hou.fileType.Any)
    ocio.setConditional(hou.parmCondType.DisableWhen, "{ use_houdini_ocio == 1 }")
    refresh_callback(ocio)
    color.addParmTemplate(explained(
        ocio,
        "Alternate OCIO config. Its scene_linear role is read automatically; selecting ACES should normally display ACEScg when that config assigns ACEScg to scene_linear.",
    ))
    active = hou.StringParmTemplate("active_ocio_config", "Active OCIO Config", 1, ("Refreshing...",))
    active.setConditional(hou.parmCondType.DisableWhen, "{ use_houdini_ocio >= 0 }")
    color.addParmTemplate(explained(active, "Resolved config used by the tool. This field is informational."))
    scene = hou.StringParmTemplate("scene_linear_space", "Detected OCIO Scene-Linear", 1, ("Refreshing...",))
    scene.setConditional(hou.parmCondType.DisableWhen, "{ use_houdini_ocio >= 0 }")
    color.addParmTemplate(explained(
        scene,
        "Color space assigned to the selected config's scene_linear role. Color textures are converted to this space; data textures remain Raw.",
    ))
    skip_web = refresh_callback(hou.ToggleParmTemplate(
        "skip_web_linearization",
        "Skip PNG/JPEG Color Linearization",
        False,
    ))
    skip_web.setConditional(
        hou.parmCondType.DisableWhen,
        "{ texture_workflow != generate_tx }",
    )
    color.addParmTemplate(explained(
        skip_web,
        "Defers PNG/JPEG color linearization from maketx to the shader lookup. Matching display-referred pixels remain encoded in TX, and generated image nodes use the source space detected from the active OCIO config (for example sRGB - Texture or sRGB Encoded Rec.709 (sRGB)). Explicit filename/path rules identifying linear or log inputs remain authoritative. Leave this off to bake color TX files into scene-linear.",
    ))
    color.addParmTemplate(hou.SeparatorParmTemplate("sep_file_rules"))
    color.addParmTemplate(hou.LabelParmTemplate(
        "file_rules_heading",
        "Detected source-file read rules",
    ))
    for name, label, help_text in (
        ("rule_exr", "EXR Color Textures", "OCIO colorspace used to read recognized EXR color maps. This is separate from the TX conversion target."),
        ("rule_tiff", "TIFF Color Textures", "OCIO colorspace used to read recognized TIFF color maps. This is separate from the TX conversion target."),
        ("rule_web", "PNG / JPEG Color Textures", "OCIO colorspace selected from the full file path. Specific name/path rules are evaluated before the extension fallback. These color maps are normally read as sRGB and converted to scene-linear during TX generation."),
        ("rule_data", "Data Maps", "Metalness, roughness, specular weight, normals, height and other numeric maps remain Raw and receive no color transform."),
        ("rule_target", "TX Color Texture Target", "Destination for color pixels when Generate / Update TX mode is selected. This follows OCIO's scene_linear role, such as ACEScg."),
    ):
        rule = hou.StringParmTemplate(name, label, 1, ("Refreshing...",))
        rule.setConditional(hou.parmCondType.DisableWhen, "{ use_houdini_ocio >= 0 }")
        color.addParmTemplate(explained(rule, help_text))
    color.addParmTemplate(explained(button(
        "refresh_ocio", "Refresh OCIO Detection",
        callback_code("c.refresh_scene_linear(kwargs['node'], True)"),
    ), "Refreshes the active config path and scene_linear role without converting textures or building materials."))
    color.addParmTemplate(explained(compact_info(
        "ocio_dev_note", "Dev note",
        "Don't be changing any of this unless you know what and why you're doing something here.",
    ), "Color-management changes affect texture interpretation and can cause double transforms."))
    group.append(color)
    definition.setParmTemplateGroup(group)
    definition.setExtraFileOption("OnCreated/IsPython", True)
    definition.addSection(
        "OnCreated",
        callback_code(
            "c.refresh_scene_linear(kwargs['node']); "
            "c.refresh_maketx_behavior(kwargs['node'])"
        ) + "\n",
    )
    definition.addSection(
        "Help",
        """= Automated Texture Builder =

Turns a texture folder into ready-to-use material subnetworks in Solaris.

Quick start:
1. Choose Source Direct, Generate / Update TX, or Existing TX.
2. Select the texture folder.
3. Choose the renderer material builder and surface model.
4. Choose Automatic / UDIM or Repeating Tiled Image.
5. Click Convert, Build and Assign.

The tool groups matching textures, optionally creates render-ready TX files,
and creates one visible material subnetwork per texture set in a sibling
Material Library LOP. It recognizes the core PBR maps plus OpenPBR transmission,
translucency, subsurface, fuzz, coat, thin-film, opacity, emission, normals,
tangents and displacement.

Choose OpenPBR Surface or MaterialX Standard Surface, and choose a generic,
Karma, Arnold, native Arnold, or MoonRay material builder. UV-based textures
get an explicit UV connection. Automatic/UDIM mode detects 1001-style tiles.
MaterialX repeating mode adds a shared MtlX USD Transform 2D. Triplanar modes
project textures in object space without UVs. MaterialX breakup uses a shared,
renderer-neutral position graph. MoonRay uses its native Project Triplanar Map
and Project Triplanar Normal Map nodes; its breakup variation exposes native
random rotation, flip, offset, seed, scale and blend controls. No MaterialX
nodes are inserted into a MoonRay material.

Offset Texture Per Instance reads a vector3 USD primvar (by default
atb_instance_offset). UV modes use XY; triplanar and MoonRay breakup modes use
XYZ. Missing values are zero and do not change the material.

Leave Houdini OCIO enabled unless the project requires another config. Color
maps are converted to scene-linear; data maps and completed TX files stay Raw.
Input bit depth is detected automatically and displacement is stored float32.

Automatic USD assignment is off by default. When enabled, it fills the Assign
to Geometry fields inside the generated Material Library. It matches exact names
first and then tries unique partial names longest-first. Ambiguous matches are
skipped; no separate Assign Material LOP is created.
""",
    )
    definition.updateFromNode(hda)
    hda.destroy()
    hou.hda.installFile(str(OUTPUT))
    return OUTPUT


if __name__ == "__main__":
    print(build())
